from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    DataTable,
    Input,
    Label,
    Select,
    SelectionList,
    Static,
    Switch,
    TextArea,
)

from burrow.catalog.shared import Bundle, CatalogError
from burrow.catalog.store import MessageDraft
from burrow.catalog.transport import CatalogSource
from burrow.catalog.workspace import SharedCatalogs, SourceState, masked_entry, review_text
from burrow.core.file_paths import PathRequest
from burrow.core.models import terminal_text
from burrow.ui.file_picker import PathField
from burrow.ui.widgets import Question

if TYPE_CHECKING:
    from burrow.app import BurrowApp


class CatalogReviewScreen(ModalScreen[bool]):
    BINDINGS = [("escape", "back", "Back")]

    def __init__(self, title: str, text: str, confirm: str = "") -> None:
        super().__init__()
        self.heading = title
        self.text = text
        self.confirm = confirm

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label(self.heading, classes="dialog-title", markup=False)
            with VerticalScroll():
                yield Static(self.text, markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Back", id="shared-back")
                if self.confirm:
                    yield Button(self.confirm, id="shared-confirm", variant="warning")

    @on(Button.Pressed, "#shared-confirm")
    def accept(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#shared-back")
    def action_back(self) -> None:
        self.dismiss(False)


class CatalogSourceScreen(ModalScreen[CatalogSource | None]):
    BINDINGS = [("escape", "back", "Cancel")]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label("Add shared catalog", classes="dialog-title")
            with VerticalScroll():
                yield Label("Alias")
                yield Input(id="shared-source-alias", placeholder="team-fixtures")
                yield Label("Source")
                yield Select(
                    [
                        ("Git", "git"),
                        ("HTTPS", "https"),
                        ("Artifactory", "artifactory"),
                        ("S3", "s3"),
                    ],
                    value="git",
                    allow_blank=False,
                    id="shared-source-kind",
                )
                yield Label("Repository or catalog directory URL")
                yield Input(
                    id="shared-source-url", placeholder="ssh://git@example.com/team/catalog.git"
                )
                with Vertical(id="shared-source-git"):
                    yield Label("Git release branch")
                    yield Input("main", id="shared-source-branch")
                    with Horizontal(classes="switch-row"):
                        yield Label("Allow explicit direct pushes")
                        yield Switch(id="shared-source-direct")
                with Vertical(id="shared-source-s3"):
                    yield Label("S3-compatible HTTPS endpoint (optional)")
                    yield Input(id="shared-source-endpoint")
                with Horizontal(classes="switch-row"):
                    yield Label("Check for updates at startup")
                    yield Switch(True, id="shared-source-startup")
            yield Label("", id="shared-source-error", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Add source", id="shared-source-save", variant="primary")
                yield Button("Cancel", id="shared-source-cancel")

    def on_mount(self) -> None:
        self.source_kind()

    @on(Select.Changed, "#shared-source-kind")
    def source_kind(self) -> None:
        kind = self.query_one("#shared-source-kind", Select).value
        self.query_one("#shared-source-git").display = kind == "git"
        self.query_one("#shared-source-s3").display = kind == "s3"

    @on(Button.Pressed, "#shared-source-save")
    def save_source(self) -> None:
        kind = str(self.query_one("#shared-source-kind", Select).value)
        source = CatalogSource(
            self.query_one("#shared-source-alias", Input).value.strip(),
            kind,
            self.query_one("#shared-source-url", Input).value.strip(),
            self.query_one("#shared-source-branch", Input).value.strip()
            if kind == "git"
            else "main",
            self.query_one("#shared-source-endpoint", Input).value.strip() if kind == "s3" else "",
            kind == "git" and self.query_one("#shared-source-direct", Switch).value,
            self.query_one("#shared-source-startup", Switch).value,
        )
        try:
            source.validate()
        except ValueError as exc:
            self.query_one("#shared-source-error", Label).update(terminal_text(str(exc)))
        else:
            self.dismiss(source)

    @on(Button.Pressed, "#shared-source-cancel")
    def action_back(self) -> None:
        self.dismiss(None)


@dataclass(frozen=True)
class ReleaseInput:
    id: str
    name: str
    bump: str
    notes: str
    minimum: str
    entries: set[str]
    output: Path | None
    direct: bool


class CatalogReleaseScreen(ModalScreen[ReleaseInput | None]):
    BINDINGS = [("escape", "back", "Cancel")]

    def __init__(
        self, state: SourceState, drafts: list[MessageDraft], previous: Bundle | None
    ) -> None:
        super().__init__()
        self.state = state
        self.drafts = drafts
        self.previous = previous

    def compose(self) -> ComposeResult:
        hosted = self.state.source.kind in {"https", "artifactory"}
        known_id = self.state.index.id if self.state.index else ""
        with Vertical(classes="dialog tool-dialog"):
            yield Label("Prepare catalog release", classes="dialog-title")
            with VerticalScroll():
                yield Label("Catalog ID (required for a new catalog)")
                yield Input(known_id, id="shared-release-id", disabled=bool(known_id))
                yield Label("Catalog name")
                yield Input(
                    self.previous.name if self.previous else self.state.source.alias,
                    id="shared-release-name",
                )
                yield Label("Choose local drafts · Space selects")
                yield SelectionList[str](
                    *[
                        (
                            Text(terminal_text(f"{entry.group or 'Ungrouped'} / {entry.title}")),
                            entry.key,
                        )
                        for entry in self.drafts
                    ],
                    id="shared-release-entries",
                )
                yield Label("Version bump")
                yield Select.from_values(
                    ("patch", "minor", "major"),
                    value="patch",
                    allow_blank=False,
                    id="shared-release-bump",
                )
                yield Label("Release notes")
                yield TextArea(id="shared-release-notes")
                yield Label("Minimum Burrow version")
                yield Input(
                    self.previous.min_burrow if self.previous else "0.0.0",
                    id="shared-release-min",
                )
                if hosted:
                    yield Label("Bundle output directory")
                    yield PathField(
                        PathRequest("Choose bundle output folder", "folder", new_folder=True),
                        control_id="shared-release-output",
                    )
                elif self.state.source.direct:
                    with Horizontal(classes="switch-row"):
                        yield Label("Push directly to the release branch")
                        yield Switch(id="shared-release-direct")
            yield Label("", id="shared-release-error", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Review release", id="shared-release-review", variant="primary")
                yield Button("Cancel", id="shared-release-cancel")

    @on(Button.Pressed, "#shared-release-review")
    def review(self) -> None:
        entries = set(self.query_one("#shared-release-entries", SelectionList).selected)
        if not entries:
            self.query_one("#shared-release-error", Label).update(
                "Select at least one local draft."
            )
            return
        outputs = self.query("#shared-release-output").results(Input)
        output = next((field.value.strip() for field in outputs), "")
        if self.state.source.kind in {"https", "artifactory"} and not output:
            self.query_one("#shared-release-error", Label).update(
                "Choose a bundle output directory."
            )
            return
        direct = any(field.value for field in self.query("#shared-release-direct").results(Switch))
        self.dismiss(
            ReleaseInput(
                self.query_one("#shared-release-id", Input).value.strip(),
                self.query_one("#shared-release-name", Input).value.strip(),
                str(self.query_one("#shared-release-bump", Select).value),
                self.query_one("#shared-release-notes", TextArea).text,
                self.query_one("#shared-release-min", Input).value.strip(),
                entries,
                Path(output).expanduser() if output else None,
                direct,
            )
        )

    @on(Button.Pressed, "#shared-release-cancel")
    def action_back(self) -> None:
        self.dismiss(None)


class SharedCatalogScreen(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Close")]
    SOURCE_ACTIONS = ("sync", "rollback", "release", "startup", "remove", "tag")

    def __init__(self, workspace: SharedCatalogs) -> None:
        super().__init__()
        self.workspace = workspace
        self.sources: dict[str, SourceState] = {}
        self.bundle: Bundle | None = None
        self.filtered: list[MessageDraft] = []
        self.busy = False

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog", id="shared-catalog-dialog"):
            yield Label("Shared catalogs", classes="dialog-title")
            with Horizontal(classes="shared-source-row"):
                yield Select([], prompt="Choose a source", id="shared-source")
                yield Input(
                    id="shared-version",
                    placeholder="Version",
                    tooltip="Enter latest to follow releases",
                )
                yield Button("Review sync", id="shared-sync", variant="primary")
            yield Label("", id="shared-active", markup=False)
            yield Input(id="shared-filter", placeholder="Filter cached entries")
            yield DataTable(id="shared-entries", cursor_type="row", zebra_stripes=True)
            with Horizontal(classes="tool-actions"):
                yield Button("Preview", id="shared-open", disabled=True)
                yield Button("Copy to local", id="shared-copy", disabled=True)
                yield Button("Rollback", id="shared-rollback")
                yield Button("Release", id="shared-release")
                yield Button("Tag", id="shared-tag")
            yield Label("", id="shared-status", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Add source", id="shared-add")
                yield Button("Startup check", id="shared-startup")
                yield Button("Remove", id="shared-remove")
                yield Button("Close", id="shared-close")

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("Title", "Group", "Format")
        self.controls()
        self.reload_sources()

    def choice(self) -> str:
        value = self.query_one("#shared-source", Select).value
        return value if isinstance(value, str) else ""

    def selected(self) -> MessageDraft | None:
        row = self.query_one("#shared-entries", DataTable).cursor_row
        return self.filtered[row] if 0 <= row < len(self.filtered) else None

    def status(self, text: str) -> None:
        self.query_one("#shared-status", Label).update(terminal_text(text))

    def controls(self) -> None:
        state = self.sources.get(self.choice())
        for action in self.SOURCE_ACTIONS:
            self.query_one(f"#shared-{action}", Button).disabled = self.busy or state is None
        if state and (state.source.kind != "git" or self.bundle is None):
            self.query_one("#shared-tag", Button).disabled = True
        if self.bundle is None:
            self.query_one("#shared-rollback", Button).disabled = True
        for action in ("open", "copy"):
            self.query_one(f"#shared-{action}", Button).disabled = (
                self.busy or self.selected() is None
            )
        self.query_one("#shared-add", Button).disabled = self.busy
        self.query_one("#shared-source", Select).disabled = self.busy
        if state:
            self.query_one("#shared-startup", Button).label = (
                "Startup check on" if state.source.startup else "Startup check off"
            )

    @work(exclusive=True, group="shared-sources")
    async def reload_sources(self, selected: str = "") -> None:
        try:
            states = await asyncio.to_thread(self.workspace.sources)
        except (CatalogError, OSError, sqlite3.Error) as exc:
            self.error(exc)
            return
        self.sources = {state.source.alias: state for state in states}
        select = self.query_one("#shared-source", Select)
        select.set_options((alias, alias) for alias in self.sources)
        select.value = (
            selected if selected in self.sources else next(iter(self.sources), Select.NULL)
        )
        self.load_active()

    @on(Select.Changed, "#shared-source")
    @work(exclusive=True, group="shared-active")
    async def load_active(self) -> None:
        state = self.sources.get(self.choice())
        self.bundle = None
        self.filter_entries()
        active = self.query_one("#shared-active", Label)
        if state is None:
            active.update("Add a source to browse its releases.")
            return
        version = state.current or "No cached release"
        mode = f"Pinned {state.pin}" if state.pin else "Following latest"
        active.update(terminal_text(f"{version} · {mode}"))
        try:
            self.bundle = await asyncio.to_thread(self.workspace.cached, state)
        except (CatalogError, OSError, sqlite3.Error) as exc:
            self.error(exc)
        self.filter_entries()

    @on(Input.Changed, "#shared-filter")
    def filter_entries(self) -> None:
        term = self.query_one("#shared-filter", Input).value.strip().casefold()
        self.filtered = (
            [
                entry
                for entry in self.bundle.messages
                if term in f"{entry.title} {entry.group} {entry.key}".casefold()
            ]
            if self.bundle
            else []
        )
        table = self.query_one("#shared-entries", DataTable)
        table.clear()
        for entry in self.filtered:
            table.add_row(
                Text(terminal_text(entry.title)),
                Text(terminal_text(entry.group)),
                "AMQP" if entry.kind == "amqp" else "Delivery Stream",
                key=entry.key,
            )
        self.controls()

    @on(DataTable.RowHighlighted, "#shared-entries")
    def row_changed(self) -> None:
        self.controls()

    def error(self, exc: Exception) -> None:
        self.status(
            str(exc) if isinstance(exc, CatalogError) else "Could not read or write catalog data."
        )

    @on(Button.Pressed, "#shared-add, #shared-remove, #shared-startup")
    @work(group="shared-action")
    async def configure(self, event: Button.Pressed) -> None:
        if self.busy:
            return
        self.busy = True
        alias = self.choice()
        self.controls()
        try:
            if event.button.id == "shared-add":
                source = await self.app.push_screen_wait(CatalogSourceScreen())
                if source is None:
                    return
                await asyncio.to_thread(self.workspace.add, source)
                alias = source.alias
                self.status("Source added. Review a sync to cache its entries.")
            elif event.button.id == "shared-remove":
                if not await self.app.push_screen_wait(
                    Question(
                        "Remove shared catalog?", f"Remove {alias} and its local cache?", "Remove"
                    )
                ):
                    return
                await asyncio.to_thread(self.workspace.remove, alias)
                self.status("Source and local cache removed.")
            else:
                state = self.sources[alias]
                await asyncio.to_thread(self.workspace.set_startup, alias, not state.source.startup)
                self.status("Startup check updated.")
            await self.reload_sources(alias).wait()
        except (CatalogError, OSError, sqlite3.Error) as exc:
            self.error(exc)
        finally:
            self.busy = False
            self.controls()

    @on(Button.Pressed, "#shared-sync, #shared-rollback")
    @work(group="shared-action")
    async def sync(self, event: Button.Pressed) -> None:
        alias = self.choice()
        if self.busy or not alias:
            return
        self.busy = True
        self.controls()
        version = self.query_one("#shared-version", Input).value.strip() or None
        rollback = event.button.id == "shared-rollback"
        self.status(
            "Preparing offline rollback…" if rollback else "Checking the remote index and bundle…"
        )
        try:
            review = await asyncio.to_thread(
                self.workspace.review_rollback if rollback else self.workspace.review,
                alias,
                version,
            )
            approved = await self.app.push_screen_wait(
                CatalogReviewScreen(
                    "Review rollback" if rollback else "Review catalog sync",
                    review_text(review),
                    "Apply release",
                )
            )
            if approved:
                await asyncio.to_thread(self.workspace.apply, review)
                self.query_one("#shared-version", Input).clear()
                await self.reload_sources(alias).wait()
                self.status(f"Active release {review.bundle.version}.")
            else:
                self.status("Review closed.")
        except (CatalogError, OSError, sqlite3.Error) as exc:
            self.error(exc)
        finally:
            self.busy = False
            self.controls()

    @on(Button.Pressed, "#shared-open, #shared-copy")
    @on(DataTable.RowSelected, "#shared-entries")
    @work(group="shared-action")
    async def entry_action(self, event: Button.Pressed | DataTable.RowSelected) -> None:
        entry = self.selected()
        if self.busy or entry is None:
            return
        self.busy = True
        self.controls()
        try:
            app = cast("BurrowApp", self.app)
            if isinstance(event, Button.Pressed) and event.button.id == "shared-copy":
                await asyncio.to_thread(self.workspace.copy, self.choice(), entry.key)
                app.publish_workspace.reload()
                self.status("Copied to the local draft catalog.")
            else:
                row = await asyncio.to_thread(masked_entry, entry, app.settings.mask_rules())
                text = row["payload_json"] or row["decoded_text"] or "Payload preview unavailable."
                props = json.dumps(
                    {
                        field: json.loads(row[field])
                        if field in {"properties", "headers"}
                        else row[field]
                        for field in ("exchange", "routing_key", "properties", "headers")
                        if row[field] is not None
                    },
                    indent=2,
                )
                await self.app.push_screen_wait(
                    CatalogReviewScreen(
                        terminal_text(entry.title),
                        terminal_text(f"{text[:8192]}\n\n{props[:4096]}", multiline=True),
                    )
                )
        except (CatalogError, OSError, sqlite3.Error, ValueError) as exc:
            self.error(exc)
        finally:
            self.busy = False
            self.controls()

    @on(Button.Pressed, "#shared-release, #shared-tag")
    @work(group="shared-action")
    async def release(self, event: Button.Pressed) -> None:
        state = self.sources.get(self.choice())
        if self.busy or state is None:
            return
        self.busy = True
        self.controls()
        alias = state.source.alias
        try:
            if event.button.id == "shared-tag":
                version = self.query_one("#shared-version", Input).value.strip() or state.current
                if version and await self.app.push_screen_wait(
                    Question(
                        "Tag merged catalog release?",
                        terminal_text(f"{alias} / {version}"),
                        "Push tag",
                    )
                ):
                    self.status(await asyncio.to_thread(self.workspace.tag, alias, version))
                return
            drafts = await asyncio.to_thread(self.workspace.catalog.entries)
            if not drafts:
                self.status("Save or copy local drafts before preparing a release.")
                return
            form = await self.app.push_screen_wait(CatalogReleaseScreen(state, drafts, self.bundle))
            if form is None:
                return
            self.status("Preparing release and checking payloads…")
            review = await asyncio.to_thread(
                self.workspace.review_release,
                alias,
                catalog_id=form.id,
                name=form.name,
                bump=form.bump,
                notes=form.notes,
                minimum=form.minimum,
                keys=form.entries,
            )
            if state.source.kind in {"https", "artifactory"}:
                action = "Write bundle"
                detail = str(form.output)
            elif state.source.kind == "git" and not form.direct:
                action = "Push review branch"
                detail = f"Merge into {state.source.branch}"
            else:
                action = "Publish release"
                detail = "Direct release" if form.direct else "Update the S3 index"
            approved = await self.app.push_screen_wait(
                CatalogReviewScreen(
                    "Review publication",
                    terminal_text(detail) + "\n\n" + review_text(review),
                    action,
                )
            )
            if approved:
                self.status(
                    await asyncio.to_thread(
                        self.workspace.publish, review, direct=form.direct, output=form.output
                    )
                )
            else:
                self.status("Review closed.")
        except (CatalogError, OSError, sqlite3.Error, ValueError) as exc:
            self.error(exc)
        finally:
            self.busy = False
            self.controls()

    @on(Button.Pressed, "#shared-close")
    def action_close(self) -> None:
        if not self.busy:
            self.dismiss(None)
