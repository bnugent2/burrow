"""Textual workbench for captured and live messages."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from itertools import batched, islice
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, TypedDict, cast

from rich.console import RenderableType
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import (
    Button,
    DataTable,
    Input,
    Label,
    OptionList,
    Select,
    Static,
    Switch,
    TextArea,
)
from textual.worker import Worker

from burrow.broker.client import Broker, BrokerError, DemoBroker
from burrow.core.config import Settings, write_private
from burrow.core.file_paths import PathRequest
from burrow.core.history import History
from burrow.core.models import Delivery, Source, terminal_text
from burrow.publish.delivery_stream import topology_dataset
from burrow.query.builder import BuilderSpec, compile_builder, load_builder
from burrow.query.builder_view import BuilderEdit, BuilderPanel, Step
from burrow.query.drafts import QueryDraft
from burrow.query.engine import (
    DEFAULT_SQL,
    SCHEMA,
    QueryError,
    QueryMessage,
    QueryResult,
    ResultLayout,
    StreamBuffer,
    project,
    query_rows,
    run_query,
    saved_message,
    saved_messages,
)
from burrow.query.export import export_result
from burrow.query.sql_completion import discover_fields
from burrow.query.sql_diagnostics import SqlIssue, diagnose_sql
from burrow.query.sql_editor import CompletionPopup, SqlEditor
from burrow.query.sql_tools import SqlTarget, explain_sql, format_sql, query_target
from burrow.query.tabs import QueryTabs
from burrow.ui.file_picker import PathField
from burrow.ui.widgets import DeliveryContext, Question

if TYPE_CHECKING:
    from burrow.app import BurrowApp


@dataclass(frozen=True)
class QueryInput:
    messages: tuple[QueryMessage, ...] = ()
    history: History | None = None
    session: int = 0
    through: int = 0

    def read(self) -> Iterable[QueryMessage]:
        if self.history is not None:
            return saved_messages(self.history, self.session, self.through)
        return self.messages

    def message(self, key: int) -> QueryMessage | None:
        if self.history is not None:
            return saved_message(self.history, self.session, key, self.through)
        return next((message for message in self.messages if message.key == key), None)


@dataclass(frozen=True)
class SavedQuery:
    sql: str
    layout: ResultLayout
    name: str = ""
    builder: BuilderSpec | None = None


@dataclass(frozen=True)
class QueryRun:
    capture: QueryInput
    sql: str
    layout: ResultLayout
    config: Settings
    parameters: tuple[str | int, ...] = ()
    builder: BuilderSpec | None = None


class EngineOptions(TypedDict, total=False):
    masking: bool
    declarations: bool
    timeout: float
    memory_mb: int
    cancelled: threading.Event | None
    parameters: tuple[str | int, ...]


class QueryForm(ModalScreen[object]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(
        self,
        form: str,
        *,
        columns: tuple[str, ...] = (),
        layout: ResultLayout | None = None,
        saved: tuple[SavedQuery, ...] = (),
        directory: str = "",
    ) -> None:
        super().__init__()
        self.form = form
        self.columns = columns
        self.result_layout = layout or ResultLayout()
        self.saved = saved
        self.directory = directory

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog", id="query-form"):
            yield Label(
                {"layout": "Result columns", "export": "Export query", "saved": "Queries"}[
                    self.form
                ],
                classes="dialog-title",
            )
            if self.form == "layout":
                options = [
                    (terminal_text(f"{i}. {name}")[:76], str(i))
                    for i, name in enumerate(self.columns, 1)
                ]
                yield Label("Visible columns in order, by number. Blank shows all.")
                yield Input(
                    ",".join(map(str, self.result_layout.columns)),
                    placeholder="Example  3,1,2",
                    id="query-order",
                )
                yield Select(
                    [("SQL order", "0"), *options],
                    value=str(self.result_layout.sort),
                    allow_blank=False,
                    id="query-sort",
                )
                with Horizontal(classes="query-switch"):
                    yield Label("Descending")
                    yield Switch(self.result_layout.descending, id="query-desc")
                yield Select(
                    [("No column filter", "0"), *options],
                    value=str(self.result_layout.filter_column),
                    allow_blank=False,
                    id="query-filter-column",
                )
                yield Input(
                    self.result_layout.contains, placeholder="Contains text", id="query-filter"
                )
            elif self.form == "export":
                yield PathField(
                    PathRequest(
                        "Save query results",
                        "save",
                        Path(self.directory) / "query.csv",
                        (".csv", ".jsonl", ".parquet"),
                        new_folder=True,
                    ),
                    control_id="query-export-path",
                )
                yield Select(
                    [("Current result", "current"), ("All matching rows", "all")],
                    value="current",
                    allow_blank=False,
                    id="query-export-scope",
                )
                yield Label(
                    "Use the .csv, .jsonl or .parquet extension. Masking applies to every export."
                )
            else:
                yield Select(
                    [
                        (
                            ("Builder · " if item.builder is not None else "")
                            + terminal_text(item.name or item.sql.splitlines()[0])[:65],
                            str(index),
                        )
                        for index, item in enumerate(self.saved)
                    ],
                    prompt="Named and recent queries",
                    id="query-saved",
                )
                yield Input(placeholder="Name for this query", id="query-name")
            yield Label("", id="query-form-error", markup=False)
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="query-form-cancel")
                yield Button(
                    {"layout": "Apply", "export": "Export", "saved": "Open"}[self.form],
                    variant="primary",
                    id="query-form-submit",
                )
                if self.form == "saved":
                    yield Button("Save named", id="query-form-save")

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#query-form-cancel, #query-form-submit, #query-form-save")
    def choose(self, event: Button.Pressed) -> None:
        if event.button.id == "query-form-cancel":
            self.action_cancel()
            return
        try:
            if self.form == "layout":
                raw = self.query_one("#query-order", Input).value
                order = tuple(int(item.strip()) for item in raw.split(",")) if raw.strip() else ()
                if len(set(order)) != len(order) or any(
                    not 1 <= i <= len(self.columns) for i in order
                ):
                    raise ValueError("Enter each visible column number once.")
                self.dismiss(
                    ResultLayout(
                        order,
                        int(str(self.query_one("#query-sort", Select).value)),
                        self.query_one("#query-desc", Switch).value,
                        int(str(self.query_one("#query-filter-column", Select).value)),
                        self.query_one("#query-filter", Input).value,
                    )
                )
            elif self.form == "export":
                value = self.query_one("#query-export-path", Input).value.strip()
                if not value:
                    raise ValueError("Enter an export file path.")
                self.dismiss(
                    (
                        Path(value).expanduser(),
                        self.query_one("#query-export-scope", Select).value == "all",
                    )
                )
            elif event.button.id == "query-form-save":
                name = self.query_one("#query-name", Input).value.strip()
                if not name or len(name) > 80:
                    raise ValueError("Enter a name of up to 80 characters.")
                self.dismiss(name)
            else:
                selection = self.query_one("#query-saved", Select).value
                if selection is Select.NULL:
                    raise ValueError("Choose a named or recent query.")
                self.dismiss(self.saved[int(str(selection))])
        except ValueError as exc:
            self.query_one("#query-form-error", Label).update(str(exc))


class QueryView(Vertical):
    BINDINGS = [
        Binding("ctrl+enter", "run", "Run SQL"),
        Binding("f9", "check_sql", "Check SQL"),
        Binding("f8", "next_issue", "Next problem", show=False),
        Binding("escape", "cancel", "Cancel query", show=False),
    ]

    def __init__(self) -> None:
        super().__init__(id="query")
        self.sources: dict[str, Source] = {}
        self.snapshot: tuple[QueryMessage, ...] = ()
        self.buffer: StreamBuffer | None = None
        self.stream_worker: Worker | None = None
        self.live_source: str | None = None
        self.live_query: tuple[SqlTarget, str] | None = None
        self.live_tab_key: str | None = None
        self.refresh_timer: Timer | None = None
        self.cancel: threading.Event | None = None
        self.result_layout = ResultLayout()
        self.layout_sql = DEFAULT_SQL
        self.saved: tuple[SavedQuery, ...] = ()
        self.library_lock = asyncio.Lock()
        self.result: QueryResult | None = None
        self.columns: tuple[str, ...] = ()
        self.last_run: QueryRun | None = None
        self.builder_timer: Timer | None = None
        self.field_source = ""
        self.field_revision = 0
        self.field_sample_time = float("-inf")
        self.field_worker: Worker | None = None
        self.diagnostic_timer: Timer | None = None
        self.diagnostic_revision = 0
        self.diagnostics_manual = False
        self.diagnostic_text = ""
        self.checked_sql: str | None = None
        self.issues: tuple[SqlIssue, ...] = ()
        self.issue_index = 0
        self.query_tabs = QueryTabs()
        self.editor_draft = self.query_tabs.active_draft
        self.result_scope = ""

    @property
    def burrow(self) -> BurrowApp:
        return cast("BurrowApp", self.app)

    def compose(self) -> ComposeResult:
        yield self.query_tabs
        with Horizontal(classes="query-toolbar"):
            yield Select[str]([], prompt="Choose a query source", id="query-source")
            yield Button("Reload", id="query-reload")
            yield Button("Snapshot", id="query-snapshot", disabled=True)
            yield Button("Follow", id="query-follow", disabled=True)
            yield Button("Watches", id="query-watch-rules", disabled=True)
        with Horizontal(classes="query-toolbar"):
            yield Button("Run SQL", id="query-run", variant="primary")
            yield Button("Cancel", id="query-cancel", disabled=True)
            yield Button("Schema", id="query-schema")
            yield Button("Queries", id="query-saved-open")
            yield Button("Builder", id="query-builder-new")
            yield Button("Columns", id="query-layout", disabled=True)
            yield Button("Export", id="query-export", disabled=True)
            yield Button("Format", id="query-format")
            yield Button("Plan", id="query-plan")
        yield Label("Statement · line 1", id="query-run-scope", markup=False)
        yield SqlEditor(DEFAULT_SQL)
        panel = BuilderPanel(id="query-builder-panel")
        panel.display = False
        yield panel
        yield CompletionPopup(id="query-completions")
        with Horizontal(id="query-diagnostics"):
            yield Static("", id="query-diagnostic-message", markup=False)
            yield Button("Next", id="query-next-issue")
            yield Button("Apply fix", id="query-fix-issue")
        yield Static("Choose a saved session or stream.", id="query-status", markup=False)
        yield Label("", id="query-buffer", markup=False)
        yield DataTable(cursor_type="row", id="query-results")

    def status(self, text: str) -> None:
        self.query_one("#query-status", Static).update(terminal_text(text, multiline=True))

    def open(self) -> None:
        self.query_tabs.start(
            self.burrow.settings_path.with_suffix(".query-tabs.json"),
            enabled=self.burrow.settings.restore_query_tabs,
        )
        self.query_one(SqlEditor).automatic_completion = self.burrow.settings.query_autocomplete
        self.query_one("#query-source").focus()
        self.reload_sources()
        self.queue_sql_check()
        self.queue_builder_preview()

    def reset_sources(self) -> None:
        self.stop_follow()
        self.sources.clear()
        self.snapshot = ()
        self.buffer = None
        self.live_source = None
        self.invalidate()
        self.reload_sources()

    def invalidate(self) -> None:
        self.query_tabs.restore_enabled = self.burrow.settings.restore_query_tabs
        self.clear_completion_fields()
        self.query_one(SqlEditor).automatic_completion = self.burrow.settings.query_autocomplete
        self.queue_sql_check()
        self.clear_results()
        self.queue_builder_preview()

    def clear_results(self) -> None:
        self.action_cancel()
        self.last_run = None
        self.result = None
        self.columns = ()
        self.query_one("#query-results", DataTable).clear(columns=True)
        self.query_one("#query-layout", Button).disabled = True
        self.query_one("#query-export", Button).disabled = True

    @on(QueryTabs.Status)
    def show_tab_status(self, event: QueryTabs.Status) -> None:
        self.status(event.text)

    @on(QueryTabs.Activated)
    def switch_draft(self, event: QueryTabs.Activated) -> None:
        if event.draft is self.editor_draft:
            return
        self.remember_draft()
        self.editor_draft = event.draft
        self.clear_results()
        editor = self.query_one(SqlEditor)
        editor.dismiss_completion()
        self.result_layout = event.draft.layout
        self.layout_sql = event.draft.layout_sql
        self.show_query_mode()
        editor.load_text(event.draft.sql)
        editor.move_cursor(editor.sql_location(event.draft.cursor))
        if event.draft.builder is not None:
            self.query_one("#builder-fields", Button).focus()
            self.status("Choose a source or edit the builder steps.")
            self.queue_builder_preview()
        else:
            editor.focus()
            self.status("Ready to run SQL.")
        self.update_run_scope()

    def remember_draft(self) -> None:
        editor = self.query_one(SqlEditor)
        draft = self.editor_draft
        sql, cursor = (
            (draft.sql, 0) if draft.builder is not None else (editor.text, editor.offset_in_sql())
        )
        if (draft.sql, draft.cursor, draft.layout, draft.layout_sql) != (
            sql,
            cursor,
            self.result_layout,
            self.layout_sql,
        ):
            draft.sql, draft.cursor = sql, cursor
            draft.layout, draft.layout_sql = self.result_layout, self.layout_sql
            self.query_tabs.changed(draft)

    def selected_target(self) -> SqlTarget | None:
        editor = self.query_one(SqlEditor)
        selection = tuple(editor.offset_at(location) for location in editor.selection)
        return query_target(editor.text, editor.offset_in_sql(), (selection[0], selection[1]))

    @on(TextArea.SelectionChanged, "#query-sql")
    def update_run_scope(self) -> None:
        self.remember_draft()
        if self.editor_draft.builder is not None:
            return
        editor = self.query_one(SqlEditor)
        target = self.selected_target()
        label = (
            target.describe(editor.text, editor.document.newline) if target else "No SQL selected"
        )
        self.query_one("#query-run-scope", Label).update(label)

    @on(Button.Pressed, "#query-reload")
    def reload_requested(self) -> None:
        self.clear_completion_fields()
        self.reload_sources()

    @work(exclusive=True, group="query-sources")
    async def reload_sources(self) -> None:
        app = self.burrow
        picker = self.query_one("#query-source", Select)
        broker = app.broker
        options: list[tuple[str, str]] = []
        try:
            if app.initialize_history is not None:
                await asyncio.shield(app.initialize_history)
            if app.store is not None:
                sessions = await asyncio.to_thread(app.store.sessions)
                options.extend(
                    (
                        terminal_text(f"Saved #{session.key}  {session.label}"),
                        f"saved:{session.key}",
                    )
                    for session in sessions
                )
        except OSError, sqlite3.Error:
            self.status("Could not load saved sessions. Check the capture database.")
        if app.broker is not broker:
            return
        if self.snapshot:
            options.append(("Last queue snapshot", "snapshot"))
        # Keep local history usable while broker discovery is still in flight.
        self.source_options(
            picker,
            options + [(terminal_text(source.label), key) for key, source in self.sources.items()],
        )
        try:
            sources = await broker.topology()
        except BrokerError as exc:
            sources = []
            self.status(str(exc))
        if app.broker is not broker:
            return
        self.sources = {
            f"{source.kind}:{source.name}": source
            for source in sources
            if source.kind in {"Queue", "Stream"}
        }
        options.extend((terminal_text(source.label), key) for key, source in self.sources.items())
        self.source_options(picker, options)

    @staticmethod
    def source_options(picker: Select, options: list[tuple[str, str]]) -> None:
        selected = picker.value
        picker.set_options(options)
        keys = {key for _, key in options}
        if selected in keys:
            picker.value = selected
        elif options:
            picker.value = options[0][1]

    @on(Select.Changed, "#query-source")
    def source_changed(self, event: Select.Changed) -> None:
        selected = str(self.query_one("#query-source", Select).value)
        if selected != self.field_source:
            self.field_source = selected
            self.clear_completion_fields()
            if self.editor_draft.builder is not None:
                self.clear_results()
                self.queue_builder_preview()
        source = self.sources.get(str(event.value))
        broker = self.burrow.broker
        self.query_one("#query-snapshot", Button).disabled = not (
            source
            and source.kind == "Queue"
            and not broker.read_only
            and not (broker.delivery_stream and topology_dataset(source.name))
        )
        following = self.stream_worker is not None and not self.stream_worker.is_finished
        follow = self.query_one("#query-follow", Button)
        follow.label = "Stop follow" if following else "Follow"
        follow.disabled = not (following or (source and source.kind == "Stream"))
        self.query_one("#query-watch-rules", Button).disabled = not (
            source and source.kind == "Stream"
        )
        self.show_buffer()

    @on(Button.Pressed, "#query-watch-rules")
    def edit_watch_rules(self) -> None:
        selected = str(self.query_one("#query-source", Select).value)
        source = self.sources.get(selected)
        if source is not None and source.kind == "Stream":
            self.burrow.edit_watch_rules(self.burrow.broker, source)

    def clear_completion_fields(self) -> None:
        self.field_revision += 1
        self.field_sample_time = float("-inf")
        editor = self.query_one(SqlEditor)
        editor.dismiss_completion()
        if editor.fields:
            editor.update_fields(())
            self.queue_sql_check()

    @on(OptionList.OptionSelected, "#query-completions")
    def choose_completion(self, event: OptionList.OptionSelected) -> None:
        self.query_one(SqlEditor).accept_completion(event.option_index)

    @on(SqlEditor.FieldsRequested)
    def request_completion_fields(self) -> None:
        if monotonic() - self.field_sample_time < 30:
            return
        if self.field_worker is not None and not self.field_worker.is_finished:
            return
        source = str(self.query_one("#query-source", Select).value)
        store = self.burrow.store
        if source.startswith("saved:") and store is not None:
            messages = saved_messages(store, int(source.removeprefix("saved:")))
        elif source == self.live_source and self.buffer is not None and self.buffer.entries:
            messages = tuple(message for _, message in islice(reversed(self.buffer.entries), 64))
        elif source == "snapshot":
            messages = self.snapshot
        else:
            return
        self.field_worker = self.sample_completion_fields(
            messages, self.burrow.settings, self.field_revision, source
        )

    @work(group="query-completion")
    async def sample_completion_fields(
        self, messages: Iterable[QueryMessage], config: Settings, revision: int, source: str
    ) -> None:
        try:
            fields = await asyncio.to_thread(
                discover_fields,
                messages,
                config.mask_rules(),
                declarations=config.query_message_masks,
            )
        except OSError, sqlite3.Error, LookupError, ValueError:
            fields = ()
        if (
            revision == self.field_revision
            and self.query_one("#query-source", Select).value == source
        ):
            self.field_sample_time = monotonic()
            editor = self.query_one(SqlEditor)
            if fields != editor.fields:
                editor.update_fields(fields)
                if self.burrow.settings.query_diagnostics or self.diagnostics_manual:
                    self.queue_sql_check(manual=self.diagnostics_manual)

    @on(TextArea.Changed, "#query-sql")
    def editor_sql_changed(self) -> None:
        self.update_run_scope()
        if self.editor_draft.builder is not None:
            return
        if self.diagnostics_manual and self.query_one(SqlEditor).text == self.diagnostic_text:
            return
        self.queue_sql_check()

    def queue_sql_check(self, *, manual: bool = False) -> None:
        if self.diagnostic_timer is not None:
            self.diagnostic_timer.stop()
            self.diagnostic_timer = None
        self.diagnostic_revision += 1
        self.diagnostics_manual = manual
        self.checked_sql = None
        self.issues = ()
        editor = self.query_one(SqlEditor)
        self.diagnostic_text = editor.text
        editor.set_issues(())
        self.query_one("#query-diagnostics").display = False
        if self.editor_draft.builder is not None:
            return
        config = self.burrow.settings
        revision = self.diagnostic_revision
        if manual:
            self.check_sql(revision, manual=True)
        elif config.query_diagnostics and self.display:
            self.diagnostic_timer = self.set_timer(
                config.query_diagnostic_delay / 1000, lambda: self.check_sql(revision)
            )

    def action_check_sql(self) -> None:
        self.queue_sql_check(manual=True)

    @work(exclusive=True, group="query-diagnostics")
    async def check_sql(self, revision: int, *, manual: bool = False) -> None:
        if revision != self.diagnostic_revision or not self.display:
            return
        editor = self.query_one(SqlEditor)
        sql = editor.text
        if "->" in sql or "json_extract" in sql.casefold():
            self.request_completion_fields()
        fields = editor.fields
        issues = await asyncio.to_thread(
            diagnose_sql, sql, fields, memory_mb=self.burrow.settings.query_memory
        )
        if revision != self.diagnostic_revision or editor.text != sql or fields != editor.fields:
            return
        self.checked_sql = sql
        self.issues = issues
        self.issue_index = 0
        editor.set_issues(issues)
        try:
            self.show_issue(manual=manual)
        except NoMatches:  # the view's widgets were removed while the check ran
            return

    def show_issue(self, *, manual: bool = False) -> None:
        panel = self.query_one("#query-diagnostics")
        issue = self.issues[self.issue_index] if self.issues else None
        panel.display = issue is not None or manual
        message = self.query_one("#query-diagnostic-message", Static)
        message.set_class(issue is not None and issue.warning, "query-warning")
        message.set_class(issue is not None and not issue.warning, "query-error")
        self.query_one("#query-next-issue", Button).display = issue is not None
        self.query_one("#query-fix-issue", Button).display = (
            issue is not None and issue.replacement is not None
        )
        if issue is None:
            message.update("No SQL problems found.")
        else:
            editor = self.query_one(SqlEditor)
            row, column = editor.sql_location(issue.start)
            level = "Warning" if issue.warning else "Error"
            message.update(
                f"{level} {self.issue_index + 1}/{len(self.issues)} · {row + 1}:{column + 1}"
                f" · {issue.message}"
            )

    @on(Button.Pressed, "#query-next-issue")
    def action_next_issue(self) -> None:
        editor = self.query_one(SqlEditor)
        if not self.issues or editor.text != self.checked_sql:
            return
        if editor.cursor_location == editor.sql_location(self.issues[self.issue_index].start):
            self.issue_index = (self.issue_index + 1) % len(self.issues)
        editor.dismiss_completion()
        editor.focus()
        editor.move_cursor(editor.sql_location(self.issues[self.issue_index].start))
        self.show_issue()

    @on(Button.Pressed, "#query-fix-issue")
    def apply_issue_fix(self) -> None:
        editor = self.query_one(SqlEditor)
        if not self.issues or editor.text != self.checked_sql:
            return
        issue = self.issues[self.issue_index]
        if issue.replacement is not None:
            editor.dismiss_completion()
            editor.replace(
                issue.replacement,
                editor.sql_location(issue.start),
                editor.sql_location(issue.end),
                maintain_selection_offset=False,
            )
            editor.focus()

    @on(Button.Pressed, "#query-snapshot")
    def confirm_snapshot(self) -> None:
        broker = self.burrow.broker
        source = self.sources.get(str(self.query_one("#query-source", Select).value))
        if source is None or source.kind != "Queue" or broker.read_only:
            return
        heading = (
            "Snapshot production queue?" if broker.production_risk else "Snapshot and requeue?"
        )

        def confirmed(accept: bool | None) -> None:
            if accept:
                self.read_snapshot(broker, source)

        self.app.push_screen(
            Question(
                heading,
                f"Sample up to 100 messages from {terminal_text(source.name)}. "
                "Reading and requeueing can change order and mark messages redelivered.",
                "Read snapshot",
            ),
            confirmed,
        )

    @work(exclusive=True, group="query-snapshot")
    async def read_snapshot(self, broker: Broker | DemoBroker, source: Source) -> None:
        if self.burrow.broker is not broker or self.burrow.work_in_progress():
            self.status("Finish the running capture or export before taking a snapshot.")
            return
        self.status("Reading queue snapshot…")
        try:
            if isinstance(broker, Broker):
                deliveries = await broker.snapshot(source, 100)
            else:
                async with broker.export_messages(source, 100, 1) as (_, messages):
                    deliveries = [delivery async for delivery in messages]
        except BrokerError as exc:
            self.status(str(exc))
            return
        if self.burrow.broker is not broker:
            return
        self.snapshot = tuple(
            QueryMessage(index, source, broker.vhost, delivery)
            for index, delivery in enumerate(deliveries, 1)
        )
        self.status(f"Snapshot contains {len(self.snapshot):,} messages. Run SQL to query it.")
        worker = self.reload_sources()
        await worker.wait()
        if self.snapshot:
            self.query_one("#query-source", Select).value = "snapshot"

    @on(Button.Pressed, "#query-follow")
    def follow(self) -> None:
        if self.stream_worker is not None and not self.stream_worker.is_finished:
            self.stop_follow()
            return
        source = self.sources.get(str(self.query_one("#query-source", Select).value))
        if source is None or source.kind != "Stream":
            return
        from burrow.ui.widgets import OffsetForm

        broker = self.burrow.broker
        self.app.push_screen(
            OffsetForm(source),
            lambda selection: (
                self.start_follow(broker, selection) if selection is not None else None
            ),
        )

    def start_follow(self, broker: Broker | DemoBroker, source: Source) -> None:
        if self.burrow.broker is not broker or source.kind != "Stream":
            return
        config = self.burrow.settings
        self.buffer = StreamBuffer(config.query_stream_rows, config.query_stream_mb * 1024**2)
        self.clear_completion_fields()
        self.live_source = f"Stream:{source.name}"
        self.live_tab_key = self.editor_draft.key
        self.live_query = None
        self.stream_worker = self.read_stream(broker, source, self.buffer)
        button = self.query_one("#query-follow", Button)
        button.label = "Stop follow"
        button.disabled = False
        self.show_buffer()
        if config.query_refresh:
            self.refresh_timer = self.set_interval(config.query_refresh, self.refresh_stream)
        self.queue_builder_preview()

    def refresh_stream(self) -> None:
        if (
            self.display
            and self.cancel is None
            and self.editor_draft.key == self.live_tab_key
            and self.query_one("#query-source", Select).value == self.live_source
        ):
            if self.editor_draft.builder is not None and self.app.screen is not self.screen:
                return
            if self.live_query is None:
                self.action_run()
            else:
                target, scope = self.live_query
                self.run_target(target, scope)

    def stop_follow(self) -> None:
        self.live_tab_key = None
        self.live_query = None
        if self.refresh_timer is not None:
            self.refresh_timer.stop()
            self.refresh_timer = None
        if self.stream_worker is not None:
            self.stream_worker.cancel()
            self.stream_worker = None
        button = self.query_one("#query-follow", Button)
        button.label = "Follow"
        selection = str(self.query_one("#query-source", Select).value)
        button.disabled = selection not in self.sources or self.sources[selection].kind != "Stream"
        self.show_buffer()

    @work(exclusive=True, group="query-stream")
    async def read_stream(
        self, broker: Broker | DemoBroker, source: Source, buffer: StreamBuffer
    ) -> None:
        async def receive(delivery: Delivery) -> None:
            buffer.append(source, broker.vhost, delivery)
            self.show_buffer()
            await self.burrow.watch_delivery(broker, source, delivery)

        try:
            async with broker.stream(source) as consume:
                await consume(receive)
        except (BrokerError, TimeoutError) as exc:
            self.status(str(exc) or "Stream connection timed out.")
        finally:
            if self.buffer is buffer and self.is_mounted:
                self.stop_follow()

    def show_buffer(self) -> None:
        label = self.query_one("#query-buffer", Label)
        visible = (
            self.buffer is not None
            and self.query_one("#query-source", Select).value == self.live_source
        )
        label.display = visible
        if self.buffer is not None and visible:
            buffer = self.buffer
            label.update(
                f"{len(buffer.entries):,}/{buffer.max_rows:,} buffered  ·  "
                f"{buffer.size / 1024**2:.1f}/{buffer.max_bytes / 1024**2:g} MiB  ·  "
                f"{buffer.dropped:,} dropped"
            )

    @on(Button.Pressed, "#query-run")
    def action_run(self) -> None:
        if self.cancel is not None:
            return
        if self.editor_draft.builder is not None:
            self.preview_builder()
            return
        target = self.selected_target()
        if target is None:
            self.status("Select SQL or move the caret to a statement.")
            return
        editor = self.query_one(SqlEditor)
        self.run_target(target, target.describe(editor.text, editor.document.newline))

    def run_target(self, target: SqlTarget, scope: str) -> None:
        capture = self.capture_input()
        if capture is None:
            self.choose_source_hint()
            return
        if self.query_one("#query-source", Select).value == self.live_source:
            self.live_tab_key = self.editor_draft.key
            self.live_query = target, scope
        sql = target.sql
        layout = self.result_layout if sql == self.layout_sql else ResultLayout()
        self.run(capture, sql, layout, self.burrow.settings, scope=scope)

    def capture_input(self) -> QueryInput | None:
        source = str(self.query_one("#query-source", Select).value)
        store = self.burrow.store
        if source.startswith("saved:") and store is not None:
            return QueryInput(history=store, session=int(source.removeprefix("saved:")))
        if source == self.live_source and self.buffer is not None:
            return QueryInput(self.buffer.snapshot())
        if source == "snapshot":
            return QueryInput(self.snapshot)
        return None

    def choose_source_hint(self) -> None:
        self.status(
            "Choose a saved session, take a queue snapshot or start following a native stream."
        )

    @on(Button.Pressed, "#query-builder-new")
    @work
    async def new_builder(self) -> None:
        spec = BuilderSpec()
        sql = compile_builder(spec).display_sql
        await self.query_tabs.open_draft(QueryDraft("Builder", sql, sql, builder=spec))

    def show_query_mode(self) -> None:
        spec = self.editor_draft.builder
        building = spec is not None
        self.query_one(BuilderPanel).display = building
        for selector in ("#query-sql", "#query-run-scope", "#query-format", "#query-plan"):
            self.query_one(selector).display = not building
        self.query_one("#query-run", Button).label = "Preview" if building else "Run SQL"
        if spec is not None:
            self.query_one("#builder-sql", TextArea).load_text(
                terminal_text(compile_builder(spec).display_sql, multiline=True)
            )
        self.queue_sql_check()

    @on(Button.Pressed, "#builder-fields, #builder-filters, #builder-group, #builder-sort")
    def edit_builder(self, event: Button.Pressed) -> None:
        draft = self.editor_draft
        if draft.builder is None or self.cancel is not None or event.button.id is None:
            return
        step = cast(Step, event.button.id.removeprefix("builder-"))
        capture = self.capture_input()
        messages = (
            saved_messages(capture.history, capture.session)
            if capture is not None and capture.history is not None
            else capture.messages
            if capture is not None
            else ()
        )
        self.app.push_screen(
            BuilderEdit(step, draft.builder, messages, self.burrow.settings.mask_rules()),
            lambda spec: self.apply_builder(draft, spec),
        )

    def apply_builder(self, draft: QueryDraft, spec: BuilderSpec | None) -> None:
        if spec is None or draft is not self.editor_draft or draft.builder == spec:
            return
        draft.builder = spec
        draft.sql = compile_builder(spec).display_sql
        self.query_tabs.changed(draft)
        self.show_query_mode()
        self.clear_results()
        self.queue_builder_preview(force=True)

    def queue_builder_preview(self, *, force: bool = False) -> None:
        if self.builder_timer is not None:
            self.builder_timer.stop()
            self.builder_timer = None
        spec = self.editor_draft.builder
        if spec is not None and self.display and (force or spec != BuilderSpec()):
            self.builder_timer = self.set_timer(0.15, self.preview_when_idle)

    def preview_when_idle(self) -> None:
        self.builder_timer = None
        if self.editor_draft.builder is None or not self.display:
            return
        if self.cancel is not None or self.app.screen is not self.screen:
            self.queue_builder_preview(force=True)
        else:
            self.preview_builder()

    def preview_builder(self) -> None:
        spec = self.editor_draft.builder
        if spec is None:
            return
        capture = self.capture_input()
        if capture is None:
            self.choose_source_hint()
            return
        if self.query_one("#query-source", Select).value == self.live_source:
            self.live_tab_key = self.editor_draft.key
            self.live_query = None
        statement = compile_builder(spec)
        layout = self.result_layout if statement.display_sql == self.layout_sql else ResultLayout()
        self.run(
            capture,
            statement.sql,
            layout,
            self.burrow.settings,
            scope="Builder preview",
            parameters=statement.parameters,
            builder=spec,
        )

    @on(Button.Pressed, "#builder-open-sql")
    @work
    async def open_builder_as_sql(self) -> None:
        spec = self.editor_draft.builder
        if spec is not None:
            sql = compile_builder(spec).display_sql
            layout = self.result_layout if sql == self.layout_sql else ResultLayout()
            await self.query_tabs.open_draft(
                QueryDraft("Builder SQL", sql, sql, layout=layout, layout_sql=sql)
            )

    def busy(self, active: bool) -> None:
        self.cancel = threading.Event() if active else None
        self.query_one("#query-run", Button).disabled = active
        self.query_one("#query-plan", Button).disabled = active
        self.query_one("#query-cancel", Button).disabled = not active
        self.query_one("#query-export", Button).disabled = active or self.result is None
        self.query_one("#query-layout", Button).disabled = active or not self.columns
        for button in self.query_one(BuilderPanel).query(Button):
            button.disabled = active

    @work
    async def run(
        self,
        capture: QueryInput,
        sql: str,
        layout: ResultLayout,
        config: Settings,
        *,
        freeze: bool = True,
        log: bool = True,
        scope: str = "",
        parameters: tuple[str | int, ...] = (),
        builder: BuilderSpec | None = None,
    ) -> None:
        if self.cancel is not None:
            return
        self.busy(True)
        control = self.cancel
        draft = self.editor_draft
        self.status(f"Running {scope.lower()}…" if scope else "Running query…")
        try:
            if capture.history is not None and freeze:
                through = await asyncio.to_thread(capture.history.query_watermark, capture.session)
                capture = replace(capture, through=through)
            result = await asyncio.to_thread(
                self.execute, capture, sql, layout, config, control, parameters
            )
            if draft is not self.editor_draft or (control is not None and control.is_set()):
                if draft is self.editor_draft:
                    self.status("Query cancelled.")
                return
            self.result, self.columns = result, result.schema
            self.last_run = QueryRun(capture, sql, layout, config, parameters, builder)
            self.result_layout = layout
            self.layout_sql = compile_builder(builder).display_sql if builder is not None else sql
            self.result_scope = scope
            self.remember_draft()
            if not await self.render_results(result):
                return
            if log:
                await self.save_query(SavedQuery(self.layout_sql, layout, builder=builder))
        except (QueryError, OSError, sqlite3.Error) as exc:
            if draft is self.editor_draft:
                self.status(
                    str(exc) if isinstance(exc, QueryError) else "Could not read the query source."
                )
        finally:
            if control is not None:
                control.set()
            self.busy(False)

    @staticmethod
    def execute(
        capture: QueryInput,
        sql: str,
        layout: ResultLayout,
        config: Settings,
        control: threading.Event | None,
        parameters: tuple[str | int, ...] = (),
    ) -> QueryResult:
        rules = config.mask_rules()
        options: EngineOptions = {
            "masking": config.query_mask_on_screen,
            "declarations": config.query_message_masks,
            "timeout": config.query_timeout,
            "memory_mb": config.query_memory,
            "cancelled": control,
            "parameters": parameters,
        }
        return run_query(
            capture.read(), sql, rules, max_rows=config.query_rows, layout=layout, **options
        )

    async def render_results(self, result: QueryResult) -> bool:
        table = self.query_one("#query-results", DataTable)
        table.clear(columns=True)
        for index, name in enumerate(result.columns):
            table.add_column(
                Text(terminal_text(name)), key=str(index), width=min(max(len(name), 14), 50)
            )
        for batch in batched(result.rows, 128, strict=False):
            await asyncio.sleep(0)
            if self.result is not result:
                return False
            if self.cancel is not None and self.cancel.is_set():
                self.invalidate()
                self.status("Query cancelled.")
                return False
            table.add_rows(
                [
                    Text(terminal_text(str(value)[:120]))
                    if value is not None
                    else Text("NULL", style="dim")
                    for value in row
                ]
                for row in batch
            )
        status = f"{len(result.rows):,} rows"
        if self.result_scope:
            status += f"  ·  {self.result_scope}"
        if result.truncated:
            status += "  ·  Truncated at the results limit"
        if self.last_run is not None:
            status += "  ·  " + (
                "Masked" if self.last_run.config.query_mask_on_screen else "Masking off"
            )
        self.status(status)
        return True

    @on(Button.Pressed, "#query-cancel")
    def action_cancel(self) -> None:
        if self.cancel is not None:
            self.cancel.set()

    @on(Button.Pressed, "#query-format")
    @work(exclusive=True, group="query-format")
    async def format_editor(self) -> None:
        editor = self.query_one(SqlEditor)
        draft, sql, cursor = self.editor_draft, editor.text, editor.cursor_location
        try:
            formatted = await asyncio.to_thread(format_sql, sql, editor.document.newline)
        except QueryError as error:
            if draft is self.editor_draft and sql == editor.text:
                self.status(str(error))
            return
        if draft is not self.editor_draft or sql != editor.text:
            return
        if sql != formatted:
            editor.dismiss_completion()
            editor.history.checkpoint()
            editor.replace(formatted, (0, 0), editor.document.end, maintain_selection_offset=False)
            editor.history.checkpoint()
            editor.move_cursor(cursor)
            self.status("Formatted SQL.")
        else:
            self.status("SQL formatting is current.")
        editor.focus()

    @on(Button.Pressed, "#query-plan")
    @work
    async def show_plan(self) -> None:
        if self.cancel is not None:
            return
        target = self.selected_target()
        if target is None:
            self.status("Select SQL or move the caret to a statement.")
            return
        editor = self.query_one(SqlEditor)
        scope = target.describe(editor.text, editor.document.newline)
        config, draft = self.burrow.settings, self.editor_draft
        self.busy(True)
        control = self.cancel
        self.status(f"Planning {scope.lower()}…")
        try:
            plan = await asyncio.to_thread(
                explain_sql,
                target.sql,
                memory_mb=config.query_memory,
                timeout=config.query_timeout,
                cancelled=control,
            )
            if (
                self.display
                and draft is self.editor_draft
                and control is not None
                and not control.is_set()
            ):
                self.status("Plan built against the empty workbench schema.")
                self.app.push_screen(
                    DeliveryContext(
                        f"Query plan · {scope}",
                        [
                            Text("Empty workbench schema · unoptimised plan\n\n"),
                            Text(terminal_text(plan, multiline=True)),
                        ],
                    )
                )
        except QueryError as error:
            if draft is self.editor_draft:
                self.status(str(error))
        finally:
            self.busy(False)

    @on(Button.Pressed, "#query-schema")
    def show_schema(self) -> None:
        self.app.push_screen(
            DeliveryContext(
                "messages schema",
                [Text(f"{name:<16} {kind}") for name, kind in SCHEMA],
            )
        )

    @on(Button.Pressed, "#query-layout")
    def edit_layout(self) -> None:
        previous = self.last_run
        if previous is None:
            return
        self.app.push_screen(
            QueryForm("layout", columns=self.columns, layout=previous.layout),
            lambda answer: (
                self.run(
                    previous.capture,
                    previous.sql,
                    answer,
                    previous.config,
                    freeze=False,
                    log=False,
                    scope=self.result_scope,
                    parameters=previous.parameters,
                    builder=previous.builder,
                )
                if isinstance(answer, ResultLayout) and self.last_run is previous
                else None
            ),
        )

    @on(DataTable.RowSelected, "#query-results")
    @work(exclusive=True, group="query-detail")
    async def row_selected(self, event: DataTable.RowSelected) -> None:
        if self.result is None or self.last_run is None:
            return
        result = self.result
        capture, config = self.last_run.capture, self.last_run.config
        row = dict(zip(result.columns, result.rows[event.cursor_row], strict=True))
        key = row.get("message_id")
        title = "Query row"
        message = None
        if type(key) is int:
            try:
                message, full_row = await asyncio.to_thread(self.detail, capture, key, config)
            except OSError, sqlite3.Error, LookupError:
                self.status("The captured message is no longer available.")
            else:
                if full_row is not None:
                    title, row = "Captured message", full_row

        if self.result is not result:
            return
        values: list[RenderableType] = [
            Text(f"{name}\n{terminal_text(str(value), multiline=True)}\n")
            for name, value in row.items()
        ]
        self.app.push_screen(DeliveryContext(title, values, message=message))

    @staticmethod
    def detail(
        capture: QueryInput, key: int, config: Settings
    ) -> tuple[QueryMessage | None, dict | None]:
        message = capture.message(key)
        if message is None:
            return None, None
        return message, project(
            message,
            config.mask_rules() if config.query_mask_on_screen else (),
            use_declarations=config.query_mask_on_screen and config.query_message_masks,
        )

    @property
    def saved_path(self) -> Path:
        return self.burrow.settings_path.with_suffix(".queries.json")

    def load_saved(self) -> tuple[SavedQuery, ...]:
        if not self.saved_path.exists():
            return ()
        data = json.loads(self.saved_path.read_text(encoding="utf-8"))["queries"]
        return tuple(
            SavedQuery(
                item["sql"],
                ResultLayout(
                    tuple(item["layout"]["columns"]),
                    item["layout"]["sort"],
                    item["layout"]["descending"],
                    item["layout"]["filter_column"],
                    item["layout"]["contains"],
                ),
                item["name"],
                load_builder(item.get("builder")),
            )
            for item in data
        )

    async def save_query(self, query: SavedQuery) -> bool:
        async with self.library_lock:
            return await asyncio.to_thread(self.update_library, query)

    def update_library(self, query: SavedQuery) -> bool:
        try:
            saved = self.load_saved()
            entries = [
                item
                for item in saved
                if (
                    item.name != query.name
                    if query.name
                    else item.name or (item.sql, item.builder) != (query.sql, query.builder)
                )
            ]
            entries.insert(0, query)
            history = [entry for entry in entries if not entry.name][:30]
            named = [entry for entry in entries if entry.name]
            write_private(
                self.saved_path,
                {"queries": [asdict(entry) for entry in named + history]},
            )
            return True
        except OSError, ValueError, KeyError, TypeError:
            self.app.call_from_thread(
                self.status, "Could not save query history. Check the query library file."
            )
            return False

    @on(Button.Pressed, "#query-saved-open")
    @work
    async def library(self) -> None:
        try:
            self.saved = await asyncio.to_thread(self.load_saved)
        except OSError, ValueError, KeyError, TypeError:
            self.status("Could not read the query library file.")
            return
        self.app.push_screen(QueryForm("saved", saved=self.saved), self.select_saved)

    @work
    async def select_saved(self, item: object) -> None:
        editor = self.query_one(SqlEditor)
        if isinstance(item, SavedQuery):
            await self.query_tabs.open_draft(
                QueryDraft(
                    item.name or "Recent query",
                    item.sql,
                    item.sql,
                    layout=item.layout,
                    layout_sql=item.sql.strip(),
                    builder=item.builder,
                )
            )
        elif isinstance(item, str):
            draft = self.editor_draft
            original = editor.text if draft.builder is None else draft.sql
            sql = original.strip()
            if sql:
                layout = self.result_layout if sql == self.layout_sql else ResultLayout()
                if await self.save_query(SavedQuery(sql, layout, item, draft.builder)):
                    draft.saved_sql = original
                    self.query_tabs.changed(draft)
            else:
                self.status("Enter SQL before saving a named query.")

    @on(Button.Pressed, "#query-export")
    def export_prompt(self) -> None:
        if self.result is not None and self.cancel is None:
            self.app.push_screen(
                QueryForm("export", directory=self.burrow.settings.output),
                self.export_chosen,
            )

    @work
    async def export_chosen(self, value: object) -> None:
        if value is None or self.result is None or self.last_run is None or self.cancel is not None:
            return
        path, all_rows = cast(tuple[Path, bool], value)
        previous = self.last_run
        shown_config = previous.config
        prefs = self.burrow.settings
        current = (
            self.result if shown_config.query_mask_on_screen and shown_config == prefs else None
        )
        self.busy(True)
        control = self.cancel
        self.status("Exporting query…")
        try:
            count, truncated = await asyncio.to_thread(
                self.write_export,
                path,
                all_rows,
                previous.capture,
                previous.sql,
                previous.layout,
                prefs,
                control,
                current,
                previous.parameters,
            )
            self.status(
                f"Exported {count:,} rows" + (" from the truncated result." if truncated else ".")
            )
        except (OSError, QueryError, sqlite3.Error) as exc:
            self.status(
                str(exc)
                if isinstance(exc, QueryError)
                else "Could not write query export. Check the path and choose a new file name."
            )
        finally:
            if control is not None:
                control.set()
            self.busy(False)

    @staticmethod
    def write_export(
        path: Path,
        all_rows: bool,
        capture: QueryInput,
        sql: str,
        layout: ResultLayout,
        config: Settings,
        control: threading.Event | None,
        current: QueryResult | None,
        parameters: tuple[str | int, ...] = (),
    ) -> tuple[int, bool]:
        rules = config.mask_rules()
        options: EngineOptions = {
            "parameters": parameters,
            "declarations": config.query_message_masks,
            "timeout": config.query_timeout,
            "memory_mb": config.query_memory,
            "cancelled": control,
        }
        if all_rows:
            with query_rows(capture.read(), sql, rules, layout=layout, **options) as (
                names,
                types,
                rows,
                check,
                _,
            ):
                count = export_result(
                    path,
                    names,
                    types,
                    rows,
                    check=check,
                    csv_safe=config.query_csv_safe,
                    memory_mb=config.query_memory,
                )
                return count, False
        result = current or run_query(
            capture.read(),
            sql,
            rules,
            layout=layout,
            max_rows=config.query_rows,
            **options,
        )

        def check_cancelled() -> None:
            if control is not None and control.is_set():
                raise QueryError("Export cancelled.")

        count = export_result(
            path,
            result.columns,
            result.types,
            result.rows,
            check=check_cancelled,
            csv_safe=config.query_csv_safe,
            memory_mb=config.query_memory,
        )
        return count, result.truncated
