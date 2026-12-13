import asyncio
import json

import httpx
import pytest
from textual.widgets import Button, DataTable, TabbedContent

from burrow.app import BurrowApp
from burrow.broker.client import Broker, BrokerError
from burrow.broker.kube import PodStatus, rabbitmq_pods
from burrow.core.config import Profile
from burrow.ui.widgets import Question


@pytest.mark.parametrize("kind", ["classic", "quorum", "stream"])
async def test_purge_checks_queue_type_and_deletes_only_contents(monkeypatch, kind):
    requests = []

    def respond(request):
        requests.append((request.method, request.url.raw_path))
        return (
            httpx.Response(200, json={"type": kind})
            if request.method == "GET"
            else httpx.Response(204)
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs),
    )
    broker = Broker("http://localhost", "amqp://localhost/team%2Fdev", "user", "pass")
    path = b"/api/queues/team%2Fdev/orders%2Feu"
    if kind == "stream":
        with pytest.raises(BrokerError, match="Only classic and quorum"):
            await broker.purge_queue("orders/eu")
        assert requests == [("GET", path)]
    else:
        await broker.purge_queue("orders/eu")
        assert requests == [("GET", path), ("DELETE", path + b"/contents")]


@pytest.mark.parametrize("metrics", [True, False])
async def test_kubernetes_pods_scope_metrics_to_rabbitmq(monkeypatch, metrics):
    async def kubectl(*args, kubeconfig=""):
        assert args[:4] == ("--context", "test-context", "--namespace", "rabbit-system")
        assert kubeconfig == "/tmp/test-kubeconfig"
        args = args[4:]
        if args == ("get", "statefulset/rabbit", "-o", "json"):
            return json.dumps(
                {
                    "spec": {
                        "selector": {
                            "matchLabels": {"app": "rabbit"},
                            "matchExpressions": [
                                {"key": "role", "operator": "In", "values": ["broker"]}
                            ],
                        }
                    },
                }
            )
        assert args[2:4] == ("--selector", "app=rabbit,role in (broker)")
        if args[:2] == ("top", "pod"):
            if not metrics:
                raise BrokerError("Metrics unavailable.")
            return "rabbit-0 41m 96Mi\n"
        assert args[:2] == ("get", "pods")
        return json.dumps(
            {
                "items": [
                    {
                        "metadata": {"name": "rabbit-0"},
                        "spec": {"nodeName": "worker-1", "containers": [{"name": "rabbitmq"}]},
                        "status": {
                            "phase": "Running",
                            "containerStatuses": [
                                {
                                    "ready": False,
                                    "restartCount": 3,
                                    "state": {"waiting": {"reason": "CrashLoopBackOff"}},
                                }
                            ],
                        },
                    }
                ]
            }
        )

    monkeypatch.setattr("burrow.broker.kube.kubectl", kubectl)
    pods, hint = await rabbitmq_pods(
        Profile(
            "Rabbit",
            context="test-context",
            namespace="rabbit-system",
            kubeconfig="/tmp/test-kubeconfig",
            amqp_resource="statefulset/rabbit",
        )
    )
    assert pods == [
        PodStatus(
            "rabbit-0",
            "CrashLoopBackOff",
            "0/1",
            3,
            "worker-1",
            "41m" if metrics else "—",
            "96Mi" if metrics else "—",
        )
    ]
    assert bool(hint) is not metrics


@pytest.mark.e2e
async def test_monitor_purge_requires_confirmation(monkeypatch, tmp_path):
    purged = []

    async def request(method, path, **kwargs):
        if path == "overview":
            return {"queue_totals": {"messages_ready": 24}}
        if path == "queues/%2F":
            return [
                {"name": "orders", "type": "classic", "messages_ready": 24},
                {"name": "history", "type": "stream", "messages_ready": 0},
            ]
        if path == "queues/%2F/orders":
            return {"type": "classic"}
        assert (method, path) == ("DELETE", "queues/%2F/orders/contents")
        purged.append(path)

    broker = Broker("http://localhost", "amqp://localhost", "user", "pass")
    monkeypatch.setattr(broker, "request", request)
    app = BurrowApp(broker, None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(90, 30)) as pilot:
        app.switch_view("monitor")
        await pilot.pause()
        app.monitor.query_one(TabbedContent).active = "mon-queues"
        table = app.monitor.query_one("#monitor-queues-table", DataTable)

        async def wait_for_queues():
            while table.row_count != 2:
                await asyncio.sleep(0.02)

        await asyncio.wait_for(wait_for_queues(), timeout=4)
        button = app.query_one("#monitor-purge", Button)
        table.move_cursor(row=1)
        await pilot.pause()
        assert button.disabled
        table.move_cursor(row=0)
        await pilot.pause()
        assert not button.disabled

        button.press()
        await pilot.pause()
        assert isinstance(app.screen, Question)
        app.screen.query_one("#cancel", Button).press()
        await pilot.pause()
        assert not purged

        button.press()
        await pilot.pause()
        app.screen.query_one("#confirm", Button).press()
        await pilot.pause()
        assert purged == ["queues/%2F/orders/contents"]
