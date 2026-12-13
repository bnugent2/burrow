from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, Label, Select, Static, TextArea

from burrow.broker.client import DemoBroker
from burrow.catalog.shared import CatalogError
from burrow.catalog.shared_view import SharedCatalogScreen
from burrow.catalog.store import Catalog, MessageDraft
from burrow.catalog.workspace import SharedCatalogs
from burrow.core.file_paths import PathRequest
from burrow.core.models import terminal_text
from burrow.ui.file_picker import FilePicker, PathField
from burrow.ui.widgets import Question

if TYPE_CHECKING:
    from burrow.app import BurrowApp


class CatalogEditor(ModalScreen[MessageDraft | None]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, draft: MessageDraft) -> None:
        super().__init__()
        self.draft = draft

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label("Save to message catalog", classes="dialog-title")
            with VerticalScroll():
                yield Label("Title")
                yield Input(self.draft.title, id="catalog-title", max_length=120)
                yield Label("Group")
                yield Input(self.draft.group, id="catalog-group", max_length=120)
                yield Label("Description")
                yield TextArea(self.draft.description, id="catalog-description")
            yield Label("", id="catalog-error", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Cancel", id="catalog-cancel")
                yield Button("Save", variant="primary", id="catalog-save")

    @on(Button.Pressed, "#catalog-cancel")
    def cancel(self) -> None:
        self.action_cancel()

    def action_cancel(self) -> None:
        if not self.query_one("#catalog-save", Button).disabled:
            self.dismiss()

    @on(Button.Pressed, "#catalog-save")
    @work
    async def save(self) -> None:
        button = self.query_one("#catalog-save", Button)
        if button.disabled:
            return
        button.disabled = True
        draft = replace(
            self.draft,
            title=self.query_one("#catalog-title", Input).value.strip(),
            group=self.query_one("#catalog-group", Input).value.strip(),
            description=self.query_one("#catalog-description", TextArea).text,
        )
        app = cast("BurrowApp", self.app)
        try:
            await asyncio.to_thread(app.publish_workspace.catalog.save, draft)
        except ValueError as exc:
            self.query_one("#catalog-error", Label).update(str(exc))
        except OSError, sqlite3.Error:
            self.query_one("#catalog-error", Label).update(
                "Cannot write the local message catalog."
            )
        else:
            app.publish_workspace.reload()
            if self.is_current:
                self.dismiss(draft)
        finally:
            button.disabled = False


class CollectionFile(ModalScreen[tuple[Path, str | None] | None]):
    BINDINGS = [("escape", "dismiss", "Cancel")]

    def __init__(self, groups: list[str], selected: str | None, output: str) -> None:
        super().__init__()
        self.output = output
        self.groups = groups
        self.selected = (
            groups.index(selected) if selected is not None and selected in groups else -1
        )

    def compose(self) -> ComposeResult:
        verb = "Export"
        with Vertical(classes="dialog"):
            yield Label(f"{verb} message collection", classes="dialog-title")
            yield Label(
                "The file includes saved message bodies and headers. Existing files are preserved.",
                markup=False,
            )
            if self.groups:
                yield Select(
                    [
                        ("All groups", -1),
                        *(
                            (terminal_text(group) or "Ungrouped", index)
                            for index, group in enumerate(self.groups)
                        ),
                    ],
                    value=self.selected,
                    allow_blank=False,
                    id="collection-group",
                )
            yield PathField(
                PathRequest(
                    "Save message collection",
                    "save",
                    Path(self.output) / "messages.json",
                    new_folder=True,
                ),
                control_id="collection-file",
            )
            with Horizontal(classes="tool-actions"):
                yield Button("Cancel", id="collection-cancel")
                yield Button(verb, variant="primary", id="collection-confirm")

    @on(Input.Submitted, "#collection-file")
    @on(Button.Pressed, "#collection-confirm")
    def confirm(self) -> None:
        value = self.query_one("#collection-file", Input).value.strip()
        if value:
            group = None
            if self.groups:
                index = self.query_one("#collection-group", Select).value
                if isinstance(index, int) and index >= 0:
                    group = self.groups[index]
            self.dismiss((Path(value).expanduser(), group))

    @on(Button.Pressed, "#collection-cancel")
    def cancel(self) -> None:
        self.dismiss(None)


class PublishWorkspace(Vertical):
    def __init__(self, catalog: Catalog) -> None:
        super().__init__(id="publish")
        self.catalog = catalog
        self.entries: list[MessageDraft] = []
        self.filtered: list[MessageDraft] = []

    def compose(self) -> ComposeResult:
        with Horizontal(classes="view-heading"):
            yield Label("Publish", classes="view-title")
            yield Button("New AMQP", id="catalog-new-amqp", variant="primary")
            yield Button("New Delivery Stream", id="catalog-new-delivery")
        with Horizontal(classes="toolbar"):
            yield Input(placeholder="Filter saved messages", id="catalog-filter")
            yield Button("Import", id="catalog-import")
            yield Button("Export", id="catalog-export")
            yield Button("Shared catalogs", id="catalog-shared")
        yield DataTable(id="catalog-table", cursor_type="row", zebra_stripes=True)
        yield Static(
            "Save messages from either composer to build your catalog.",
            id="catalog-summary",
            markup=False,
        )
        with Horizontal(classes="toolbar"):
            yield Button("Open draft", id="catalog-open", disabled=True)
            yield Button("Edit details", id="catalog-edit", disabled=True)
            yield Button("Delete", id="catalog-delete", disabled=True)
        yield Label("", id="catalog-status", markup=False)

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("Group", "Title", "Format", "Exchange", "Routing key")
        app = cast("BurrowApp", self.app)
        if not isinstance(app.broker, DemoBroker):
            self.check_shared_catalogs(SharedCatalogs(app.settings_path))

    @on(Button.Pressed, "#catalog-shared")
    def shared(self) -> None:
        app = cast("BurrowApp", self.app)
        app.push_screen(SharedCatalogScreen(SharedCatalogs(app.settings_path)))

    @work(exclusive=True, group="shared-startup")
    async def check_shared_catalogs(self, workspace: SharedCatalogs) -> None:
        try:
            sources = await asyncio.to_thread(workspace.sources)
        except OSError, ValueError, sqlite3.Error:
            return
        available = []
        for state in sources:
            if not state.source.startup or state.current is None:
                continue
            try:
                update = await asyncio.to_thread(workspace.check, state.source.alias)
            except CatalogError, OSError, sqlite3.Error:
                continue
            if update:
                available.append(state.source.alias)
        if available:
            self.notify(
                terminal_text(", ".join(available)), title="Shared catalog updates", markup=False
            )

    def open(self) -> None:
        self.query_one("#catalog-filter").focus()
        self.reload()

    @work(exclusive=True, group="catalog-load")
    async def reload(self) -> None:
        try:
            self.entries = await asyncio.to_thread(self.catalog.entries)
        except OSError, sqlite3.Error, ValueError, TypeError:
            self.status("Cannot read the local message catalog.")
            return
        self.filter_entries()

    def status(self, message: str) -> None:
        self.query_one("#catalog-status", Label).update(terminal_text(message))

    @on(Input.Changed, "#catalog-filter")
    def filter_entries(self) -> None:
        term = self.query_one(Input).value.casefold()
        self.filtered = [
            draft
            for draft in self.entries
            if term
            in " ".join((draft.title, draft.group, draft.description, draft.routing_key)).casefold()
        ]
        table = self.query_one(DataTable)
        table.clear()
        for draft in self.filtered:
            table.add_row(
                *(
                    Text(terminal_text(value))
                    for value in (
                        draft.group or "Ungrouped",
                        draft.title,
                        "AMQP" if draft.kind == "amqp" else "Delivery Stream",
                        draft.exchange or "(default)",
                        draft.routing_key,
                    )
                ),
                key=draft.key,
            )
        self.preview()

    def selected(self) -> MessageDraft | None:
        row = self.query_one(DataTable).cursor_row
        return self.filtered[row] if 0 <= row < len(self.filtered) else None

    @on(DataTable.RowHighlighted, "#catalog-table")
    def preview(self) -> None:
        draft = self.selected()
        for action in ("open", "edit", "delete"):
            self.query_one(f"#catalog-{action}", Button).disabled = draft is None
        self.query_one("#catalog-summary", Static).update(
            terminal_text(draft.description, multiline=True)
            if draft and draft.description
            else (
                "Open this draft to review its destination and payload."
                if draft
                else "Save messages from either composer to build your catalog."
            )
        )

    def compose_message(self, kind: str, draft: MessageDraft | None = None) -> None:
        from burrow.publish.delivery_view import DeliveryPublishScreen
        from burrow.publish.publishing import PublishScreen

        broker = cast("BurrowApp", self.app).broker
        screen = (
            PublishScreen(broker, draft=draft)
            if kind == "amqp"
            else DeliveryPublishScreen(broker, "", "", draft=draft)
        )
        self.app.push_screen(screen)

    @on(Button.Pressed, "#catalog-new-amqp, #catalog-new-delivery")
    def new_message(self, event: Button.Pressed) -> None:
        self.compose_message("amqp" if event.button.id == "catalog-new-amqp" else "delivery")

    @on(Button.Pressed, "#catalog-open")
    @on(DataTable.RowSelected, "#catalog-table")
    def open_draft(self) -> None:
        if draft := self.selected():
            self.compose_message(draft.kind, draft)

    @on(Button.Pressed, "#catalog-edit")
    def edit_draft(self) -> None:
        if draft := self.selected():
            self.app.push_screen(CatalogEditor(draft))

    @on(Button.Pressed, "#catalog-delete")
    def delete_draft(self) -> None:
        if draft := self.selected():
            self.app.push_screen(
                Question("Delete saved message?", terminal_text(draft.title), "Delete"),
                lambda confirmed: self.delete(draft.key) if confirmed else None,
            )

    @work
    async def delete(self, key: str) -> None:
        try:
            await asyncio.to_thread(self.catalog.delete, key)
        except OSError, sqlite3.Error:
            self.status("Cannot delete the saved message.")
        else:
            self.status("Saved message deleted.")
            self.reload()

    @on(Button.Pressed, "#catalog-import")
    @work
    async def import_collection(self) -> None:
        output = cast("BurrowApp", self.app).settings.output
        path = await self.app.push_screen_wait(
            FilePicker(PathRequest("Import message collection", "open", output))
        )
        if path is not None:
            await self.transfer(path, None, importing=True).wait()

    @on(Button.Pressed, "#catalog-export")
    def export_collection(self) -> None:
        selected = self.selected()
        self.app.push_screen(
            CollectionFile(
                sorted({item.group for item in self.entries}, key=str.casefold),
                selected.group if selected else None,
                cast("BurrowApp", self.app).settings.output,
            ),
            lambda result: self.transfer(*result, importing=False) if result else None,
        )

    @work
    async def transfer(self, path: Path, group: str | None, *, importing: bool) -> None:
        try:
            if importing:
                count = await asyncio.to_thread(self.catalog.import_file, path)
            else:
                count = await asyncio.to_thread(self.catalog.export_file, path, group)
        except (OSError, sqlite3.Error, ValueError) as exc:
            self.status(
                str(exc)
                if isinstance(exc, ValueError)
                else "Cannot read or create the collection file. Check the path and permissions."
            )
        else:
            self.status(f"{'Imported' if importing else 'Exported'} {count} saved messages.")
            if importing:
                self.reload()
