import asyncio

import pytest
from textual.widgets import Button, DataTable, Input, Select, TextArea

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings
from burrow.core.history import History
from burrow.core.models import Delivery, Source, capture_time
from burrow.ui.widgets import DeliveryContext, OffsetForm, Question

pytestmark = pytest.mark.e2e


async def wait_until(predicate):
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.03)


async def test_compact_workbench_query_layout_detail_and_export(tmp_path):
    history = History(tmp_path / "history.sqlite")
    history.initialize()
    session = history.start("demo", Source("Stream", "orders"))
    history.append(
        session, Delivery(capture_time(), "orders", "order.paid", b'{"id":42,"ssn":"masked"}', "{}")
    )
    settings = Settings(output=str(tmp_path), query_mask_rules='[{"target":"json","path":"/ssn"}]')
    app = BurrowApp(
        DemoBroker(), history, settings=settings, settings_path=tmp_path / "settings.json"
    )
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("8")
        source = app.query_one("#query-source", Select)
        await wait_until(lambda: source.value == f"saved:{session}")
        app.query_one("#query-sql", TextArea).load_text(
            "SELECT message_id, routing_key, payload_json->>'$.id' AS id FROM messages "
            "WHERE routing_key = 'order.paid'"
        )
        assert await pilot.click("#query-run")
        await wait_until(
            lambda: app.query_view.result is not None and app.query_view.cancel is None
        )
        table = app.query_one("#query-results", DataTable)
        assert table.row_count == 1
        table.focus()
        await pilot.press("enter")
        await wait_until(lambda: isinstance(app.screen, DeliveryContext))
        assert app.screen.heading == "Captured message"
        assert "masked" not in str(app.screen.columns)
        await pilot.press("escape")
        assert await pilot.click("#query-layout")
        app.screen.query_one("#query-order", Input).value = "3,2"
        await pilot.click("#query-form-submit")
        await wait_until(lambda: app.query_view.result.columns == ("id", "routing_key"))
        await wait_until(lambda: app.query_view.cancel is None)
        assert await pilot.click("#query-export")
        app.screen.query_one("#query-export-path", Input).value = str(tmp_path / "query.csv")
        await pilot.click("#query-form-submit")
        await wait_until(lambda: (tmp_path / "query.csv").exists())
        assert (tmp_path / "query.csv").read_text().splitlines() == [
            "id,routing_key",
            "42,order.paid",
        ]
        await wait_until(lambda: app.query_view.cancel is None)
        assert await pilot.click("#query-saved-open")
        await wait_until(lambda: app.screen.id != "_default")
        app.screen.query_one("#query-name", Input).value = "Paid orders"
        await pilot.click("#query-form-save")
        saved_path = tmp_path / "settings.queries.json"
        await wait_until(lambda: "Paid orders" in saved_path.read_text())
        app.query_one("#query-sql", TextArea).load_text("SELECT * FROM messages")
        assert await pilot.click("#query-saved-open")
        await wait_until(lambda: app.screen.id != "_default")
        app.screen.query_one("#query-saved", Select).value = "0"
        await pilot.click("#query-form-submit")
        await wait_until(lambda: "order.paid" in app.query_one("#query-sql", TextArea).text)
        assert app.query_view.result_layout.columns == (3, 2)


async def test_query_follows_demo_stream_and_explicitly_snapshots_queue(tmp_path):
    settings = Settings(query_stream_rows=2, query_refresh=1)
    app = BurrowApp(DemoBroker(), None, settings=settings, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("8")
        source = app.query_one("#query-source", Select)
        await wait_until(lambda: source.value is not Select.NULL)
        source.value = "Stream:commerce.audit"
        await pilot.pause()
        assert await pilot.click("#query-follow")
        assert isinstance(app.screen, OffsetForm)
        app.screen.query_one(Input).value = "first"
        await pilot.press("enter")
        await wait_until(
            lambda: app.query_view.buffer is not None and app.query_view.buffer.dropped > 0
        )
        await wait_until(lambda: app.query_view.result is not None)
        assert len(app.query_view.buffer.entries) == 2
        assert app.query_view.result.rows
        assert await pilot.click("#query-follow")
        source.value = "Queue:ledger.invoices"
        await pilot.pause()
        assert await pilot.click("#query-snapshot")
        assert isinstance(app.screen, Question)
        app.screen.query_one("#confirm", Button).focus()
        await pilot.press("enter")
        await wait_until(lambda: source.value == "snapshot")
        assert app.query_view.snapshot
