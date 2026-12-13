import asyncio
import threading

import pytest
from textual.widgets import Button, Select, Static

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings
from burrow.core.history import History
from burrow.core.models import Delivery, Source, capture_time
from burrow.query import view as query_view
from burrow.query.sql_editor import SqlEditor

pytestmark = pytest.mark.e2e


async def wait_until(predicate):
    async with asyncio.timeout(6):
        while not predicate():
            await asyncio.sleep(0.03)


async def test_sql_problems_navigate_and_apply_only_explicitly(tmp_path):
    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("8")
        editor = app.query_one(SqlEditor)
        misspelled_messages = "messages".replace("ss", "s", 1)
        sql = f"SELECT routng_key FROM messages;\nSELECT * FROM {misspelled_messages}"  # noqa: S608
        editor.load_text(sql)
        editor.focus()
        await wait_until(lambda: len(app.query_view.issues) == 2)
        assert editor.text == sql
        assert editor.issue_lines.keys() == {0, 1}
        assert editor.get_line(0).spans
        assert "!" in editor.render_line(0).text
        await pilot.press("f8")
        assert editor.cursor_location == (0, 7)
        await pilot.press("f8")
        assert editor.cursor_location == (1, 14)
        assert "Did you mean messages" in str(
            app.query_one("#query-diagnostic-message", Static).content
        )
        assert await pilot.click("#query-fix-issue")
        assert editor.text.endswith("SELECT * FROM messages")
        await wait_until(lambda: len(app.query_view.issues) == 1)
        assert editor.issue_lines.keys() == {0}


async def test_diagnostic_worker_drops_stale_checks_and_manual_mode_works(tmp_path, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    diagnose = query_view.diagnose_sql

    def slow_diagnose(sql, *args, **kwargs):
        if "bad_column" in sql:
            started.set()
            release.wait(5)
        return diagnose(sql, *args, **kwargs)

    monkeypatch.setattr(query_view, "diagnose_sql", slow_diagnose)
    app = BurrowApp(
        DemoBroker(),
        None,
        settings=Settings(query_diagnostics=False),
        settings_path=tmp_path / "settings.json",
    )
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("8")
        editor = app.query_one(SqlEditor)
        editor.load_text("SELECT bad_column FROM messages")
        editor.focus()
        await pilot.pause()
        assert not started.is_set()
        await pilot.press("f9")
        try:
            await wait_until(started.is_set)
            editor.load_text("SELECT routing_key FROM messages")
            assert editor.text == "SELECT routing_key FROM messages"
            await pilot.press("f9")
        finally:
            release.set()
        await wait_until(lambda: app.query_view.checked_sql == editor.text)
        assert not app.query_view.issues
        assert "No SQL problems" in str(app.query_one("#query-diagnostic-message", Static).content)


async def test_manual_json_warning_loads_the_sample_without_blocking_sql(tmp_path):
    history = History(tmp_path / "history.sqlite")
    history.initialize()
    session = history.start("demo", Source("Stream", "orders"))
    history.append(
        session, Delivery(capture_time(), "", "sample", b'{"item":{"known":"secret"}}', "{}")
    )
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
        editor.load_text("SELECT payload_json->>'/item/missing' FROM messages")
        editor.focus()
        await pilot.press("f9")
        await wait_until(lambda: bool(app.query_view.issues))
        assert app.query_view.issues[0].warning
        assert not app.query_one("#query-fix-issue", Button).display
