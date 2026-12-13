import asyncio

import pytest
from textual.widgets import Button, ContentSwitcher, DataTable, Input, Label

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.history import History
from burrow.core.models import Delivery, Source, capture_time
from burrow.ui.widgets import Inspector, Question

pytestmark = pytest.mark.e2e


async def until(predicate, timeout=4):
    async def wait():
        while not predicate():
            await asyncio.sleep(0.03)

    await asyncio.wait_for(wait(), timeout=timeout)


async def test_delete_all_sessions_requires_confirmation_and_clears_restored_history(tmp_path):
    history = History(tmp_path / "capture.sqlite3")
    history.initialize()
    broker = DemoBroker()
    source = Source("Queue", "orders")
    for _ in range(2):
        session = history.start(broker.identity, source)
        history.append(session, Delivery(capture_time(), "", "orders", b"order", "{}"))

    app = BurrowApp(broker, history)
    async with app.run_test(size=(80, 24)) as pilot:
        await until(lambda: app.stream.state == "History")
        app.switch_view("sessions")
        await until(lambda: len(app.sessions.records) == 2)
        button = app.query_one("#delete-all-sessions", Button)
        app.stream.state = "Live"
        app.sessions.update_bulk_delete()
        assert button.disabled
        app.stream.state = "History"
        app.sessions.update_bulk_delete()
        assert not button.disabled

        button.focus()
        await pilot.press("enter")
        assert isinstance(app.screen, Question)
        await pilot.press("enter")
        assert len(history.sessions()) == 2
        button.focus()
        await pilot.press("enter")
        assert isinstance(app.screen, Question)
        app.screen.query_one("#confirm", Button).focus()
        await pilot.press("enter")
        await until(lambda: not app.sessions.records and not app.sessions.deleting_all)
        assert history.sessions() == []
        assert not app.stream.entries


@pytest.mark.parametrize("theme,size", [("ember", (120, 36)), ("porcelain", (80, 24))])
@pytest.mark.timeout(180)
async def test_demo_capture_inspection_and_session_workflows(tmp_path, theme, size):
    history = History(tmp_path / "capture.sqlite3")
    app = BurrowApp(DemoBroker(), history, theme=theme)
    async with app.run_test(size=size) as pilot:
        assert app.query_one("#views", ContentSwitcher).current == "home"
        # Home assigns its compact layout on the first resize event.
        await pilot.pause()
        await pilot.click("#home-topology")
        await until(lambda: app.topology.selected is not None)
        await pilot.click("#new-queue")
        app.screen.query_one("#queue-name", Input).value = "test.orders"
        await pilot.press("enter")
        await until(lambda: any(source.name == "test.orders" for source in app.topology.sources))

        await pilot.click("#source-stream")
        await pilot.press("enter")
        await until(lambda: app.stream.received >= 3)
        inspector = app.stream.query_one(Inspector)
        await until(lambda: inspector.table.row_count >= 3)
        await pilot.click("#pause")
        await until(lambda: app.stream.frozen is not None)
        frozen = inspector.table.row_count
        await until(lambda: app.stream.pending >= 2)
        assert inspector.table.row_count == frozen

        app.stream.query_one(Input).value = "invoice"
        await until(lambda: 0 < inspector.table.row_count < frozen)
        assert all("invoice" in event.routing_key for event in inspector.entries.values())
        await pilot.click("#pause")
        await until(lambda: app.stream.frozen is None)
        await pilot.click("#stop")
        await until(lambda: app.stream.state == "Stopped")
        await pilot.click("#nav-sessions")
        await until(lambda: app.sessions.selected is not None)

        await pilot.click("#open-session")
        await until(lambda: bool(app.sessions.result_rows))
        app.sessions.query_one(Input).value = "invoice"
        await until(lambda: app.sessions.result_query == "invoice")
        assert all("invoice" in delivery.content for _, delivery in app.sessions.result_rows)
        await pilot.click("#replay")
        await until(lambda: app.sessions.replayer is not None and app.sessions.replayer.is_finished)
        assert (
            str(app.sessions.query_one("#session-summary", Label).render())
            == "Local replay complete."
        )
        await pilot.click("#back-sessions")
        await until(lambda: not app.sessions.query_one("#delete-session", Button).disabled)
        await pilot.click("#delete-session")
        assert isinstance(app.screen, Question)
        await pilot.press("enter")
        assert app.sessions.query_one("#session-table", DataTable).row_count == 1

    resumed = BurrowApp(DemoBroker(), history, theme=theme)
    async with resumed.run_test(size=size) as pilot:
        await until(lambda: resumed.stream.state == "History")
        await pilot.click("#nav-stream")
        assert resumed.query_one("#views", ContentSwitcher).current == "stream"
        assert resumed.stream.query_one(Inspector).table.row_count > 0
        await pilot.click("#nav-sessions")
        await until(lambda: resumed.sessions.selected is not None)
        await pilot.click("#delete-session")
        await pilot.click("#confirm")
        await until(lambda: not resumed.sessions.records)
        assert resumed.theme == theme
        await pilot.press("ctrl+t")
        await until(lambda: resumed.theme != theme)


async def test_queue_consumption_requires_explicit_confirmation():
    app = BurrowApp(DemoBroker(), None)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("1", "0", "enter")
        assert app.query_one("#views", ContentSwitcher).current == "topology"
        await until(lambda: app.topology.selected is not None)
        app.topology.query_one(Input).value = "fulfilment"
        await until(lambda: app.topology.selected.kind == "Queue")
        await pilot.click("#source-stream")
        assert isinstance(app.screen, Question)
        await pilot.press("enter")
        assert app.stream.state == "Idle"
        await pilot.click("#source-stream")
        await pilot.click("#confirm")
        await until(lambda: app.stream.received > 0)
