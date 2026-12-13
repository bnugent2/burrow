from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

from rich.text import Text
from textual import events, on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, OptionList
from textual.widgets.option_list import Option

from burrow.core.file_paths import (
    PathRequest,
    existing_folder,
    list_folder,
    path_text,
    resolve_path,
)
from burrow.core.models import terminal_text
from burrow.ui.system_picker import available_picker, choose_system


class PathInput(Input):
    """Accept the formats terminals use when dropping a single filesystem item."""

    class Pasted(Message):
        def __init__(self, control: PathInput, previous: str, error: str = "") -> None:
            super().__init__()
            self.field = control
            self.previous = previous
            self.error = error

    def _on_paste(self, event: events.Paste) -> None:
        event.prevent_default()
        event.stop()
        previous = self.value
        try:
            self.value = path_text(event.text)
        except ValueError as exc:
            self.post_message(self.Pasted(self, previous, str(exc)))
        else:
            self.cursor_position = len(self.value)
            self.post_message(self.Pasted(self, previous))


class PathField(Horizontal):
    """Inline path with a browser while keeping the form's editable value."""

    def __init__(self, request: PathRequest, *, control_id: str) -> None:
        super().__init__(classes="path-field")
        self.request = request
        self.control_id = control_id

    def compose(self) -> ComposeResult:
        yield PathInput(str(self.request.initial), id=self.control_id)
        yield Button("Browse…", classes="path-browse", tooltip=self.request.title)

    @on(Button.Pressed, ".path-browse")
    def browse(self, event: Button.Pressed) -> None:
        event.stop()
        field = self.query_one(PathInput)

        def apply(path: Path | None) -> None:
            if path is not None and field.is_mounted:
                field.value = str(path)

        self.app.push_screen(FilePicker(replace(self.request, initial=field.value)), apply)

    @on(PathInput.Pasted)
    def pasted(self, event: PathInput.Pasted) -> None:
        if event.error:
            self.notify(event.error, severity="warning", markup=False)


class FilePicker(ModalScreen[Path | None]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, request: PathRequest) -> None:
        super().__init__()
        self.request = request
        self.directory: Path | None = None
        self.entries: list[tuple[Path, bool]] = []
        self.system = available_picker()
        self.native_busy = False

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog", id="file-picker"):
            yield Label(self.request.title, classes="dialog-title", markup=False)
            with Horizontal(classes="file-location-row"):
                yield PathInput(
                    placeholder="Drop, paste, or enter a path",
                    id="file-location",
                    tooltip="Drop or paste one path, or enter a directory to browse.",
                )
                yield Button("Go", id="file-go")
            with Horizontal(classes="file-navigation"):
                yield Button("Up", id="file-up")
                yield Button("Home", id="file-home")
                yield Button("Working folder", id="file-working")
            yield OptionList(id="file-entries")
            if self.request.mode == "save":
                yield PathInput(placeholder="Filename", id="file-name")
            yield Label("Loading folder…", id="file-status", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button(
                    {"open": "Open", "save": "Use filename", "folder": "Choose folder"}[
                        self.request.mode
                    ],
                    id="file-use",
                    variant="primary",
                )
                if self.system:
                    yield Button("System dialog…", id="file-native")
                yield Button("Cancel", id="file-cancel")

    def on_mount(self) -> None:
        self.query_one("#file-location", PathInput).focus()
        self.start()

    @work(exclusive=True, group="file-picker")
    async def start(self) -> None:
        try:
            initial = await asyncio.to_thread(
                resolve_path, str(self.request.initial or "."), Path.cwd(), literal=True
            )
            directory = await asyncio.to_thread(existing_folder, initial)
            is_directory = initial == directory
            is_open = self.request.mode == "open"
            is_file = is_open and not is_directory and await asyncio.to_thread(initial.is_file)
            await self.show_folder(directory, update_location=False)
        except (OSError, ValueError, RuntimeError) as exc:
            self.error(exc)
            return
        location = self.query_one("#file-location", PathInput)
        if self.request.mode == "save" and not is_directory:
            filename = self.query_one("#file-name", PathInput)
            if not filename.value:
                filename.value = initial.name
        if location.value:
            return
        new_destination = self.request.new_folder and (
            self.request.mode == "folder" or not is_directory and initial.parent != directory
        )
        location.value = str(initial if is_file or new_destination else directory)
        location.action_select_all()

    def status(self, text: str, *, error: bool = False) -> None:
        label = self.query_one("#file-status", Label)
        label.update(terminal_text(text))
        label.set_class(error, "form-error")

    def error(self, exc: Exception) -> None:
        self.status(
            str(exc)
            if isinstance(exc, ValueError)
            else "Could not access the location. Choose another path.",
            error=True,
        )

    async def show_folder(self, path: Path, *, update_location: bool = True) -> None:
        self.status("Loading folder…")
        rows = await asyncio.to_thread(
            list_folder, path, folders_only=self.request.mode == "folder"
        )
        self.directory = path
        self.entries = rows
        if update_location:
            self.query_one("#file-location", PathInput).value = str(path)
        options = self.query_one("#file-entries", OptionList)
        options.set_options(
            Option(
                Text(terminal_text(entry.name) + ("/" if directory else "")),
                id=str(index),
            )
            for index, (entry, directory) in enumerate(rows)
        )
        self.query_one("#file-up", Button).disabled = path == path.parent
        self.status(
            "Drop or paste one path."
            if rows
            else "No matching items. Use Up or enter another path."
        )

    @on(Button.Pressed, "#file-up, #file-home, #file-working")
    @work(exclusive=True, group="file-picker")
    async def navigate(self, event: Button.Pressed) -> None:
        try:
            match event.button.id:
                case "file-up":
                    if self.directory is not None:
                        await self.show_folder(self.directory.parent)
                case "file-home":
                    await self.show_folder(Path.home())
                case _:
                    await self.show_folder(Path.cwd())
        except (OSError, ValueError, RuntimeError) as exc:
            self.error(exc)

    @on(OptionList.OptionSelected, "#file-entries")
    @work(exclusive=True, group="file-picker")
    async def select_entry(self, event: OptionList.OptionSelected) -> None:
        if event.option_id is None:
            return
        index = int(event.option_id)
        if index >= len(self.entries):
            return
        path, directory = self.entries[index]
        try:
            if directory:
                await self.show_folder(path)
            elif self.request.mode == "save":
                self.query_one("#file-name", PathInput).value = path.name
            else:
                self.query_one("#file-location", PathInput).value = str(path)
                self.status(f"Selected {path.name}")
        except (OSError, ValueError) as exc:
            self.error(exc)

    @on(PathInput.Pasted)
    def input_pasted(self, event: PathInput.Pasted) -> None:
        if event.error:
            self.status(event.error, error=True)
            return
        value = event.field.value
        if event.field.id == "file-name" and (
            Path(value).is_absolute() or value.startswith(("~/", "~\\"))
        ):
            event.field.value = event.previous
            self.query_one("#file-location", PathInput).value = value
        self.status("Path entered. Confirm to use it.")

    @on(events.Paste)
    def list_pasted(self, event: events.Paste) -> None:
        event.stop()
        try:
            self.query_one("#file-location", PathInput).value = path_text(event.text)
        except ValueError as exc:
            self.error(exc)
        else:
            self.status("Path entered. Confirm to use it.")

    def path_at(self, value: str, base: Path) -> Path:
        if not value.strip():
            raise ValueError("Enter a file or folder path.")
        # A browsed path can contain quotes or backslashes literally.
        if "\n" not in value and "\r" not in value and "\x00" not in value and "://" not in value:
            exact = resolve_path(value, base, literal=True)
            if exact.exists() or exact.is_symlink():
                return exact
        return resolve_path(value, base)

    @on(Input.Submitted, "#file-location")
    @on(Button.Pressed, "#file-go")
    @work(exclusive=True, group="file-picker")
    async def go(self) -> None:
        await self.handle_location(browse=True)

    @on(Input.Submitted, "#file-name")
    @on(Button.Pressed, "#file-use")
    @work(exclusive=True, group="file-picker")
    async def finish(self) -> None:
        await self.handle_location(browse=False)

    async def handle_location(self, *, browse: bool) -> None:
        location = self.query_one("#file-location", PathInput).value
        try:
            path = await asyncio.to_thread(self.path_at, location, self.directory or Path.cwd())
            directory = await asyncio.to_thread(path.is_dir)
            if directory and (browse or self.request.mode == "open"):
                await self.show_folder(path)
                return
            if self.request.mode == "save" and directory:
                name = self.query_one("#file-name", PathInput).value
                if not name.strip():
                    raise ValueError("Enter a filename.")
                path = await asyncio.to_thread(self.path_at, name, path)
            if browse and self.request.mode == "folder":
                raise ValueError("Choose an existing folder to browse.")
            await asyncio.to_thread(self.request.validate, path)
            if browse:
                self.status("Path entered. Confirm to use it.")
                return
        except (OSError, ValueError, RuntimeError) as exc:
            self.error(exc)
        else:
            self.dismiss(path)

    @on(Button.Pressed, "#file-native")
    @work(exclusive=True, group="file-native")
    async def system_dialog(self) -> None:
        if not self.system or self.native_busy:
            return
        button = self.query_one("#file-native", Button)
        use = self.query_one("#file-use", Button)
        self.native_busy = button.disabled = use.disabled = True
        self.status("System dialog open…")
        try:
            directory = self.directory or Path.cwd()
            name = (
                self.query_one("#file-name", PathInput).value if self.request.mode == "save" else ""
            )
            picked = await choose_system(self.system, self.request, directory, name)
            if picked is None:
                self.status("Choose an item or enter a path.")
                return
            path = await asyncio.to_thread(resolve_path, picked, directory, literal=True)
            await asyncio.to_thread(self.request.validate, path)
        except (OSError, ValueError, RuntimeError) as exc:
            self.error(exc)
        else:
            self.dismiss(path)
        finally:
            self.native_busy = button.disabled = use.disabled = False

    @on(Button.Pressed, "#file-cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)
