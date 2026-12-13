import asyncio
from contextlib import contextmanager

import pytest
from textual.widgets import Button, ContentSwitcher, Input, Label, Select, TabbedContent

from burrow.app import BurrowApp
from burrow.broker.client import Broker, DemoBroker
from burrow.core.config import Settings
from burrow.screens.setup import SetupWizard

pytestmark = pytest.mark.e2e


async def eventually(predicate):
    async def check():
        while not predicate():
            await asyncio.sleep(0.03)

    await asyncio.wait_for(check(), timeout=5)


async def click(pilot, selector):
    await pilot.pause()
    widget = pilot.app.screen.query_one(selector)
    assert widget.region.width and widget.region.height
    assert await pilot.click(selector, offset=(widget.region.width // 2, widget.region.height // 2))


async def test_first_run_lists_contexts_and_can_reopen_with_local_defaults(tmp_path, monkeypatch):
    calls = []

    async def kubectl(*args, **kwargs):
        calls.append(args)
        return "platform-dev\nplatform-prod\n"

    monkeypatch.setattr("burrow.screens.settings_view.kubectl", kubectl)
    path = tmp_path / "settings.json"
    app = BurrowApp(DemoBroker(), None, first_run=True, settings_path=path)
    async with app.run_test(size=(80, 24)) as pilot:
        await eventually(lambda: isinstance(app.screen, SetupWizard))
        assert app.topology.sources == []
        await click(pilot, "#kubeconfig")
        await click(pilot, "#quick-next")
        await eventually(lambda: bool(calls))
        tabs = app.query_one("#settings-tabs", TabbedContent)
        assert tabs.active == "cfg-kube"
        contexts = app.query_one("#cfg-contexts", Select)
        contexts.value = "platform-dev"
        await eventually(lambda: app.query_one("#cfg-context", Input).value == "platform-dev")

        await click(pilot, "#cfg-setup-back")
        await click(pilot, "#plato")
        await click(pilot, "#quick-next")
        assert tabs.active == "cfg-kube"
        assert app.focused is app.query_one("#cfg-cluster_name")
        await click(pilot, "#cfg-setup-back")
        await click(pilot, "#skip")
        await eventually(lambda: path.exists())
        assert Settings.load(path).setup_complete
        assert app.query_one("#views", ContentSwitcher).current == "home"

        await click(pilot, "#home-setup")
        await click(pilot, "#local")
        await click(pilot, "#quick-next")
        assert tabs.active == "cfg-connection"
        assert app.query_one("#cfg-management", Input).value == "http://localhost:15672"
        assert app.query_one("#cfg-amqp", Input).value == "amqp://localhost/"


async def test_successful_local_setup_is_remembered(tmp_path, monkeypatch):
    async def request(self, method, path, **options):
        return {}

    async def topology(self):
        return []

    monkeypatch.setattr(Broker, "request", request)
    monkeypatch.setattr(Broker, "topology", topology)
    path = tmp_path / "settings.json"
    app = BurrowApp(DemoBroker(), None, first_run=True, settings_path=path)
    async with app.run_test(size=(120, 36)) as pilot:
        await eventually(lambda: isinstance(app.screen, SetupWizard))
        await click(pilot, "#local")
        await click(pilot, "#quick-next")
        await click(pilot, "#cfg-connect-direct")
        await eventually(lambda: path.exists())
        assert Settings.load(path).setup_complete
        assert isinstance(app.broker, Broker)
        assert app.broker.label == "localhost / /"
        assert not app.first_run


@pytest.mark.parametrize(
    ("selector", "command"),
    [
        ("plato", ["plato", "cluster", "select", "ops-prod", "--lz2"]),
        ("tmx-cluster", ["tmx-cluster", "select", "ops-prod"]),
    ],
)
async def test_cluster_selector_reads_the_resulting_context(
    tmp_path, monkeypatch, selector, command
):
    calls = []
    kubeconfig = str(tmp_path / "kubeconfig")

    @contextmanager
    def suspend(self):
        calls.append("suspend")
        yield
        calls.append("resume")

    def call(args, *, env):
        calls.append(args)
        assert env["KUBECONFIG"] == kubeconfig
        return 0

    async def kubectl(*args, kubeconfig=""):
        calls.append((args, kubeconfig))
        return "selected-ops-context\n"

    monkeypatch.setattr(BurrowApp, "suspend", suspend)
    monkeypatch.setattr("burrow.screens.settings_view.subprocess.call", call)
    monkeypatch.setattr("burrow.screens.settings_view.kubectl", kubectl)
    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(80, 24)) as pilot:
        app.setup_choice(selector)
        await pilot.pause()
        assert app.focused is app.query_one("#cfg-cluster_name")
        app.query_one("#cfg-cluster_name", Input).value = "ops-prod"
        app.query_one("#cfg-kubeconfig", Input).value = kubeconfig
        app.query_one("#cfg-ecosystem", Select).value = "lz2"
        app.query_one(f"#cfg-{selector}", Button).focus()
        await pilot.press("enter")
        context = app.query_one("#cfg-context", Input)
        await eventually(lambda: context.value == "selected-ops-context")
        assert calls == [
            "suspend",
            command,
            "resume",
            (("config", "current-context"), kubeconfig),
        ]
        assert "selected-ops-context" in str(app.query_one("#settings-feedback", Label).render())
