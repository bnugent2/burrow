from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, cast

from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Label, Select, Switch

from burrow.core.exports import (
    QUEUE_WARNING,
    ExportControl,
    Plan,
    Result,
    Target,
    parse_file_size,
    run_exports,
)
from burrow.core.file_paths import PathRequest
from burrow.core.models import Source, terminal_text
from burrow.notifications import NotificationEvent
from burrow.publish.delivery_stream import topology_dataset
from burrow.ui.file_picker import FilePicker, PathField
from burrow.ui.widgets import ActivityLabel, Question

if TYPE_CHECKING:
    from burrow.app import BurrowApp


class ExportView(Vertical):
    BINDINGS = [
        ("space", "toggle_target", "Select target"),
        Binding("ctrl+a", "select_visible", "Select visible", show=False),
        Binding("ctrl+d", "clear_selection", "Clear selection", show=False),
        ("ctrl+s", "begin", "Export"),
        Binding("ctrl+x", "cancel_run", "Cancel export", show=False),
    ]

    def __init__(self) -> None:
        super().__init__(id="exports")
        self.sources: list[Source] = []
        self.selected: dict[int, Target] = {}
        self.options: dict[int, Target] = {}
        self.visible_indices: list[int] = []
        self.results: dict[tuple[str, str], Result] = {}
        self.control: ExportControl | None = None
        self.refresh_needed = False
        self.broker_loaded = None

    @property
    def burrow(self) -> BurrowApp:
        return cast("BurrowApp", self.app)

    def compose(self) -> ComposeResult:
        config = self.burrow.settings
        with Horizontal(classes="view-heading"):
            yield Label("Batch exports", classes="view-title")
            yield Label("QUEUE & STREAM", classes="badge")
        with Horizontal(classes="toolbar"):
            yield Input(placeholder="Filter export targets", id="export-filter")
            yield Button("Refresh", id="export-refresh")
            yield Button("Toggle", id="export-toggle")
            yield Button("All shown", id="export-all")
            yield Button("Clear", id="export-clear")
        with Horizontal(classes="split"):
            with Vertical(classes="pane"):
                yield Label("TARGETS", classes="section")
                yield DataTable(cursor_type="row", id="export-table")
            with Vertical(classes="pane"):
                yield Label("EXPORT OPTIONS", classes="section")
                with VerticalScroll(classes="form-scroll"):
                    yield Label("", id="export-detail", markup=False, classes="form-label")
                    with Horizontal(id="export-target-options"):
                        with Vertical():
                            yield Label("Limit")
                            yield Input("1000", type="integer", id="export-limit")
                        with Vertical():
                            yield Label("Idle (s)")
                            yield Input("5", type="number", id="export-idle")
                        with Vertical():
                            yield Label("Offset")
                            yield Input("first", id="export-offset")
                    yield Button("Set target options", id="export-options")
                    yield Label("Output directory", classes="form-label")
                    yield PathField(
                        PathRequest(
                            "Choose export folder", "folder", config.output, new_folder=True
                        ),
                        control_id="export-output",
                    )
                    yield Label("Workers / file format", classes="form-label")
                    with Horizontal(classes="toolbar"):
                        yield Input(str(config.workers), type="integer", id="export-workers")
                        yield Select(
                            [("JSON", "plain"), ("Gzip", "gzip"), ("ZIP", "zip")],
                            id="export-format",
                            value=config.compression,
                            allow_blank=False,
                        )
                    yield Label("Max uncompressed file size", classes="form-label")
                    yield Input(
                        placeholder="e.g. 64 MiB",
                        id="export-max-bytes",
                        tooltip="0 disables rotation",
                    )
                    with Horizontal(classes="switch-row"):
                        yield Label("Split by routing key")
                        yield Switch(config.split, id="export-split")
                    with Horizontal(classes="switch-row"):
                        yield Label("Require successful decoding")
                        yield Switch(config.strict_decoding, id="export-strict")
                    yield Button("Save export plan…", id="export-plan")
        with Horizontal(classes="toolbar"):
            yield Button("Start export", id="export-start", variant="primary")
            yield Button("Pause dispatch", id="export-pause", disabled=True)
            yield Button("Cancel", id="export-cancel", disabled=True)
        yield ActivityLabel(
            "Select targets to export.", id="export-summary", classes="summary", markup=False
        )

    @property
    def table(self) -> DataTable:
        return self.query_one("#export-table", DataTable)

    def on_mount(self) -> None:
        self.table.add_columns("Pick", "Name", "Kind", "Ready", "Saved", "Status")
        self.set_interval(0.2, self.report_progress)

    def summary(self, value: str, *, working: bool = False) -> None:
        label = self.query_one("#export-summary", ActivityLabel)
        if working:
            label.show_activity(value)
        else:
            label.update(value)

    def apply_defaults(self) -> None:
        config = self.burrow.settings
        self.query_one("#export-output", Input).value = config.output
        self.query_one("#export-workers", Input).value = str(config.workers)
        self.query_one("#export-format", Select).value = config.compression
        self.query_one("#export-split", Switch).value = config.split
        self.query_one("#export-strict", Switch).value = config.strict_decoding

    @on(Button.Pressed, "#export-refresh")
    @work(exclusive=True, group="export-targets")
    async def refresh_targets(self) -> None:
        if self.control is not None:
            return
        broker = self.burrow.broker
        self.table.loading = True
        self.summary("Checking target types and queue depths…", working=True)
        try:
            sources = [
                source
                for source in await broker.topology()
                if source.kind != "Exchange"
                and not (
                    source.kind == "Queue"
                    and (
                        broker.read_only
                        or (broker.delivery_stream and topology_dataset(source.name) is not None)
                    )
                )
            ]
            if broker is not self.burrow.broker:
                self.summary("Refresh targets for the current broker.")
                return
            same_broker = self.broker_loaded is broker
            previous = (
                {(target.kind, target.name): target for target in self.selected.values()}
                if same_broker
                else {}
            )
            prior_options = (
                {(target.kind, target.name): target for target in self.options.values()}
                if same_broker
                else {}
            )
            self.sources = sources
            self.selected = {
                index: previous[(source.kind, source.name)]
                for index, source in enumerate(sources)
                if (source.kind, source.name) in previous
            }
            self.options = {
                index: prior_options[(source.kind, source.name)]
                for index, source in enumerate(sources)
                if (source.kind, source.name) in prior_options
            }
            if not same_broker:
                self.results.clear()
            self.broker_loaded = broker
            self.render_rows()
            self.summary(f"{len(sources)} targets · {len(self.selected)} selected")
        except Exception as exc:
            self.summary(self.burrow.error_text(exc))
        finally:
            self.table.loading = False

    @on(Input.Changed, "#export-filter")
    def render_rows(self) -> None:
        row = self.table.cursor_row
        self.table.clear()
        query = self.query_one("#export-filter", Input).value.casefold()
        self.visible_indices = [
            i
            for i, source in enumerate(self.sources)
            if query in f"{source.name} {source.kind}".casefold()
        ]
        for index in self.visible_indices:
            source = self.sources[index]
            result = self.results.get((source.kind, source.name))
            self.table.add_row(
                "✓" if index in self.selected else "·",
                terminal_text(source.name),
                source.kind,
                str(source.ready) if source.ready is not None else "—",
                str(result.count) if result else "—",
                result.state if result else "",
                key=str(index),
            )
        if self.visible_indices:
            self.table.move_cursor(row=min(row, len(self.visible_indices) - 1), animate=False)

    def active_index(self) -> int | None:
        return self.visible_indices[self.table.cursor_row] if self.visible_indices else None

    def target(self, index: int) -> Target:
        source = self.sources[index]
        return self.options.get(index, Target(source.name, source.kind))

    @on(DataTable.RowHighlighted, "#export-table")
    def highlight(self) -> None:
        index = self.active_index()
        if index is not None:
            target = self.target(index)
            self.show_target_status(index)
            self.query_one("#export-limit", Input).value = str(target.limit)
            self.query_one("#export-idle", Input).value = str(target.idle)
            self.query_one("#export-offset", Input).value = target.offset
            self.query_one("#export-offset", Input).disabled = target.kind != "Stream"

    def show_target_status(self, index: int) -> None:
        source = self.sources[index]
        result = self.results.get((source.kind, source.name))
        message = terminal_text(source.name)
        if result and result.reason:
            message += f" · {result.reason}"
        elif source.consumers is not None:
            message += f" · {source.consumers} consumers"
        self.query_one("#export-detail", Label).update(message)

    @on(Button.Pressed, "#export-options")
    def edit_target(self) -> None:
        index = self.active_index()
        if index is None or self.control is not None:
            return
        try:
            target = replace(
                self.target(index),
                limit=int(self.query_one("#export-limit", Input).value),
                idle=float(self.query_one("#export-idle", Input).value),
                offset=self.query_one("#export-offset", Input).value,
            )
            target.source()
            self.options[index] = target
            if index in self.selected:
                self.selected[index] = target
            self.summary(f"Updated target · {terminal_text(target.name)}")
        except ValueError as exc:
            self.summary(str(exc))

    @on(DataTable.RowSelected, "#export-table")
    @on(Button.Pressed, "#export-toggle")
    def action_toggle_target(self) -> None:
        index = self.active_index()
        if index is not None and self.control is None:
            if index in self.selected:
                self.selected.pop(index)
            else:
                self.selected[index] = self.target(index)
            self.render_rows()
            self.summary(f"{len(self.selected)} selected")

    @on(Button.Pressed, "#export-all")
    def action_select_visible(self) -> None:
        if self.control is None and not isinstance(self.app.focused, Input):
            self.selected.update({index: self.target(index) for index in self.visible_indices})
            self.render_rows()
            self.summary(f"{len(self.selected)} selected")

    @on(Button.Pressed, "#export-clear")
    def action_clear_selection(self) -> None:
        if self.control is None:
            self.selected.clear()
            self.render_rows()
            self.summary("Selection cleared.")

    def plan(self) -> Plan:
        plan = Plan(
            tuple(self.selected.values()),
            self.query_one("#export-output", Input).value,
            int(self.query_one("#export-workers", Input).value),
            str(self.query_one("#export-format", Select).value),
            self.query_one("#export-split", Switch).value,
            self.query_one("#export-strict", Switch).value,
            parse_file_size(self.query_one("#export-max-bytes", Input).value),
        )
        plan.validate()
        return plan

    @on(Button.Pressed, "#export-plan")
    @work
    async def write_plan(self) -> None:
        try:
            plan = self.plan()
            path = await self.app.push_screen_wait(
                FilePicker(
                    PathRequest(
                        "Save export plan",
                        "save",
                        Path(plan.output) / "export-plan.json",
                        new_folder=True,
                    )
                )
            )
            if path is None:
                return
            await asyncio.to_thread(plan.save, path, exclusive=True)
            self.summary(f"Saved credential-free plan · {terminal_text(str(path))}")
        except (OSError, ValueError) as exc:
            self.summary(
                str(exc) if isinstance(exc, ValueError) else "Could not write the export plan."
            )

    @on(Button.Pressed, "#export-start")
    def action_begin(self) -> None:
        if self.control is not None or self.burrow.settings_view.busy:
            self.summary("Finish the current connection or export first.")
            return
        try:
            if self.broker_loaded is not self.burrow.broker:
                raise ValueError("Refresh targets for the current broker first.")
            plan = self.plan()
        except ValueError as exc:
            self.summary(str(exc))
            return
        warning = (
            QUEUE_WARNING
            if any(target.kind == "Queue" for target in plan.targets)
            else (
                "Stream reads start at the configured offset and stop at the message limit or idle timeout."
            )
        )
        self.app.push_screen(
            Question(
                "Read production queues for export?"
                if self.burrow.broker.production_risk
                and any(target.kind == "Queue" for target in plan.targets)
                else "Start batch export?",
                warning,
                "Export",
            ),
            lambda confirmed: self.execute(plan) if confirmed else None,
        )

    @work
    async def execute(self, plan: Plan) -> None:
        if self.control is not None or self.burrow.settings_view.busy:
            return
        self.control = ExportControl.create()
        self.results.clear()
        self.query_one("#export-start", Button).disabled = True
        self.query_one("#export-pause", Button).disabled = False
        self.query_one("#export-cancel", Button).disabled = False
        self.summary("Export running…", working=True)
        started = monotonic()

        def report(result: Result) -> None:
            self.results[(result.target.kind, result.target.name)] = result
            self.refresh_needed = True

        try:
            directory, results = await run_exports(self.burrow.broker, plan, self.control, report)
            errors = [result for result in results if result.state != "Complete"]
            details = f" · {errors[0].reason}" if errors else ""
            oversized = sum(result.oversized_parts for result in results)
            if oversized:
                details += f" · {oversized:,} oversized parts"
            self.summary(
                f"{sum(result.count for result in results):,} saved{details} · {terminal_text(str(directory))}"
            )
            if errors:
                event = (
                    NotificationEvent.INFO
                    if all(
                        result.state in {"Complete", "Cancelled", "Skipped"} for result in results
                    )
                    and self.control.cancel.is_set()
                    else NotificationEvent.FAILED
                )
                self.burrow.notify(
                    f"{len(errors)} targets did not complete. {errors[0].reason}",
                    title="Batch export",
                    event=event,
                    markup=False,
                )
            else:
                self.burrow.notify(
                    f"Exports saved to {terminal_text(str(directory))}",
                    title="Batch export",
                    event=NotificationEvent.DONE,
                    duration=monotonic() - started,
                    markup=False,
                )
        except Exception as exc:
            message = str(exc) if isinstance(exc, ValueError) else self.burrow.error_text(exc)
            self.summary(message)
            self.burrow.notify(message, title="Batch export", severity="error", markup=False)
        finally:
            self.control = None
            self.query_one("#export-start", Button).disabled = False
            pause = self.query_one("#export-pause", Button)
            pause.disabled = True
            pause.label = "Pause dispatch"
            self.query_one("#export-cancel", Button).disabled = True
            self.report_progress()

    def report_progress(self) -> None:
        if self.refresh_needed:
            self.refresh_needed = False
            for key in self.visible_indices:
                source = self.sources[key]
                result = self.results.get((source.kind, source.name))
                if result:
                    columns = list(self.table.columns)
                    self.table.update_cell(str(key), columns[4], str(result.count))
                    self.table.update_cell(str(key), columns[5], result.state, update_width=True)
            index = self.active_index()
            if index is not None:
                self.show_target_status(index)
            if (
                self.control is not None
                and self.control.resume.is_set()
                and not self.control.cancel.is_set()
            ):
                saved = sum(result.count for result in self.results.values())
                finished = sum(result.state != "Reading" for result in self.results.values())
                self.summary(
                    f"{saved:,} saved · {finished}/{len(self.selected)} targets finished",
                    working=True,
                )

    @on(Button.Pressed, "#export-pause")
    def pause(self) -> None:
        if self.control is None:
            return
        button = self.query_one("#export-pause", Button)
        if self.control.resume.is_set():
            self.control.resume.clear()
            button.label = "Resume dispatch"
            self.summary("Dispatch paused. Active targets continue.")
        else:
            self.control.resume.set()
            button.label = "Pause dispatch"
            self.summary("Dispatch resumed.", working=True)

    @on(Button.Pressed, "#export-cancel")
    def action_cancel_run(self) -> None:
        if self.control is not None:
            self.control.stop()
            self.summary("Cancelling and finalizing partial output…", working=True)
