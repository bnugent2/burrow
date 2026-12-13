import asyncio

import pytest
from textual.widgets import Button, DataTable, Input, Select, TextArea

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings
from burrow.core.history import History
from burrow.core.models import Delivery, Source, capture_time
from burrow.query.builder import Field
from burrow.query.builder_view import BuilderEdit

pytestmark = pytest.mark.e2e


async def until(predicate):
    async with asyncio.timeout(8):
        while not predicate():
            await asyncio.sleep(0.03)


async def test_build_filter_group_export_and_reload_with_keyboard_at_compact_size(tmp_path):
    history = History(tmp_path / "history.sqlite")
    history.initialize()
    session = history.start("demo", Source("Stream", "orders"))
    for key, body in (
        ("order.paid", b'{"region":"North","customer":"hidden"}'),
        ("order.paid", b'{"region":"North","customer":"hidden"}'),
        ("order.created", b'{"region":"South","customer":"hidden"}'),
    ):
        history.append(session, Delivery(capture_time(), "orders", key, body, "{}"))
    settings = Settings(
        output=str(tmp_path),
        query_mask_rules='[{"target":"json","path":"/customer"}]',
        query_diagnostics=False,
    )
    app = BurrowApp(
        DemoBroker(), history, settings=settings, settings_path=tmp_path / "settings.json"
    )
    async with app.run_test(size=(80, 24)) as pilot:

        async def press_button(selector):
            app.screen.query_one(selector, Button).focus()
            await pilot.press("enter")

        await pilot.press("8")
        source = app.query_one("#query-source", Select)
        await until(lambda: source.value == f"saved:{session}")
        await press_button("#query-builder-new")
        await until(lambda: app.query_view.editor_draft.builder is not None)
        await press_button("#builder-fields")
        await until(lambda: isinstance(app.screen, BuilderEdit))
        app.screen.query_one("#builder-field", Select).value = Field("payload_json")
        await pilot.pause()
        app.screen.query_one("#builder-pointer", Input).value = "/region"
        app.screen.query_one("#builder-alias", Input).value = "area"
        await press_button("#builder-apply")
        await until(lambda: app.query_view.result is not None and app.query_view.cancel is None)

        await press_button("#builder-filters")
        await until(lambda: isinstance(app.screen, BuilderEdit))
        form = app.screen
        await until(lambda: bool(form.suggestions))
        assert form.query_one("#builder-apply").region.bottom <= form.size.height
        assert form.suggestions[Field("routing_key")] == ("order.paid", "order.created")
        assert not form.suggestions[Field("payload_json", "/customer")]
        form.query_one("#builder-suggestion", Select).value = "order.paid"
        await until(lambda: form.query_one("#builder-value", Input).value == "order.paid")
        await press_button("#builder-apply")
        await until(lambda: app.query_view.result is not None and app.query_view.cancel is None)

        await press_button("#builder-group")
        await until(lambda: isinstance(app.screen, BuilderEdit))
        await press_button("#builder-apply")
        await until(lambda: app.query_view.result is not None and app.query_view.cancel is None)
        builder_result = app.query_view.result
        assert builder_result.rows == (("North", 2),)
        assert "GROUP BY 1" in app.query_one("#builder-sql", TextArea).text
        assert app.query_one("#query-results", DataTable).region.height > 0

        await press_button("#query-export")
        app.screen.query_one("#query-export-path", Input).value = str(tmp_path / "groups.csv")
        app.screen.query_one("#query-export-scope", Select).value = "all"
        await press_button("#query-form-submit")
        await until(lambda: (tmp_path / "groups.csv").exists() and app.query_view.cancel is None)
        assert (tmp_path / "groups.csv").read_text().splitlines() == ["area,count", "North,2"]

        await press_button("#query-saved-open")
        app.screen.query_one("#query-name", Input).value = "Paid by region"
        await press_button("#query-form-save")
        await until(lambda: not app.query_view.editor_draft.dirty)
        await press_button("#query-saved-open")
        app.screen.query_one("#query-saved", Select).value = "0"
        await press_button("#query-form-submit")
        await until(lambda: app.query_view.editor_draft.title == "Paid by region")
        await until(lambda: app.query_view.result is not None and app.query_view.cancel is None)
        assert app.query_view.result == builder_result
        await press_button("#builder-open-sql")
        await until(lambda: app.query_view.editor_draft.title == "Builder SQL")
        await press_button("#query-run")
        await until(lambda: app.query_view.result is not None and app.query_view.cancel is None)
        assert app.query_view.result == builder_result
