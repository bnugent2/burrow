import asyncio
from pathlib import Path

from textual import events
from textual.widgets import Button, Input, Label, OptionList, TabbedContent, TextArea

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.file_paths import PathRequest
from burrow.publish.delivery_view import DeliveryPublishScreen
from burrow.ui.file_picker import FilePicker, PathField


async def until(predicate):
    async with asyncio.timeout(12):
        while not predicate():
            await asyncio.sleep(0.025)


async def test_picker_browses_folders_and_accepts_terminal_paste(tmp_path):
    folder = tmp_path / "fixtures"
    folder.mkdir()
    source = folder / "some data.json"
    source.write_bytes(b'{"id":1}')
    results = []
    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json", quiet=True)
    async with app.run_test(size=(80, 24)) as pilot:
        picker = FilePicker(PathRequest("Open payload", "open", tmp_path))
        await app.push_screen(picker, results.append)
        await until(lambda: picker.directory == tmp_path)
        options = picker.query_one("#file-entries", OptionList)
        assert options.option_count == 1
        options.focus()
        options.highlighted = 0
        await pilot.press("enter")
        await until(lambda: picker.directory == folder)
        assert options.option_count == 1
        await pilot.pause()
        options.focus()
        await pilot.pause()
        app.post_message(events.Paste(source.as_uri()))
        await until(lambda: picker.query_one("#file-location", Input).value == str(source))
        picker.query_one("#file-go", Button).press()
        await pilot.pause()
        assert not results
        picker.query_one("#file-use", Button).press()
        await until(lambda: results == [source])


async def test_save_picker_refuses_overwrite_and_allows_cancelled_system_dialog(
    tmp_path, monkeypatch
):
    old = tmp_path / "existing.json"
    old.write_text("keep me")
    ready = asyncio.Event()
    results = []
    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json", quiet=True)
    monkeypatch.setattr("burrow.ui.file_picker.available_picker", lambda: "zenity")

    async def system(_tool, request, directory, name):
        assert request.mode == "save"
        assert directory == tmp_path and name == old.name
        ready.set()
        return None

    monkeypatch.setattr("burrow.ui.file_picker.choose_system", system)
    async with app.run_test(size=(80, 24)) as pilot:
        picker = FilePicker(PathRequest("Save fixture", "save", old))
        await app.push_screen(picker, results.append)
        await until(lambda: picker.query_one("#file-name", Input).value == old.name)
        picker.query_one("#file-use", Button).press()
        await until(
            lambda: "already exists" in str(picker.query_one("#file-status", Label).render())
        )
        picker.query_one("#file-native", Button).press()
        await asyncio.wait_for(ready.wait(), 8)
        await pilot.pause()
        assert not results and old.read_text() == "keep me"
        picker.query_one("#file-name", Input).value = "new.json"
        picker.query_one("#file-use", Button).press()
        await until(lambda: results == [tmp_path / "new.json"])
        assert not results[0].exists()


async def test_delivery_loads_a_dropped_file_through_picker(tmp_path):
    source = tmp_path / "test payload.json"
    source.write_text('{"Delivery":"fixture"}')
    broker = DemoBroker()
    app = BurrowApp(broker, None, settings_path=tmp_path / "settings.json", quiet=True)
    async with app.run_test(size=(80, 24)) as pilot:
        screen = DeliveryPublishScreen(broker, "", "test.example.v1")
        await app.push_screen(screen)
        await pilot.pause()
        screen.query_one("#delivery-load", Button).press()
        await until(lambda: isinstance(app.screen, FilePicker) and app.screen.directory is not None)
        await pilot.pause()
        app.post_message(events.Paste(source.as_uri()))
        await until(lambda: app.screen.query_one("#file-location", Input).value == str(source))
        app.screen.query_one("#file-use", Button).press()
        await until(lambda: screen.query_one("#delivery-body", TextArea).text == source.read_text())


async def test_settings_folder_browse_updates_field_and_leaves_settings_unsaved(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json", quiet=True)
    async with app.run_test(size=(90, 28)) as pilot:
        app.switch_view("settings")
        await pilot.pause()
        app.query_one("#settings-tabs", TabbedContent).active = "cfg-preferences"
        await pilot.pause()
        field = app.query_one("#cfg-agent_export_dir", Input)
        row = field.parent
        assert isinstance(row, PathField)
        assert not field.value
        row.query_one(".path-browse", Button).press()
        await until(lambda: isinstance(app.screen, FilePicker) and app.screen.directory is not None)
        await pilot.pause()
        app.screen.query_one("#file-use", Button).press()
        await until(lambda: field.value == str(Path.cwd()))
        assert not app.settings.agent_export_dir
