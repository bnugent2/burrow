import asyncio
import json
from argparse import Namespace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiormq.exceptions import PublishError
from pamqp.commands import Basic
from textual.widgets import Select

from burrow.app import BurrowApp
from burrow.broker import access, kube
from burrow.broker.client import Broker, BrokerError, DemoBroker
from burrow.core.config import Profile, Settings
from burrow.core.history import History
from burrow.core.models import Delivery, Source
from burrow.core.payloads import decode_proto
from burrow.publish.publishing import PublishScreen, prepare_body
from burrow.routing.core import compare_file, effective_arguments, normalize_snapshot, trace
from burrow.routing.view import RouteScreen
from burrow.screens.connection_view import QuickConnection
from burrow.screens.monitoring import drain_time, queue_health
from burrow.ui.widgets import Question


async def test_kubernetes_access_tls_endpoint_and_exit(monkeypatch, capsys):
    args = Namespace(
        command="tunnel",
        forward="amqp",
        amqp_local=7777,
        management_local=0,
        execute=["python", "service.py"],
        show_credentials=False,
    )
    profile = Profile(
        "dev",
        context="dev",
        namespace="rabbit",
        secret="named",
        amqp="amqps://rmq.local/team%2Ftest",
    )
    tunnel = SimpleNamespace(
        open_ports=AsyncMock(return_value={"amqp": 7777}),
        close=AsyncMock(),
        wait=AsyncMock(side_effect=asyncio.Event().wait),
    )
    wait = AsyncMock(return_value=7)
    spawn = AsyncMock(return_value=SimpleNamespace(wait=wait, returncode=7))
    monkeypatch.setattr(access, "Tunnel", lambda: tunnel)
    monkeypatch.setattr(access, "credentials_for", AsyncMock(return_value=("a@b", "p:/")))
    monkeypatch.setattr(access.asyncio, "create_subprocess_exec", spawn)

    assert await access.run_access(args, profile) == 7
    assert spawn.call_args.args == ("python", "service.py")
    env = spawn.call_args.kwargs["env"]
    assert env["RABBITMQ_AMQP_URL"] == "amqps://a%40b:p%3A%2F@127.0.0.1:7777/team%2Ftest"
    assert env["RABBITMQ_AMQP_TLS_NAME"] == "rmq.local"
    output = capsys.readouterr()
    assert not output.out and "a%40b" not in output.err and "rmq.local" in output.err
    tunnel.close.assert_awaited_once()


async def test_service_discovery_and_endpoint_slice_scope(monkeypatch):
    profile = Profile("dev", context="dev", namespace="rabbit")
    service = {
        "metadata": {"namespace": "rabbit", "name": "rmq"},
        "spec": {
            "ports": [{"name": "amqps", "port": 5671}, {"name": "management-tls", "port": 443}]
        },
    }
    kubectl = AsyncMock(
        side_effect=[
            json.dumps({"items": [service]}),
            json.dumps(
                {
                    "items": [
                        {
                            "endpoints": [
                                {},
                                {"conditions": {"ready": False}},
                                {"conditions": {"ready": True, "terminating": True}},
                            ]
                        }
                    ]
                }
            ),
        ]
    )
    monkeypatch.setattr(kube, "kubectl", kubectl)
    assert await kube.services("dev", "rabbit") == [
        kube.Service("rabbit", "svc/rmq", "", "", "5671", "443")
    ]
    assert (
        await kube.service_endpoints(profile, "svc/rmq")
        == "svc/rmq: 1/3 ready endpoints, 1 terminating"
    )
    assert kube.kubectl.call_args.args[:8] == (
        "--context",
        "dev",
        "--namespace",
        "rabbit",
        "get",
        "endpointslices",
        "-l",
        "kubernetes.io/service-name=rmq",
    )


def test_routes_alternate_and_operator_limits(tmp_path):
    snapshot = normalize_snapshot(
        "/",
        {
            "exchanges": [
                {"name": "events", "type": "topic", "arguments": {"alternate-exchange": "other"}},
                {"name": "other", "type": "headers"},
            ],
            "queues": [
                {"name": "orders"},
                {
                    "name": "other",
                    "operator_policy": "cap",
                    "effective_policy_definition": {"max-length": 25},
                    "arguments": {"x-max-length": 60},
                },
            ],
            "bindings": [
                {
                    "source": "events",
                    "destination": "orders",
                    "destination_type": "queue",
                    "routing_key": "order.*",
                },
                {
                    "source": "other",
                    "destination": "other",
                    "destination_type": "queue",
                    "arguments": {"team": "finance"},
                },
            ],
            "operator-policies": [{"name": "cap", "definition": {"max-length": 25}}],
        },
    )
    assert trace(snapshot, "events", "order.created", {}) == (["orders"], [])
    assert trace(snapshot, "events", "invoice", {"team": "finance"})[0] == ["other"]
    assert trace(snapshot, "", "orders", {}) == (["orders"], [])
    snapshot["bindings"].append(
        {
            "source": "events",
            "destination": "invisible",
            "destination_type": "exchange",
            "routing_key": "invoice",
        }
    )
    snapshot["bindings"].append(
        {
            "source": "events",
            "destination": "orders",
            "destination_type": "queue",
            "routing_key": "*",
        }
    )
    assert trace(snapshot, "events", "invoice", {"team": "finance"})[0] == ["orders"]
    assert trace(snapshot, "events", "", {"team": "finance"})[0] == ["other"]
    snapshot["bindings"].pop()
    snapshot["bindings"].pop()
    assert effective_arguments(snapshot["queues"][1], snapshot) == {"max-length": 25}
    path = tmp_path / "topology.json"
    path.write_text(json.dumps(snapshot))
    assert compare_file(snapshot, path)[-1] == "No changes."
    snapshot["queues"].pop()
    assert "- queues other" in compare_file(snapshot, path)


async def test_publisher_confirms_and_read_only(monkeypatch):
    published = AsyncMock(return_value=True)
    target = SimpleNamespace(publish=published)
    connection = AsyncMock()
    connection.__aenter__.return_value = connection
    connection.channel.return_value = SimpleNamespace(default_exchange=target)
    connect = AsyncMock(return_value=connection)
    monkeypatch.setattr("burrow.broker.client.aio_pika.connect", connect)
    broker = Profile("dev").broker()
    body, props = prepare_body('{"id": 1}', "json", '{"headers":{"source":"dev"}}')
    await broker.publish("", "orders", body, props)
    assert published.call_args.args[0].headers == {"source": "dev"}
    assert published.call_args.kwargs["mandatory"]
    connection.channel.assert_awaited_once_with(publisher_confirms=True, on_return_raises=True)

    published.side_effect = PublishError(
        SimpleNamespace(delivery=Basic.Return(reply_text="NO_ROUTE", routing_key="orders")), None
    )
    with pytest.raises(BrokerError, match="No queue accepted"):
        await broker.publish("", "orders", body, props)
    broker.read_only = True
    connect.reset_mock()
    with pytest.raises(BrokerError, match="read-only"):
        await broker.snapshot(Source("Queue", "orders", "quorum"), 10)
    with pytest.raises(BrokerError, match="read-only"):
        await broker.publish("", "orders", body, props)
    connect.assert_not_called()


def test_structured_history_search(tmp_path):
    history = History(tmp_path / "history.db")
    history.initialize()
    session = history.start("demo", Source("Queue", "orders", "classic"))
    for region in ("North QLD", "South QLD"):
        history.append(
            session,
            Delivery(
                "now",
                "events",
                "orders",
                json.dumps({"order": [{"region": region, "name": "widget"}]}).encode(),
                '{"headers":{"team":"Sales"}}',
            ),
        )
    result = history.page(session, query='widget header.team=sales json.order.0.region="North QLD"')
    assert len(result) == 1
    assert b"North QLD" in result[0][1].body


def test_protobuf_with_local_descriptors(tmp_path):
    descriptor_pb2 = pytest.importorskip("google.protobuf.descriptor_pb2")
    types = descriptor_pb2.FileDescriptorSet()
    file = types.file.add(name="orders.proto", package="test", syntax="proto3")
    file.message_type.add(name="Order").field.add(name="id", number=1, type=5, label=1)
    (tmp_path / "messages.pb").write_bytes(types.SerializeToString())
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps({"descriptor": "messages.pb", "routes": {"orders.*": "test.Order"}})
    )
    assert json.loads(decode_proto(str(config), "orders.new", b"\x08\x07")) == {"id": 7}
    assert decode_proto(str(config), "unmatched", b"\x08\x07") is None


def test_queue_health_and_drain_estimate():
    samples = [(0.0, 50), (5.0, 40), (10.0, 30), (15.0, 20)]
    assert drain_time(samples) == "Estimated empty in ~10 s"
    assert drain_time([*samples, (20.0, 30)]) == ""
    assert queue_health({"messages_ready": 50, "consumers": 0}, samples) == (2, "No consumers")
    assert (
        queue_health({"type": "stream", "messages_ready": 50, "consumers": 0}, samples)[1]
        == "Retention"
    )


async def test_operator_dialogs_at_regular_terminal_size(tmp_path, monkeypatch):
    profile = Profile("dev")
    broker = profile.broker()
    monkeypatch.setattr(Broker, "request", AsyncMock(return_value={}))
    published = AsyncMock()
    monkeypatch.setattr(broker, "publish", published)
    settings = Settings(profile="dev", profiles={"dev": profile}, setup_complete=True)
    app = BurrowApp(broker, None, settings=settings, settings_path=tmp_path / "config.json")
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("ctrl+g")
        assert isinstance(app.screen, QuickConnection)
        assert app.screen.query_one(Select).value == "dev"
        await pilot.press("escape")
        app.push_screen(
            RouteScreen(DemoBroker(), Source("Exchange", "commerce.events", "topic"), str(tmp_path))
        )
        await pilot.pause()
        await pilot.click("#route-trace")
        await pilot.press("escape")
        app.push_screen(PublishScreen(broker, "", "orders"))
        await pilot.pause()
        await pilot.click("#publish-review")
        assert isinstance(app.screen, Question)
        await pilot.click("#confirm")
        await pilot.pause()
        published.assert_awaited_once()


async def test_queue_watch_mirrors_named_bindings_only(monkeypatch):
    from burrow.broker.client import Binding

    broker = Profile("dev").broker()
    bindings = AsyncMock(
        return_value=[
            Binding("", "source exchange", "orders", {}),
            Binding("events", "source exchange", "order.*", {"x-match": "all"}),
        ]
    )
    monkeypatch.setattr(broker, "bindings", bindings)
    queue = SimpleNamespace(bind=AsyncMock(), iterator=lambda **kwargs: AsyncMock())
    channel = SimpleNamespace(
        declare_queue=AsyncMock(return_value=queue),
        get_queue=AsyncMock(),
        set_qos=AsyncMock(),
    )
    connection = AsyncMock()
    connection.channel.return_value = channel
    monkeypatch.setattr("burrow.broker.client.aio_pika.connect", AsyncMock(return_value=connection))
    source = Source("Watch", "orders", "quorum")
    async with broker.stream(source):
        channel.declare_queue.assert_awaited_once_with(exclusive=True, auto_delete=True)
        queue.bind.assert_awaited_once_with(
            "events", routing_key="order.*", arguments={"x-match": "all"}
        )
        channel.get_queue.assert_not_awaited()


async def test_snapshot_releases_all_ready_messages(monkeypatch):
    from aio_pika import Message

    broker = Profile("dev").broker()
    first = Message(b'{"id":1}')
    second = Message(b'{"id":2}')
    messages = [
        SimpleNamespace(
            **{
                **item.info(),
                "exchange": "events",
                "routing_key": "order.new",
                "body": item.body,
                "nack": AsyncMock(),
            }
        )
        for item in (first, second)
    ]
    queue = SimpleNamespace(get=AsyncMock(side_effect=[*messages, None]))
    channel = SimpleNamespace(get_queue=AsyncMock(return_value=queue))
    connection = AsyncMock()
    connection.__aenter__.return_value = connection
    connection.channel.return_value = channel
    monkeypatch.setattr("burrow.broker.client.aio_pika.connect", AsyncMock(return_value=connection))
    captured = await broker.snapshot(Source("Queue", "orders", "quorum"), 10)
    assert [message.body for message in captured] == [first.body, second.body]
    messages[0].nack.assert_not_awaited()
    messages[1].nack.assert_awaited_once_with(multiple=True, requeue=True)
