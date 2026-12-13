import asyncio

import pytest
from textual.widgets import Button, DataTable, Input, Label, RichLog, TabbedContent, TextArea

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.publish.publishing import PublishScreen
from burrow.ui.widgets import Question

pytestmark = pytest.mark.e2e


async def until(predicate):
    async with asyncio.timeout(8):
        while not predicate():
            await asyncio.sleep(0.025)


async def test_publish_from_catalog_requires_review(tmp_path, monkeypatch):
    broker = DemoBroker()
    sent = []

    async def publish(exchange, key, body, properties):
        sent.append((exchange, key, body))

    monkeypatch.setattr(broker, "publish", publish)
    app = BurrowApp(broker, None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(110, 34)) as pilot:
        await pilot.press("6")
        await pilot.pause()
        app.query_one("#catalog-new-amqp", Button).press()
        await until(lambda: isinstance(app.screen, PublishScreen))
        await pilot.pause()
        app.screen.query_one("#publish-key", Input).value = "orders"
        app.screen.query_one("#publish-body", TextArea).load_text('{"fixture":true}')
        app.screen.query_one("#publish-save-draft", Button).press()
        await until(
            lambda: app.screen.id != "_default" and len(app.screen.query("#catalog-title")) > 0
        )
        app.screen.query_one("#catalog-title", Input).value = "Sample order"
        app.screen.query_one("#catalog-group", Input).value = "Fixtures"
        app.screen.query_one("#catalog-save", Button).press()
        await until(lambda: isinstance(app.screen, PublishScreen))
        await pilot.pause()
        app.screen.query_one("#publish-close", Button).press()
        await until(lambda: app.query_one("#catalog-table", DataTable).row_count == 1)
        app.query_one("#catalog-open", Button).press()
        await until(lambda: isinstance(app.screen, PublishScreen))
        await pilot.pause()
        assert app.screen.query_one("#publish-key", Input).value == "orders"
        assert not sent
        app.screen.query_one("#publish-review", Button).press()
        await until(lambda: isinstance(app.screen, Question))
        assert "Local demo" in app.screen.description
        assert not sent
        await pilot.pause()
        app.screen.query_one("#confirm", Button).press()
        await until(lambda: bool(sent))
        assert sent == [("", "orders", b'{"fixture":true}')]


async def test_monitor_demo_health_and_logs(tmp_path):
    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(100, 30)) as pilot:
        app.switch_view("monitor")
        await pilot.pause()
        await until(
            lambda: "Nodes running" in str(app.query_one("#monitor-health-info", Label).render())
        )
        app.query_one("#monitor-tabs", TabbedContent).active = "mon-logs"
        await until(lambda: app.monitor.logs.source_broker is app.broker)
        app.query_one("#logs-recent", Button).press()
        await until(lambda: len(app.monitor.logs.lines) == 2)
        assert "[Simulation]" in app.monitor.logs.lines[0]
        assert app.monitor.logs.query_one(RichLog).max_lines == 1000
        await pilot.pause()


async def test_delivery_draft_loads_payload_and_pacing(tmp_path):
    from textual.widgets import Select, Switch

    from burrow.catalog.store import MessageDraft
    from burrow.publish.delivery_view import DeliveryPublishScreen

    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    app.publish_workspace.catalog.save(
        MessageDraft(
            "delivery",
            "x.deliverystream.lab",
            "lab.samples.v2",
            '{"User":"example"}',
            {"format": "audit-log", "event": "delete", "count": "12", "rate": "3", "gzip": True},
            title="Cleanup audit",
            group="Lab",
            description="Replay a test deletion",
        )
    )
    async with app.run_test(size=(110, 34)) as pilot:
        await pilot.press("6")
        await until(lambda: app.query_one("#catalog-table", DataTable).row_count == 1)
        await pilot.pause()
        app.query_one("#catalog-open", Button).press()
        await until(lambda: isinstance(app.screen, DeliveryPublishScreen))
        await pilot.pause()
        screen = app.screen
        assert screen.query_one("#delivery-key", Input).value == "lab.samples.v2"
        assert screen.query_one("#delivery-format", Select).value == "audit-log"
        assert screen.query_one("#delivery-event", Select).value == "delete"
        assert screen.query_one("#delivery-gzip", Switch).value
        assert screen.query_one("#delivery-rate", Input).value == "3"
        assert "example" in screen.query_one("#delivery-body", TextArea).text


async def test_monitor_history_loads_selected_profile_without_using_broker_credentials(
    tmp_path, monkeypatch
):
    from burrow.core.config import Profile

    broker = Profile(
        "demo",
        prometheus_url="https://prom.example.test",
        prometheus_job="rabbit-dev",
    ).broker()

    async def request(method, path):
        return {"cluster_name": "Rabbit demo"} if path == "overview" else []

    async def history(endpoint, job, metric, window):
        assert (endpoint, job, metric, window) == (
            "https://prom.example.test",
            "rabbit-dev",
            "ready",
            3600,
        )
        return [(1700000000, 2.0), (1700000060, 5.0)]

    monkeypatch.setattr(broker, "request", request)
    monkeypatch.setattr("burrow.broker.health_history.history", history)
    app = BurrowApp(broker, None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(100, 30)) as pilot:
        app.switch_view("monitor")
        await pilot.pause()
        app.query_one("#monitor-tabs", TabbedContent).active = "mon-history"
        await until(
            lambda: "Latest 5.0" in str(app.query_one("#health-history-summary", Label).render())
        )
        await pilot.pause()
