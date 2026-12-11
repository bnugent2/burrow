from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from typing import cast

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, Label
from textual.worker import Worker

from .delivery_stream import match_fields, parse_filter, topology_dataset
from .history import WINDOW
from .models import Delivery, Source, terminal_text
from .payloads import match_payload, payload_filter
from .widgets import ActivityLabel, Inspector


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

    def compose(self) -> ComposeResult:
        with Horizontal(classes="view-heading"):
            yield Label("Live stream", classes="view-title")
            yield Label("IDLE", id="stream-state", classes="badge")
        yield Label("Open a source in Topology to begin.", id="stream-source", markup=False)
        with Horizontal(classes="toolbar"):
            yield Input(placeholder="Filter text or dataset=…", id="stream-search")
            yield Button("Pause", id="pause", disabled=True)
            yield Button("Follow: on", id="follow")
            yield Button("Stop", id="stop", disabled=True)
        yield Inspector(id="live-inspector")
        yield ActivityLabel("", id="stream-summary", classes="summary", markup=False)

    def on_mount(self) -> None:
        self.set_interval(0.2, self.refresh_stream)

    def reset(self) -> None:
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
        from .app import BurrowApp

        self.reset()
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
        from .app import BurrowApp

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
        from .app import BurrowApp

        app = cast(BurrowApp, self.app)

        async def receive(delivery: Delivery) -> None:
            if history is not None and self.session_id is not None:
                save = asyncio.create_task(
                    asyncio.to_thread(history.append, self.session_id, delivery)
                )
                try:
                    await asyncio.shield(save)
                except asyncio.CancelledError:
                    await save
                    raise
            self.received += 1
            self.entries.append(
                Entry(f"{self.generation}-live-{self.received}", delivery, "Live capture")
            )
            if self.frozen is not None:
                self.pending += 1
            self.dirty = True

        try:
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
        from .app import BurrowApp

        cast(BurrowApp, self.app).sessions.update_bulk_delete()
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
        query, fields = parse_filter(self.query_one(Input).value)
        query, payload_fields = payload_filter(query)
        query = query.casefold()
        entries = self.frozen if self.frozen is not None else list(self.entries)
        visible = [
            entry
            for entry in entries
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
