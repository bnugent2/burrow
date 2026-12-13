import asyncio
import threading

import pytest
from textual.widgets import Select

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings
from burrow.core.history import History
from burrow.core.models import Delivery, Source, capture_time
from burrow.query import view as query_view
from burrow.query.sql_editor import CompletionPopup, SqlEditor

pytestmark = pytest.mark.e2e


async def wait_until(predicate):
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.03)


async def test_completion_popup_at_compact_size_preserves_editor_keys(tmp_path):
    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("8")
        editor = app.query_one(SqlEditor)
        popup = app.query_one(CompletionPopup)
        editor.load_text("SELECT 1;\r\n")
        editor.focus()
        editor.move_cursor((1, 0))
        await pilot.press("s", "e")
        assert popup.display
        assert app.focused is editor
        assert popup.region.y == editor.cursor_screen_offset.y + 1
        assert popup.region.right <= app.screen.size.width
        await pilot.press("down", "up", "tab")
        assert editor.text == "SELECT 1;\r\nSELECT"
        assert not popup.display
        await pilot.press("enter")
        assert editor.text.endswith("SELECT\r\n")
        await pilot.press("f4")
        assert popup.display
        await pilot.press("escape")
        assert not popup.display
        assert app.focused is editor
        await pilot.press("tab")
        assert app.focused is not editor


async def test_manual_completion_and_json_field_discovery(tmp_path, monkeypatch):
    sample_started = threading.Event()
    release_sample = threading.Event()
    discover = query_view.discover_fields

    def discover_slowly(*args, **kwargs):
        sample_started.set()
        release_sample.wait(5)
        return discover(*args, **kwargs)

    monkeypatch.setattr(query_view, "discover_fields", discover_slowly)
    store = History(tmp_path / "capture.sqlite")
    store.initialize()
    session = store.start("demo", Source("Stream", "orders"))
    body = b'{"customer":{"id":42,"private":{"hidden":"sensitive example"}}}'
    store.append(session, Delivery(capture_time(), "", "sample", body, "{}"))
    settings = Settings(
        query_autocomplete=False,
        query_mask_on_screen=False,
        query_mask_rules='[{"target":"json","path":"/customer/private"}]',
    )
    app = BurrowApp(
        DemoBroker(), store, settings=settings, settings_path=tmp_path / "settings.json"
    )
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("8")
        picker = app.query_one("#query-source", Select)
        await wait_until(lambda: picker.value == f"saved:{session}")
        editor = app.query_one(SqlEditor)
        popup = app.query_one(CompletionPopup)
        editor.load_text("SELECT payload_json->>'/customer/i")
        editor.focus()
        editor.move_cursor((0, len(editor.text)))
        await pilot.pause()
        assert not popup.display
        await pilot.press("ctrl+space")
        try:
            await wait_until(sample_started.is_set)
            await pilot.press("d")
            assert editor.text.endswith("/customer/id")
            assert not popup.display
        finally:
            release_sample.set()
        await wait_until(lambda: popup.display)
        assert all("hidden" not in field.pointer for field in editor.fields)
        await pilot.press("enter")
        assert editor.text == "SELECT payload_json->>'/customer/id'"
        assert not popup.display
