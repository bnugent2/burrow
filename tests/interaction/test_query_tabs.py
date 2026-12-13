import asyncio

import pytest
from textual.widgets import Button, DataTable, Input, Label, Select

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings
from burrow.core.history import History
from burrow.core.models import Delivery, Source, capture_time
from burrow.query.sql_editor import SqlEditor
from burrow.ui.widgets import DeliveryContext, Question

pytestmark = pytest.mark.e2e


async def wait_until(predicate):
    async with asyncio.timeout(8):
        while not predicate():
            await asyncio.sleep(0.03)


async def test_sql_tabs_restore_and_confirm_unsaved_close_at_80_columns(tmp_path):
    path = tmp_path / "settings.json"
    app = BurrowApp(DemoBroker(), None, settings_path=path)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("8")
        editor = app.query_one(SqlEditor)
        editor.load_text("SELECT 41")
        await pilot.pause()
        assert app.query_view.editor_draft.dirty
        assert await pilot.click("#query-tab-new")
        await wait_until(lambda: editor.text == "")
        editor.load_text("SELECT 42")
        await pilot.pause()
        assert await pilot.click("#query-tab-rename")
        await wait_until(lambda: bool(app.screen.query("#query-tab-title")))
        app.screen.query_one("#query-tab-title", Input).value = "Scratch work"
        await pilot.press("enter")
        await wait_until(lambda: app.query_view.editor_draft.title == "Scratch work")

    restored = BurrowApp(DemoBroker(), None, settings_path=path)
    async with restored.run_test(size=(80, 24)) as pilot:
        await pilot.press("8")
        editor = restored.query_one(SqlEditor)
        await wait_until(lambda: editor.text == "SELECT 42")
        assert restored.query_view.editor_draft.title == "Scratch work"
        assert restored.query_view.editor_draft.dirty
        assert await pilot.click("#query-tab-close")
        assert isinstance(restored.screen, Question)
        await pilot.press("escape")
        assert editor.text == "SELECT 42"
        assert await pilot.click("#query-tab-close")
        restored.screen.query_one("#confirm", Button).focus()
        await pilot.press("enter")
        await wait_until(lambda: editor.text == "SELECT 41")
        assert len(restored.query_view.query_tabs.drafts) == 1


async def test_run_statement_or_selection_format_undo_and_explain(tmp_path):
    history = History(tmp_path / "capture.sqlite")
    history.initialize()
    session = history.start("demo", Source("Stream", "orders"))
    history.append(session, Delivery(capture_time(), "", "orders", b"{}", "{}"))
    app = BurrowApp(
        DemoBroker(),
        history,
        settings=Settings(query_diagnostics=False),
        settings_path=tmp_path / "settings.json",
    )
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("8")
        await wait_until(lambda: app.query_one("#query-source", Select).value == f"saved:{session}")
        editor = app.query_one(SqlEditor)
        editor.load_text("SELECT 11 AS n;\nSELECT 22 AS n")
        editor.move_cursor((1, 8))
        await pilot.pause()
        assert "line 2" in str(app.query_one("#query-run-scope", Label).content)
        assert await pilot.click("#query-run")
        await wait_until(
            lambda: app.query_view.result is not None and app.query_view.cancel is None
        )
        assert app.query_one("#query-results", DataTable).get_row_at(0)[0].plain == "22"
        editor.move_cursor((0, 0))
        editor.move_cursor((0, 14), select=True)
        await pilot.pause()
        assert "Selection" in str(app.query_one("#query-run-scope", Label).content)
        await pilot.click("#query-run")
        await wait_until(lambda: app.query_view.result.rows == ((11,),))
        await wait_until(lambda: app.query_view.cancel is None)
        original = "select routing_key from messages"
        editor.load_text(original)
        await pilot.pause()
        assert await pilot.click("#query-format")
        await wait_until(lambda: editor.text != original)
        assert editor.text == "select routing_key\nfrom messages"
        await pilot.press("ctrl+z")
        assert editor.text == original
        editor.load_text("SELECT error('not evaluated')")
        await pilot.pause()
        assert app.query_one("#query-plan", Button).region.right <= app.screen.size.width
        assert await pilot.click("#query-plan")
        await wait_until(lambda: isinstance(app.screen, DeliveryContext))
        assert "Query plan" in app.screen.heading
        assert "Dummy Scan" in str(app.screen.columns)
