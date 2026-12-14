import asyncio
from contextlib import contextmanager

import pytest
from textual.widgets import Button, ContentSwitcher, Input, Label, Select, TabbedContent

from burrow.app import BurrowApp
from burrow.broker.client import Broker, DemoBroker
from burrow.broker.kube import Service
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

    discovered = []

    async def services(context, namespace, kubeconfig=""):
        discovered.append((context, namespace, kubeconfig))
        return []

    monkeypatch.setattr(BurrowApp, "suspend", suspend)
    monkeypatch.setattr("burrow.screens.settings_view.subprocess.call", call)
    monkeypatch.setattr("burrow.screens.settings_view.kubectl", kubectl)
    monkeypatch.setattr("burrow.screens.settings_view.services", services)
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
        assert app.query_one("#cfg-namespace", Input).value == (
            "rabbitmq" if selector == "plato" else "default"
        )
        assert calls == [
            "suspend",
            command,
            "resume",
            (("config", "current-context"), kubeconfig),
        ]
        if selector == "plato":
            await eventually(lambda: discovered)
            assert discovered == [("selected-ops-context", "rabbitmq", kubeconfig)]
        else:
            await pilot.pause()
            assert discovered == []
            assert "selected-ops-context" in str(
                app.query_one("#settings-feedback", Label).render()
            )


async def discovery_view(app, pilot, services, monkeypatch):
    monkeypatch.setattr("burrow.screens.settings_view.services", services)

    async def default_user_secret(context, namespace, resource, kubeconfig=""):
        return f"{resource.partition('/')[2]}-default-user"

    monkeypatch.setattr("burrow.screens.settings_view.default_user_secret", default_user_secret)
    app.setup_choice("plato")
    await pilot.pause()
    view = app.settings_view
    view.query_one("#cfg-context", Input).value = "ops"
    return view


async def test_discovery_selects_the_only_service_and_keeps_plain_http_by_default(
    tmp_path, monkeypatch
):
    async def services(context, namespace, kubeconfig=""):
        return [Service("rabbitmq", "svc/rabbit", "5672", "15672", "5671", "15671")]

    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(80, 24)) as pilot:
        view = await discovery_view(app, pilot, services, monkeypatch)
        view.discover()
        secret = view.query_one("#cfg-secret", Input)
        await eventually(lambda: secret.value == "rabbit-default-user")
        value = lambda field: view.query_one(f"#cfg-{field}", Input).value  # noqa: E731
        assert view.query_one("#cfg-services", Select).value == 0
        assert (value("namespace"), value("amqp_resource"), value("management_resource")) == (
            "rabbitmq",
            "svc/rabbit",
            "svc/rabbit",
        )
        assert (value("amqp_port"), value("management_port")) == ("5672", "15672")
        assert (value("amqp"), value("management")) == (
            "amqp://localhost/",
            "http://localhost:15672",
        )
        feedback = str(view.query_one("#settings-feedback", Label).render())
        assert "Found rabbitmq / svc/rabbit" in feedback


async def test_tls_ports_are_used_only_when_the_urls_ask_for_them(tmp_path, monkeypatch):
    async def services(context, namespace, kubeconfig=""):
        return [Service("rabbitmq", "svc/rabbit", "5672", "15672", "5671", "15671")]

    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(80, 24)) as pilot:
        view = await discovery_view(app, pilot, services, monkeypatch)
        view.query_one("#cfg-amqp", Input).value = "amqps://localhost/"
        view.query_one("#cfg-management", Input).value = "https://localhost:15671"
        view.discover()
        port = view.query_one("#cfg-management_port", Input)
        await eventually(lambda: port.value == "15671")
        assert view.query_one("#cfg-amqp_port", Input).value == "5671"


async def test_tls_only_service_is_not_switched_to_tls_but_explains_how(tmp_path, monkeypatch):
    async def services(context, namespace, kubeconfig=""):
        return [Service("rabbitmq", "svc/rabbit", "", "", "5671", "15671")]

    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(80, 24)) as pilot:
        view = await discovery_view(app, pilot, services, monkeypatch)
        view.discover()
        feedback = view.query_one("#settings-feedback", Label)
        await eventually(
            lambda: "only exposes TLS for AMQP and Management" in str(feedback.render())
        )
        assert view.query_one("#cfg-management", Input).value == "http://localhost:15672"
        assert view.query_one("#cfg-management_port", Input).value == "15672"


async def test_discovery_with_several_services_waits_for_a_choice(tmp_path, monkeypatch):
    async def services(context, namespace, kubeconfig=""):
        return [
            Service("rabbitmq", "svc/a", "5672", "15672"),
            Service("rabbitmq", "svc/b", "5672", "15672"),
        ]

    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(80, 24)) as pilot:
        view = await discovery_view(app, pilot, services, monkeypatch)
        view.discover()
        feedback = view.query_one("#settings-feedback", Label)
        await eventually(lambda: "2 matching services" in str(feedback.render()))
        assert view.query_one("#cfg-amqp_resource", Input).value == ""
        assert view.query_one("#cfg-services", Select).value is Select.NULL


async def test_empty_discovery_says_where_it_looked(tmp_path, monkeypatch):
    async def services(context, namespace, kubeconfig=""):
        return []

    monkeypatch.setattr("burrow.screens.settings_view.services", services)
    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(80, 24)) as pilot:
        app.setup_choice("plato")
        await pilot.pause()
        view = app.settings_view
        view.query_one("#cfg-context", Input).value = "ops"
        view.query_one("#cfg-namespace", Input).value = "empty"
        view.discover()
        feedback = view.query_one("#settings-feedback", Label)
        await eventually(
            lambda: "No RabbitMQ service found in namespace empty" in str(feedback.render())
        )
        assert "Clear the namespace" in str(feedback.render())


async def test_picking_a_discovered_service_fills_its_credentials_secret(tmp_path, monkeypatch):
    lookups = []

    async def default_user_secret(context, namespace, resource, kubeconfig=""):
        lookups.append((context, namespace, resource))
        return "rabbit-default-user"

    monkeypatch.setattr("burrow.screens.settings_view.default_user_secret", default_user_secret)
    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(80, 24)) as pilot:
        app.setup_choice("plato")
        await pilot.pause()
        view = app.settings_view
        view.query_one("#cfg-context", Input).value = "ops"
        view.service_choices = [Service("rabbitmq", "svc/rabbit", "5672", "15672")]
        view.query_one("#cfg-services", Select).set_options([("rabbitmq / svc/rabbit", 0)])
        view.query_one("#cfg-services", Select).value = 0
        secret = view.query_one("#cfg-secret", Input)
        await eventually(lambda: secret.value == "rabbit-default-user")
        assert lookups == [("ops", "rabbitmq", "svc/rabbit")]
        assert view.query_one("#cfg-namespace", Input).value == "rabbitmq"

        secret.value = "chosen"
        view.query_one("#cfg-services", Select).value = Select.NULL
        view.query_one("#cfg-services", Select).value = 0
        await pilot.pause()
        assert secret.value == "chosen"
        assert len(lookups) == 1
