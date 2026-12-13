from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import asdict, dataclass
from typing import cast

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, Label
from textual.worker import Worker

from burrow.core.config import write_private
from burrow.core.history import WINDOW
from burrow.core.models import Delivery, Source, source_scope, terminal_text
from burrow.core.payloads import match_payload, payload_filter
from burrow.publish.delivery_stream import match_fields, parse_filter, topology_dataset
from burrow.routing.filter import RoutingFilter, load_filters
from burrow.routing.filter_view import RoutingFilterScreen
from burrow.ui.widgets import ActivityLabel, Inspector


@dataclass(frozen=True)
class Entry:
    key: str
    delivery: Delivery
    origin: str


class StreamView(Vertical):
    def __init__(self) -> None:
        super().__init__(id="stream")
        self.entries: deque[Entry] = deque(maxlen=WINDOW)
        self.frozen: list[Entry] | None = None
        self.capture_worker: Worker | None = None
        self.session_id: int | None = None
        self.state = "Idle"
        self.follow = True
        self.received = 0
        self.pending = 0
        self.dirty = True
        self.phase = ""
        self.initialized = False
        self.generation = 0
        self.source: Source | None = None
        self.source_scope = ""
        self.routing_filter = RoutingFilter()
        self.routing_filters: dict[str, RoutingFilter] = {}
        self.filter_load: Worker | None = None
        self.filter_writes = asyncio.Lock()
        self.observed_keys: dict[str, None] = {}
        self.discarded = 0

    def compose(self) -> ComposeResult:
        with Horizontal(classes="view-heading"):
            yield Label("Live stream", classes="view-title")
            yield Label("IDLE", id="stream-state", classes="badge")
            yield Button("Watch rules", id="stream-watch-rules", disabled=True)
        yield Label("Open a source in Topology to begin.", id="stream-source", markup=False)
        with Horizontal(classes="toolbar"):
            yield Input(placeholder="Filter text or dataset=…", id="stream-search")
            yield Button("Routing keys", id="stream-routing-keys", disabled=True)
            yield Button("Pause", id="pause", disabled=True)
            yield Button("Follow: on", id="follow")
            yield Button("Stop", id="stop", disabled=True)
        yield Inspector(id="live-inspector")
        yield ActivityLabel("", id="stream-summary", classes="summary", markup=False)

    def on_mount(self) -> None:
        self.set_interval(0.2, self.refresh_stream)

    @work
    async def load_routing_filters(self) -> None:
        from burrow.app import BurrowApp

        app = cast(BurrowApp, self.app)
        self.routing_filters = await asyncio.to_thread(
            load_filters, app.settings_path.with_suffix(".routing-filters.json")
        )
        if app.settings.remember_routing_filters:
            self.routing_filter = self.routing_filters.get(self.source_scope, RoutingFilter())
            self.dirty = True

    def set_filter_source(self, source: Source | None) -> None:
        from burrow.app import BurrowApp

        app = cast(BurrowApp, self.app)
        self.source = source
        self.source_scope = source_scope(app.broker.identity, source) if source is not None else ""
        self.routing_filter = (
            self.routing_filters.get(self.source_scope, RoutingFilter())
            if app.settings.remember_routing_filters
            else RoutingFilter()
        )
        if (
            source is not None
            and app.settings.remember_routing_filters
            and self.filter_load is None
        ):
            self.filter_load = self.load_routing_filters()
        self.observed_keys.clear()
        self.discarded = 0

    @on(Button.Pressed, "#stream-watch-rules")
    def edit_watch_rules(self) -> None:
        from burrow.app import BurrowApp

        if self.source is not None:
            app = cast(BurrowApp, self.app)
            app.edit_watch_rules(app.broker, self.source)

    @on(Button.Pressed, "#stream-routing-keys")
    @work(exclusive=True, group="stream-routing-keys")
    async def configure_routing(self) -> None:
        from burrow.app import BurrowApp

        app = cast(BurrowApp, self.app)
        if self.filter_load is not None:
            await self.filter_load.wait()
        if self.source is None:
            return
        scope = self.source_scope
        observed = tuple(
            dict.fromkeys(
                (*self.observed_keys, *(entry.delivery.routing_key for entry in self.entries))
            )
        )

        def apply(selection: RoutingFilter | None) -> None:
            if selection is None or scope != self.source_scope:
                return
            self.routing_filter = selection
            self.dirty = True
            self.refresh_stream()
            if app.settings.remember_routing_filters:
                self.routing_filters.pop(scope, None)
                if selection.active:
                    self.routing_filters[scope] = selection
                while len(self.routing_filters) > 128:
                    self.routing_filters.pop(next(iter(self.routing_filters)))
                self.persist_routing_filters()

        self.app.push_screen(
            RoutingFilterScreen(app.broker, self.source, self.routing_filter, observed[:128]), apply
        )

    @work
    async def persist_routing_filters(self) -> None:
        from burrow.app import BurrowApp

        app = cast(BurrowApp, self.app)
        async with self.filter_writes:
            values = {key: asdict(value) for key, value in self.routing_filters.items()}
            try:
                await asyncio.to_thread(
                    write_private, app.settings_path.with_suffix(".routing-filters.json"), values
                )
            except OSError:
                self.app.notify("Routing filter could not be saved.", severity="warning")

    def reset(self) -> None:
        self.set_filter_source(None)
        self.entries.clear()
        self.frozen = None
        self.received = 0
        self.pending = 0
        self.state = "Idle"
        self.phase = ""
        self.initialized = False
        self.dirty = True
        self.query_one("#stream-source", Label).update("Open a source in Topology to begin.")
        self.refresh_stream()

    def show_snapshot(self, source: Source, deliveries: list[Delivery]) -> None:
        from burrow.app import BurrowApp

        self.reset()
        self.set_filter_source(source)
        self.generation += 1
        self.initialized = True
        self.state = "Snapshot"
        self.received = len(deliveries)
        self.phase = f"{len(deliveries):,} deliveries sampled and released"
        self.entries.extend(
            Entry(f"{self.generation}-snapshot-{index}", delivery, "Queue snapshot")
            for index, delivery in enumerate(deliveries)
        )
        self.query_one("#stream-source", Label).update(terminal_text(source.label))
        self.dirty = True
        cast(BurrowApp, self.app).switch_view("stream")
        self.refresh_stream()

    def open_source(self, source: Source | None, *, preview: bool = False) -> None:
        from burrow.app import BurrowApp

        app = cast(BurrowApp, self.app)
        if app.sessions.deleting_all:
            if not preview:
                self.app.notify("Wait for session deletion to finish.", severity="warning")
            return
        if not preview and source is not None and source.kind != "Stream" and app.broker.read_only:
            self.app.notify("This connection profile is read-only.", severity="warning")
            return
        if not preview and app.settings_view.busy:
            self.app.notify("Wait for the connection attempt to finish.", severity="warning")
            return
        if (
            not preview
            and app.broker.delivery_stream
            and source is not None
            and source.kind == "Queue"
            and topology_dataset(source.name)
        ):
            self.app.notify("Use an exchange tap or native stream for this ingestion queue.")
            return
        if self.capture_worker is not None and not self.capture_worker.is_finished:
            self.app.notify(
                "Stop the current stream before opening another source.", severity="warning"
            )
            return
        self.initialized = True
        self.generation += 1
        self.set_filter_source(source)
        self.entries.clear()
        self.frozen = None
        self.received = 0
        self.pending = 0
        self.follow = True
        self.state = "Loading history" if preview else "Connecting"
        self.phase = ""
        self.dirty = True
        self.query_one(Input).value = ""
        label = (
            terminal_text(source.label)
            if source
            else "Choose a source in Topology to start consuming."
        )
        self.query_one("#stream-source", Label).update(label)
        if not preview:
            app.switch_view("stream")
        self.refresh_stream()
        self.capture_worker = self.capture(source, preview)

    @work(exit_on_error=False)
    async def capture(self, source: Source | None, preview: bool) -> None:
        from burrow.app import BurrowApp

        app = cast(BurrowApp, self.app)

        async def receive(delivery: Delivery) -> None:
            self.received += 1
            self.observed_keys[delivery.routing_key] = None
            if len(self.observed_keys) > 128:
                self.observed_keys.pop(next(iter(self.observed_keys)))
            if self.frozen is not None:
                self.pending += 1
            self.dirty = True
            if source is not None:
                await app.watch_delivery(app.broker, source, delivery)
            if self.routing_filter.capture_only and not self.routing_filter.matches(
                delivery.routing_key
            ):
                self.discarded += 1
                return
            if history is not None and self.session_id is not None:
                save = asyncio.create_task(
                    asyncio.to_thread(history.append, self.session_id, delivery)
                )
                try:
                    await asyncio.shield(save)
                except asyncio.CancelledError:
                    await save
                    raise
            self.entries.append(
                Entry(f"{self.generation}-live-{self.received}", delivery, "Live capture")
            )
            self.dirty = True

        try:
            if self.filter_load is not None:
                await self.filter_load.wait()
            history = await app.history()
            if source and history is not None:
                previous = await asyncio.to_thread(history.previous, app.broker.identity, source)
                self.entries.extend(
                    Entry(f"{self.generation}-prior-{index}", delivery, "Previous session")
                    for index, delivery in enumerate(previous)
                )
                self.dirty = True
            if preview or source is None:
                self.state = "History" if self.entries else "Idle"
                return
            async with app.broker.stream(source) as consume:
                if history is not None:
                    self.session_id = await asyncio.to_thread(
                        history.start, app.broker.identity, source
                    )
                self.state = "Live"
                self.dirty = True
                await consume(receive)
                self.state = "Ended"
                self.phase = "Open the source again to resume capture."
        except asyncio.CancelledError:
            self.state = "Stopped"
            raise
        except Exception as exc:
            self.state = "Error"
            self.phase = app.error_text(exc)
            self.app.notify(self.phase, title="Stream", severity="error")
        finally:
            self.session_id = None
            self.dirty = True

    def refresh_stream(self) -> None:
        if not self.dirty:
            return
        self.dirty = False
        from burrow.app import BurrowApp

        app = cast(BurrowApp, self.app)
        app.sessions.update_bulk_delete()
        status = self.query_one("#stream-state", Label)
        state = "Paused" if self.frozen is not None and self.state == "Live" else self.state
        status.update(state.upper())
        status.set_class(state == "Live", "good")
        status.set_class(state in {"Connecting", "Paused", "Stopping"}, "warning")
        status.set_class(state == "Error", "error")
        self.query_one("#pause", Button).disabled = self.frozen is None and self.state != "Live"
        self.query_one("#pause", Button).label = "Resume" if self.frozen is not None else "Pause"
        self.query_one("#follow", Button).label = "Follow: on" if self.follow else "Follow: off"
        self.query_one("#stop", Button).disabled = self.state not in {"Connecting", "Live"}
        routing = self.query_one("#stream-routing-keys", Button)
        routing.disabled = self.source is None
        routing.label = "Routing keys ✓" if self.routing_filter.active else "Routing keys"
        watches = self.query_one("#stream-watch-rules", Button)
        watches.disabled = self.source is None
        count = len(app.settings.watch_rules.get(self.source_scope, ()))
        watches.label = f"Watch rules ({count})" if count else "Watch rules"
        query, fields = parse_filter(self.query_one(Input).value)
        query, payload_fields = payload_filter(query)
        query = query.casefold()
        entries = self.frozen if self.frozen is not None else list(self.entries)
        routed = [
            entry for entry in entries if self.routing_filter.matches(entry.delivery.routing_key)
        ]
        visible = [
            entry
            for entry in routed
            if match_fields(entry.delivery, fields)
            and match_payload(entry.delivery, payload_fields)
            and (
                not query
                or any(
                    query in field.casefold()
                    for field in (
                        entry.delivery.routing_key,
                        entry.delivery.exchange,
                        entry.delivery.content,
                    )
                )
            )
        ]
        self.query_one(Inspector).set_messages(
            [(entry.key, entry.delivery) for entry in visible],
            follow=self.follow and self.frozen is None,
            origins={entry.key: entry.origin for entry in visible},
        )
        if self.phase:
            summary = self.phase
        elif self.frozen is not None:
            summary = f"{len(visible):,} shown  ·  {self.pending:,} received while paused"
        else:
            summary = f"{len(visible):,} shown  ·  {self.received:,} received  ·  latest {WINDOW} retained in view"
        if self.routing_filter.active:
            summary = f"{len(routed):,}/{len(entries):,} routing matches · {summary}"
        if self.discarded:
            summary = f"{summary} · {self.discarded:,} skipped from capture"
        label = self.query_one("#stream-summary", ActivityLabel)
        if state in {"Connecting", "Loading history"}:
            label.show_activity(f"{state}…")
        else:
            label.update(summary)

    @on(Input.Changed)
    def filter_stream(self) -> None:
        self.dirty = True

    @on(Button.Pressed, "#pause")
    def toggle_pause(self) -> None:
        if self.frozen is not None:
            self.frozen = None
            self.pending = 0
        elif self.state == "Live":
            self.frozen = list(self.entries)
        self.dirty = True
        self.refresh_stream()

    @on(Button.Pressed, "#follow")
    def toggle_follow(self) -> None:
        self.follow = not self.follow
        if self.follow and self.frozen is None:
            table = self.query_one(Inspector).table
            if table.row_count:
                table.move_cursor(row=table.row_count - 1, animate=False)
        self.dirty = True
        self.refresh_stream()

    @on(Button.Pressed, "#stop")
    def stop_capture(self) -> None:
        if self.capture_worker is not None and not self.capture_worker.is_finished:
            self.state = "Stopping"
            self.capture_worker.cancel()
            self.dirty = True
            self.refresh_stream()
