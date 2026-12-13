import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from textual.widgets import Button, Checkbox, DataTable, Input, Static, TextArea

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings
from burrow.core.history import History
from burrow.core.models import Delivery, Source
from burrow.query.engine import QueryMessage, ResultLayout
from burrow.query.view import QueryInput
from burrow.routing.view import RouteScreen
from burrow.ui.message_diff_view import MessageDiffScreen
from burrow.ui.widgets import DeliveryContext, Inspector


async def settle(pilot, condition):
    async with asyncio.timeout(8):
        while not condition():
            await pilot.pause(0.05)


async def press(pilot, selector):
    button = pilot.app.screen.query_one(selector, Button)
    assert not button.disabled
    await settle(pilot, lambda: not button.has_class("-active"))
    button.focus()
    await pilot.press("enter")
    await pilot.pause()


def delivery(key, state="open"):
    return Delivery(
        "2026-12-13T01:00:00Z",
        "commerce.events",
        key,
        json.dumps({"status": state, "secret": state}).encode(),
        "{}",
    )


class ControlledBroker(DemoBroker):
    def __init__(self):
        super().__init__()
        self.feed = asyncio.Queue()

    @asynccontextmanager
    async def stream(self, source):
        async def consume(receive):
            while True:
                await receive(await self.feed.get())

        yield consume


@pytest.mark.e2e
async def test_routing_filter_keeps_hidden_messages_and_skips_capture_only_while_paused(tmp_path):
    path = tmp_path / "settings.json"
    database = str(tmp_path / "history.sqlite3")
    broker = ControlledBroker()
    app = BurrowApp(
        broker,
        History(tmp_path / "history.sqlite3"),
        settings=Settings(database=database),
        settings_path=path,
    )
    source = Source("Queue", "fulfilment.orders", "classic")
    async with app.run_test(size=(80, 24)) as pilot:
        app.stream.open_source(source)
        await settle(pilot, lambda: app.stream.state == "Live")
        broker.feed.put_nowait(delivery("order.created"))
        broker.feed.put_nowait(delivery("invoice.created"))
        await settle(pilot, lambda: len(app.stream.entries) == 2)
        await press(pilot, "#stream-routing-keys")
        app.screen.query_one("#routing-patterns", TextArea).load_text("order.*")
        await press(pilot, "#routing-filter-apply")
        table = app.stream.query_one(Inspector).table
        await settle(pilot, lambda: table.row_count == 1)
        assert "1/2 routing matches" in str(app.stream.query_one("#stream-summary").render())
        await press(pilot, "#pause")
        await press(pilot, "#stream-routing-keys")
        app.screen.query_one("#routing-capture-only", Checkbox).value = True
        await press(pilot, "#routing-filter-apply")
        broker.feed.put_nowait(delivery("invoice.updated"))
        broker.feed.put_nowait(delivery("order.updated"))
        await settle(pilot, lambda: len(app.stream.entries) == 3)
        assert app.stream.discarded == 1 and app.stream.pending == 2
        assert table.row_count == 1
        await press(pilot, "#pause")
        await settle(pilot, lambda: table.row_count == 2)
        await press(pilot, "#stream-routing-keys")
        await press(pilot, "#routing-filter-clear")
        await settle(pilot, lambda: table.row_count == 3)
        history = await app.history()
        assert history is not None
        assert len(await asyncio.to_thread(history.page, app.stream.session_id)) == 3

        # Keep the choice and check its private store from a second workspace.
        await press(pilot, "#stream-routing-keys")
        app.screen.query_one("#routing-patterns", TextArea).load_text("invoice.#")
        await press(pilot, "#routing-filter-apply")
        stored = path.with_suffix(".routing-filters.json")
        await settle(pilot, lambda: stored.exists() and "invoice.#" in stored.read_text())
        await press(pilot, "#stop")

    restored = BurrowApp(
        broker,
        History(tmp_path / "history.sqlite3"),
        settings=Settings(database=database),
        settings_path=path,
    )
    async with restored.run_test(size=(80, 24)) as pilot:
        restored.stream.open_source(source, preview=True)
        await settle(pilot, lambda: restored.stream.state == "History")
        assert restored.stream.routing_filter.patterns == ("invoice.#",)


async def test_route_screen_explains_bindings_and_uses_requested_vhost(tmp_path, dialog_app):
    broker = DemoBroker()
    app = dialog_app(broker)
    async with app.run_test(size=(80, 24)) as pilot:
        app.push_screen(RouteScreen(broker, Source("Exchange", "commerce.events"), str(tmp_path)))
        await pilot.pause()
        app.screen.query_one("#route-key", Input).value = "order.created"
        await press(pilot, "#route-trace")
        details = app.screen.query_one("#route-details", Static)
        await settle(pilot, lambda: "Skipped" in str(details.render()))
        assert "fulfilment.orders" in str(details.render())
        app.screen.query_one("#route-vhost", Input).value = "absent"
        await press(pilot, "#route-trace")
        await settle(pilot, lambda: "simulator only" in str(details.render()))


@pytest.mark.e2e
async def test_compare_live_baseline_with_query_message(tmp_path):
    settings = Settings(
        database=str(tmp_path / "history.sqlite3"),
        query_mask_rules='[{"target":"json","path":"/secret"}]',
        query_mask_on_screen=False,
    )
    broker = DemoBroker()
    source = Source("Queue", "orders", "classic")
    history = History(tmp_path / "history.sqlite3")
    history.initialize()
    session = history.start("amqp://demo:5672/%2F", source)
    history.append(session, delivery("order.created", "paid"))
    app = BurrowApp(broker, history, settings=settings, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(100, 30)) as pilot:
        app.stream.show_snapshot(source, [delivery("order.created")])
        await pilot.pause()
        inspector = app.stream.query_one(Inspector)
        inspector.table.move_cursor(row=0)
        await pilot.pause()
        await press(pilot, "#stream .message-tools")
        await press(pilot, "#pin-baseline")
        await settle(pilot, lambda: app.diff_baseline is not None)

        app.switch_view("sessions")
        captures = app.sessions.query_one("#session-table", DataTable)
        await settle(pilot, lambda: captures.row_count == 1)
        captures.focus()
        await pilot.press("enter")
        saved = app.sessions.query_one(Inspector)
        await settle(pilot, lambda: saved.table.row_count == 1)
        saved.table.move_cursor(row=0)
        await pilot.pause()
        await press(pilot, "#sessions .message-tools")
        await press(pilot, "#compare-message")
        await settle(pilot, lambda: isinstance(app.screen, MessageDiffScreen))
        changes = app.screen.query_one("#diff-table", DataTable)
        await settle(pilot, lambda: changes.row_count > 0)
        assert [changes.get_row_at(index) for index in range(changes.row_count)] == [
            ["/payload/status", '"open"', '"paid"'],
        ]
        await pilot.press("escape")

        app.switch_view("query")
        await pilot.pause()
        app.query_view.snapshot = (
            QueryMessage(1, source, "/", delivery("order.created", "closed")),
        )
        app.query_view.run(
            QueryInput(app.query_view.snapshot),
            "SELECT message_id FROM messages",
            ResultLayout(),
            settings,
        )
        table = app.query_view.query_one("#query-results", DataTable)
        await settle(pilot, lambda: table.row_count == 1)
        table.focus()
        await pilot.press("enter")
        await settle(pilot, lambda: isinstance(app.screen, DeliveryContext))
        await press(pilot, "#compare-query-message")
        await settle(pilot, lambda: isinstance(app.screen, MessageDiffScreen))
        diff = app.screen.query_one("#diff-table", DataTable)
        await settle(pilot, lambda: diff.row_count == 1)
        assert diff.get_row_at(0) == ["/payload/status", '"open"', '"closed"']
