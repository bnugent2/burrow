import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from textual.widgets import Button, Input, Label

from burrow.app import BurrowApp
from burrow.broker import local_broker
from burrow.broker.client import Broker, BrokerError, DemoBroker
from burrow.broker.local_broker import LocalBrokerSpec, LocalStatus, lifecycle, prepare_broker
from burrow.cli import local as local_cli
from burrow.core.config import Settings
from burrow.screens.local_view import LocalBrokerScreen
from burrow.screens.setup import SetupWizard


async def test_docker_setup_uses_local_ports_persistent_volume_and_both_plugins(monkeypatch):
    calls = []
    files = {}

    async def docker(*args, **kwargs):
        calls.append((args, kwargs))
        if args[0] == "create":
            return "created"
        if args[0] == "cp":
            files[args[-1]] = Path(args[1]).read_text(encoding="ascii")
        return ""

    async def endpoint():
        return "unix:///tmp/burrow-test.sock"

    monkeypatch.setattr(local_broker, "docker", docker)
    monkeypatch.setattr(local_broker, "require_local_engine", endpoint)
    monkeypatch.setattr(local_broker.socket, "socket", lambda: DummyListener())
    spec = LocalBrokerSpec("test", amqp=6672, management=16672, stream=6552, vhost="dev/test")
    async with prepare_broker(spec) as profile:
        assert profile.docker_container == "test"
        assert profile.amqp == "amqp://127.0.0.1:6672/dev%2Ftest"
        assert profile.password and profile.password not in repr(profile)
    args, options = calls[0]
    assert args.count("--publish") == 3
    assert {"127.0.0.1:6672:5672", "127.0.0.1:16672:15672", "127.0.0.1:6552:5552"} <= set(args)
    assert any(value.startswith("type=volume,source=test-data-") for value in args)
    assert options["env"]["RABBITMQ_DEFAULT_PASS"] == profile.password
    assert profile.password not in args
    assert "rabbitmq_stream_management" in files["created:/etc/rabbitmq/enabled_plugins"]
    assert "stream.advertised_port = 6552" in files["created:/etc/rabbitmq/conf.d/30-burrow.conf"]
    assert {kwargs["endpoint"] for _, kwargs in calls} == {"unix:///tmp/burrow-test.sock"}


class DummyListener:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def bind(self, address):
        pass


async def test_unsaved_container_is_rolled_back_before_start(monkeypatch):
    docker = AsyncMock(side_effect=["created", "", "", "", ""])
    monkeypatch.setattr(local_broker, "docker", docker)
    monkeypatch.setattr(
        local_broker, "require_local_engine", AsyncMock(return_value="unix:///var/run/docker.sock")
    )
    monkeypatch.setattr(local_broker.socket, "socket", lambda: DummyListener())
    with pytest.raises(OSError, match="settings"):
        async with prepare_broker(LocalBrokerSpec()):
            raise OSError("settings not writable")
    assert [call.args[0] for call in docker.await_args_list] == [
        "create",
        "cp",
        "cp",
        "rm",
        "volume",
    ]
    assert docker.await_args_list[-2].args == ("rm", "created")
    assert docker.await_args_list[-1].args[1] == "rm"


async def test_lifecycle_checks_label_and_uses_container_id(monkeypatch):
    def record(label, status):
        return "\t".join(
            map(
                json.dumps,
                (
                    "immutable-id",
                    label,
                    status,
                    {"5552/tcp": [{"HostPort": "6552"}]},
                ),
            )
        )

    docker = AsyncMock(
        side_effect=[
            record({}, "running"),
            record({local_broker.OWNER_LABEL: "test"}, "running"),
            "",
            record({local_broker.OWNER_LABEL: "test"}, "exited"),
        ]
    )
    monkeypatch.setattr(local_broker, "docker", docker)
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    with pytest.raises(BrokerError, match="outside Burrow"):
        await lifecycle("test", "stop")
    assert (await lifecycle("test", "stop")).state == "exited"
    assert docker.await_args_list[2].args == ("stop", "immutable-id")
    assert "rm" not in [call.args[0] for call in docker.await_args_list]


async def test_remote_engine_is_rejected(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "tcp://example.test:2375")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    docker = AsyncMock()
    monkeypatch.setattr(local_broker, "docker", docker)
    with pytest.raises(BrokerError, match="local Docker context"):
        await lifecycle("test", "stop")
    docker.assert_not_called()


def test_local_cli_saves_profile_before_start_and_hides_credentials(tmp_path, monkeypatch, capsys):
    path = tmp_path / "settings.json"
    secret = "test-secret-local"

    @asynccontextmanager
    async def prepare(spec, report):
        assert spec.management == 26672
        yield spec.profile(secret)

    async def manage(name, action):
        assert action == "start"
        assert Settings.load(path).profiles[name].password == secret
        return LocalStatus("cid", "running", 5552)

    monkeypatch.setattr(local_cli, "prepare_broker", prepare)
    monkeypatch.setattr(local_cli, "lifecycle", manage)
    monkeypatch.setattr(local_cli, "wait_ready", AsyncMock())
    opts = ["--config", str(path)]
    assert (
        local_cli.local_main([*opts, "create", "--management-port", "26672", "--make-default"]) == 0
    )
    assert Settings.load(path).profile == local_broker.DEFAULT_NAME
    assert secret not in capsys.readouterr().out
    assert local_cli.local_main([*opts, "credentials", "--show"]) == 0
    assert json.loads(capsys.readouterr().out)["password"] == secret


@pytest.mark.e2e
async def test_setup_docker_wizard_creates_profile_and_connects(tmp_path, monkeypatch):
    @asynccontextmanager
    async def prepare(spec, report):
        assert spec.name == "burrow-rabbitmq"
        yield spec.profile("sample-test-secret")

    lifecycle_mock = AsyncMock(return_value=LocalStatus("cid", "running", 5552))
    monkeypatch.setattr("burrow.screens.local_view.prepare_broker", prepare)
    monkeypatch.setattr("burrow.screens.local_view.lifecycle", lifecycle_mock)
    monkeypatch.setattr(
        "burrow.screens.local_view.wait_ready", AsyncMock(side_effect=lambda item: item.broker())
    )
    monkeypatch.setattr(Broker, "request", AsyncMock(return_value={}))
    monkeypatch.setattr(Broker, "topology", AsyncMock(return_value=[]))
    path = tmp_path / "settings.json"
    app = BurrowApp(DemoBroker(), None, first_run=True, settings_path=path)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, SetupWizard)
        app.screen.query_one("#docker", Button).focus()
        await pilot.press("enter")
        await pilot.press("enter")
        assert isinstance(app.screen, LocalBrokerScreen)
        assert app.screen.query_one("#local-name", Input).value == "burrow-rabbitmq"
        await pilot.click("#local-create")

        async def until_connected():
            while not isinstance(app.broker, Broker):
                await asyncio.sleep(0.03)

        await asyncio.wait_for(until_connected(), 15)
        assert Settings.load(path).profiles["burrow-rabbitmq"].docker_container == "burrow-rabbitmq"
        lifecycle_mock.assert_awaited_once_with("burrow-rabbitmq", "start")
        await pilot.pause()
        assert await pilot.click("#local-credentials")
        assert "sample-test-secret" in str(
            app.screen.query_one("#local-broker-status", Label).render()
        )
        credentials = app.screen.query_one("#local-credentials", Button)
        await pilot.pause(credentials.active_effect_duration + 0.05)
        assert await pilot.click("#local-credentials")
        await pilot.pause()
        assert "sample-test-secret" not in str(
            app.screen.query_one("#local-broker-status", Label).render()
        )
        await pilot.press("escape")
        assert not isinstance(app.screen, LocalBrokerScreen)
        await pilot.click("#cfg-local-docker")
        assert isinstance(app.screen, LocalBrokerScreen)
