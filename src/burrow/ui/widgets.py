from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from random import randrange
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from rich.console import Group, RenderableType
from rich.syntax import Syntax
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.visual import VisualType
from textual.widgets import Button, DataTable, Input, Label, Static, Switch

from burrow.core.models import Delivery, Source, terminal_text
from burrow.core.payloads import bookmark_id, decode_proto
from burrow.notifications import NotificationEvent
from burrow.publish.delivery_stream import (
    SCHEMA_TYPES,
    Envelope,
    export_records,
    related_delivery,
    template_diff,
)
from burrow.query.engine import QueryMessage, saved_message
from burrow.ui.message_tools import MessageTools

if TYPE_CHECKING:
    from burrow.app import BurrowApp


class ActivityLabel(Label):
    """Keep the real status visible while a slower operation is in flight."""

    NOTES = (
        "Twitching ears",
        "Lighting the burrow",
        "Taking a coffee sip",
        "Counting carrots",
        "Straightening the scarf",
        "Dusting the desk",
    )
    activity_timer: Timer | None = None
    activity_message = ""
    note_index: int | None = None

    def show_activity(self, message: str) -> None:
        self.activity_message = message
        if self.activity_timer is None:
            self.activity_timer = self.set_interval(2.5, self.rotate_note)
        self.render_activity()

    def rotate_note(self) -> None:
        if self.activity_timer is None:
            return
        if self.note_index is None:
            self.note_index = randrange(len(self.NOTES))  # noqa: S311 - visual animation only
        else:
            self.note_index = (self.note_index + 1) % len(self.NOTES)
        self.render_activity()

    def render_activity(self) -> None:
        message = Text(self.activity_message)
        if self.note_index is not None:
            message.append(f"  ·  {self.NOTES[self.note_index]}", style="dim")
        super().update(message)

    def update(self, content: VisualType = "", *, layout: bool = True) -> None:
        if self.activity_timer is not None:
            self.activity_timer.stop()
            self.activity_timer = None
        self.note_index = None
        super().update(content, layout=layout)


class Question(ModalScreen[bool]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, title: str, description: str, confirm: str) -> None:
        super().__init__()
        self.heading = title
        self.description = description
        self.confirm = confirm

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self.heading, classes="dialog-title", markup=False)
            yield Label(self.description, markup=False)
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="cancel")
                yield Button(self.confirm, variant="warning", id="confirm")

    def on_mount(self) -> None:
        self.query_one("#cancel").focus()
        app = cast("BurrowApp", self.app)
        app.notify(
            self.heading,
            title="Confirmation",
            event=NotificationEvent.ATTENTION,
            prompt_visible=True,
            markup=False,
        )

    @on(Button.Pressed)
    def answer(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")

    def action_cancel(self) -> None:
        self.dismiss(False)


class QueueForm(ModalScreen[tuple[str, bool]]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Create queue", classes="dialog-title")
            yield Label("Name")
            yield Input(placeholder="e.g. fulfilment.orders", id="queue-name")
            with Horizontal(classes="switch-row"):
                yield Label("Durable")
                yield Switch(value=True, id="durable")
            yield Label("", id="form-error", markup=False)
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="cancel")
                yield Button("Create queue", id="confirm", variant="primary")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    @on(Input.Submitted)
    @on(Button.Pressed, "#confirm")
    def submit(self) -> None:
        name = self.query_one(Input).value
        if not name.strip() or len(name.encode()) > 255 or name.startswith("amq."):
            self.query_one("#form-error", Label).update(
                "Use 1–255 bytes and avoid the reserved amq. prefix."
            )
            return
        self.dismiss((name, self.query_one(Switch).value))

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss()


class TapForm(ModalScreen[Source]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, source: Source) -> None:
        super().__init__()
        self.source = source

    def compose(self) -> ComposeResult:
        topic = self.source.exchange_type == "topic"
        with Vertical(classes="dialog"):
            yield Label("Tap exchange", classes="dialog-title")
            yield Label(self.source.name, markup=False)
            yield Label("Topic pattern (# matches every key)" if topic else "Routing key")
            yield Input(value=self.source.routing_key or ("#" if topic else ""), id="routing-key")
            yield Label("", id="form-error", markup=False)
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="cancel")
                yield Button("Start tap", id="confirm", variant="primary")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    @on(Input.Submitted)
    @on(Button.Pressed, "#confirm")
    def submit(self) -> None:
        key = self.query_one(Input).value
        if len(key.encode()) > 255:
            self.query_one("#form-error", Label).update("Use a routing key of at most 255 bytes.")
            return
        self.dismiss(replace(self.source, routing_key=key))

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss()


class DeliveryContext(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(
        self, title: str, *columns: list[RenderableType], message: QueryMessage | None = None
    ) -> None:
        super().__init__()
        self.heading = title
        self.columns = columns
        self.message = message

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog", id="delivery-context"):
            yield Label(self.heading, classes="dialog-title")
            with Horizontal():
                for column in self.columns:
                    with VerticalScroll():
                        yield Static(Group(*column), markup=False)
            with Horizontal(classes="tool-actions"):
                if self.message is not None:
                    from burrow.app import BurrowApp

                    yield Button("Pin baseline", id="pin-query-baseline")
                    yield Button(
                        "Compare",
                        id="compare-query-message",
                        disabled=cast(BurrowApp, self.app).diff_baseline is None,
                    )
                yield Button("Close", id="close-delivery-context")

    @on(Button.Pressed, "#pin-query-baseline, #compare-query-message")
    def compare(self, event: Button.Pressed) -> None:
        from burrow.app import BurrowApp

        app = cast(BurrowApp, self.app)
        if self.message is not None:
            self.dismiss()
            app.call_after_refresh(
                app.compare_message, self.message, pin=event.button.id == "pin-query-baseline"
            )

    @on(Button.Pressed, "#close-delivery-context")
    def action_close(self) -> None:
        self.dismiss()


class DeliveryExport(ModalScreen[str]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Export delivery records", classes="dialog-title")
            yield Label(
                "Write decoded records and RabbitMQ properties to the configured export directory."
            )
            yield Button("Selected record", id="record", variant="primary")
            yield Button("Selected batch", id="batch")
            yield Button("Visible batches", id="visible")
            yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss()
        elif event.button.id is not None:
            self.dismiss(event.button.id)

    def action_cancel(self) -> None:
        self.dismiss()


class Inspector(Horizontal):
    def __init__(self, *, id: str) -> None:
        super().__init__(id=id, classes="split")
        self.entries: dict[str, Delivery] = {}
        self.origin: dict[str, str] = {}
        self.selected: str | None = None
        self.record_index = 0
        self.session_key: int | None = None
        self.payload_mode = "decoded"
        self.bookmarks: dict[bytes, None] = {}

    def compose(self) -> ComposeResult:
        with Vertical(classes="pane"):
            yield Label("MESSAGES", classes="section")
            yield DataTable(cursor_type="row", id=f"{self.id}-table", classes="message-table")
            yield Static("○  No messages to display", classes="empty", markup=False)
        with Vertical(classes="pane"):
            yield Label("MESSAGE DETAILS", classes="section")
            with Horizontal(classes="pane-actions", id=f"{self.id}-delivery-actions"):
                yield Button("‹", classes="delivery-prev", tooltip="Previous record")
                yield Button("›", classes="delivery-next", tooltip="Next record")
                yield Button("Related", classes="delivery-related")
                yield Button("NDJSON", classes="delivery-export")
                yield Button("Tools", classes="message-tools")
            with VerticalScroll(classes="detail-scroll"):
                yield Static(
                    "Select a message to inspect its payload.", classes="detail", markup=False
                )

    def on_mount(self) -> None:
        self.table.add_column("UTC", width=8)
        self.table.add_column("Routing key", width=16)
        self.table.add_column("Payload preview", width=40)
        self.table.display = False
        self.query_one(f"#{self.id}-delivery-actions").display = False
        self.app.theme_changed_signal.subscribe(self, self.redraw_details)

    @property
    def table(self) -> DataTable:
        return self.query_one(DataTable)

    def set_messages(
        self,
        rows: list[tuple[str, Delivery]],
        *,
        follow: bool = False,
        origins: dict[str, str] | None = None,
    ) -> None:
        table = self.table
        current = self.selected
        keys = list(self.entries)
        new_keys = [key for key, _ in rows]
        if keys == new_keys:
            return
        self.entries = dict(rows)
        self.origin = origins or {}
        if new_keys[: len(keys)] == keys:
            added = rows[len(keys) :]
        else:
            table.clear()
            added = rows
        for key, delivery in added:
            preview = terminal_text(delivery.content[:180]).strip()
            table.add_row(
                delivery.received[11:19],
                terminal_text(delivery.routing_key) or "〈empty〉",
                preview,
                key=key,
            )
        self.query_one(".empty").display = not rows
        table.display = bool(rows)
        if not rows:
            self.inspect(None)
            return
        index = (
            len(rows) - 1 if follow else new_keys.index(current) if current in self.entries else 0
        )
        table.move_cursor(row=index, animate=False)
        self.inspect(new_keys[index])

    @on(DataTable.RowHighlighted)
    def highlight(self, event: DataTable.RowHighlighted) -> None:
        table = self.table
        if (
            table.row_count
            and event.cursor_row == table.cursor_row
            and event.row_key == table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        ):
            self.inspect(event.row_key.value)

    def redraw_details(self, _theme: object) -> None:
        self.inspect(self.selected, redraw=True)

    def inspect(self, key: str | None, *, redraw: bool = False) -> None:
        if key == self.selected and not redraw:
            return
        if key != self.selected:
            self.record_index = 0
        self.selected = key
        delivery = self.entries.get(key) if key is not None else None
        detail = self.query_one(".detail", Static)
        envelope = delivery.envelope if delivery is not None else None
        self.query_one(f"#{self.id}-delivery-actions").display = delivery is not None
        for button in self.query(
            ".delivery-prev, .delivery-next, .delivery-related, .delivery-export"
        ):
            button.display = envelope is not None and self.payload_mode == "decoded"
        if delivery is None:
            detail.update("Select a message to inspect its payload.")
            return
        # Keep the inspector responsive even when the original payload is large.
        decoded = delivery.decoded
        raw = delivery.body if self.payload_mode == "hex" else decoded.data
        truncated = len(raw) > 32_768
        body = self.payload_view(delivery)
        marked = bool(self.bookmarks) and bookmark_id(delivery) in self.bookmarks
        properties = json.dumps(json.loads(delivery.properties), indent=2, ensure_ascii=True)
        theme = self.app.current_theme
        palette = "ansi_dark" if theme.dark else "ansi_light"
        surface = theme.surface or "default"
        try:
            json.loads(body)
            payload = Syntax(body, "json", theme=palette, background_color=surface, word_wrap=True)
        except ValueError, RecursionError:
            payload = Text(body)
        detail.update(
            Group(
                *(
                    self.delivery_details(delivery, envelope, palette, surface)
                    if self.payload_mode == "decoded"
                    else []
                ),
                Text("Bookmarked", style="bold") if marked else Text(""),
                Text(
                    f"{delivery.received[:10]}  {delivery.received[11:23]} UTC  ·  "
                    f"{len(delivery.body):,} bytes",
                    style="dim",
                ),
                Text(
                    f"Exchange  {terminal_text(delivery.exchange) or '(default)'}\n"
                    f"Routing   {terminal_text(delivery.routing_key) or '〈empty〉'}\n"
                    f"Source    {self.origin.get(key, 'Saved session')}"
                ),
                Text(
                    f"\nPAYLOAD · {self.payload_mode}" + (" · first 32 KiB" if truncated else ""),
                    style="bold",
                ),
                Text(
                    decoded.error
                    or (
                        "Decoded: " + terminal_text(", ".join(decoded.encodings))
                        if decoded.encodings
                        else ""
                    ),
                    style="dim",
                ),
                payload,
                Text("\nPROPERTIES", style="bold"),
                Syntax(properties, "json", theme=palette, background_color=surface, word_wrap=True),
            )
        )
        self.query_one(".detail-scroll").scroll_home(animate=False)

    def payload_view(self, delivery: Delivery) -> str:
        if self.payload_mode == "hex":
            data = delivery.body[:32_768]
            return "\n".join(
                f"{offset:08x}  {data[offset : offset + 16].hex(' ')}"
                for offset in range(0, len(data), 16)
            )
        if self.payload_mode == "protobuf":
            from burrow.app import BurrowApp

            config = getattr(cast(BurrowApp, self.app).broker, "proto_config", "")
            try:
                text = decode_proto(config, delivery.routing_key, delivery.decoded.data)
            except ValueError as exc:
                return str(exc)
            if text is not None:
                return text[:32_768]
            return "No Protobuf mapping for this routing key. Use Decoded or Raw hex."
        return delivery.format_body(delivery.decoded.data[:32_768])

    @on(Button.Pressed, ".message-tools")
    def open_message_tools(self) -> None:
        from burrow.app import BurrowApp
        from burrow.broker.client import Broker
        from burrow.publish.publishing import PublishScreen

        delivery = self.entries.get(self.selected or "")
        if delivery is None:
            return
        app = cast(BurrowApp, self.app)
        broker = app.broker
        mark = bookmark_id(delivery)
        can_publish = isinstance(broker, Broker) and not broker.read_only
        selected = self.selected
        session = self.session_key

        def choose(action: str | None) -> None:
            if action in {"decoded", "hex", "protobuf"}:
                self.payload_mode = action
                self.inspect(self.selected, redraw=True)
            elif action == "copy":
                app.copy_to_clipboard(self.payload_view(delivery))
                app.notify("Copied the displayed payload preview.")
            elif action == "bookmark":
                if mark in self.bookmarks:
                    self.bookmarks.pop(mark)
                else:
                    if len(self.bookmarks) >= 500:
                        self.bookmarks.pop(next(iter(self.bookmarks)))
                    self.bookmarks[mark] = None
                self.inspect(self.selected, redraw=True)
            elif action == "next-bookmark":
                indexes = [
                    index
                    for index, item in enumerate(self.entries.values())
                    if bookmark_id(item) in self.bookmarks
                ]
                if indexes:
                    row = next((i for i in indexes if i > self.table.cursor_row), indexes[0])
                    if self.id == "live-inspector":
                        app.stream.follow = False
                        app.stream.dirty = True
                    self.table.move_cursor(row=row, animate=False)
                else:
                    app.notify("No bookmarks in the visible messages.")
            elif action == "publish-copy" and isinstance(broker, Broker) and app.broker is broker:
                app.push_screen(
                    PublishScreen(broker, delivery.exchange, delivery.routing_key, delivery)
                )
            elif action in {"pin-baseline", "compare-message"}:
                self.compare_delivery(delivery, selected, session, pin=action == "pin-baseline")

        app.push_screen(
            MessageTools(
                can_publish=can_publish,
                bookmark=mark in self.bookmarks,
                can_decode=bool(getattr(broker, "proto_config", "")),
                can_compare=app.diff_baseline is not None,
            ),
            choose,
        )

    @work
    async def compare_delivery(
        self, delivery: Delivery, key: str | None, session: int | None, *, pin: bool
    ) -> None:
        from burrow.app import BurrowApp

        app = cast(BurrowApp, self.app)
        if session is not None and key is not None:
            history = await app.history()
            try:
                message = (
                    await asyncio.to_thread(saved_message, history, session, int(key))
                    if history
                    else None
                )
            except OSError, sqlite3.Error, LookupError, ValueError:
                message = None
        else:
            message = QueryMessage(
                0, app.stream.source or Source("Capture", ""), app.broker.vhost, delivery
            )
        if message is None:
            app.notify("The captured message is no longer available.", severity="warning")
            return
        app.compare_message(message, pin=pin)

    def delivery_details(
        self, delivery: Delivery, envelope: Envelope | None, palette: str, surface: str
    ) -> list[RenderableType]:
        batch = delivery.batch
        if envelope is None or batch is None:
            return []
        count = len(batch.records)
        self.query_one(".delivery-prev", Button).disabled = self.record_index == 0
        self.query_one(".delivery-next", Button).disabled = self.record_index + 1 >= count
        self.query_one(".delivery-export", Button).disabled = not count
        self.query_one(".delivery-related", Button).disabled = not (
            envelope.kind in SCHEMA_TYPES
            or envelope.kind == "hds-data"
            or (envelope.kind == "audit-log" and envelope.correlation)
        )
        format_label = (
            f"{count:,} records" if envelope.kind not in SCHEMA_TYPES else "HDS templates"
        )
        info = [
            f"Producer {envelope.producer or '—'} · source {envelope.source or '—'}",
            f"Environment {envelope.environment or '—'} · header v{envelope.header_version or '—'}",
        ]
        if envelope.sent:
            info.append(f"Published {envelope.sent}")
        if envelope.correlation:
            info.append(f"Correlation {envelope.correlation}")
        if envelope.low_latency:
            info.append("Requested low-latency ingestion")
        details: list[RenderableType] = [
            Text(
                terminal_text(f"{envelope.namespace} / {envelope.dataset} / {envelope.version}"),
                style="bold",
            ),
            Text(
                f"{terminal_text(envelope.kind)} · {terminal_text(envelope.event)} · {format_label}"
            ),
            *[
                Text(f"⚠ {terminal_text(issue)}", style="yellow")
                for issue in (*envelope.warnings, *batch.warnings)
            ],
        ]
        if count:
            value = json.dumps(batch.records[self.record_index], indent=2, ensure_ascii=True)
            details.extend(
                (
                    Text(f"\nRECORD {self.record_index + 1:,} OF {count:,}", style="bold"),
                    Syntax(
                        value[:32_768],
                        "json",
                        theme=palette,
                        background_color=surface,
                        word_wrap=True,
                    ),
                )
            )
        return [
            *details,
            Text("\nDELIVERY METADATA", style="bold"),
            Text(terminal_text("\n".join(info), multiline=True)),
            Text(""),
        ]

    @on(Button.Pressed, ".delivery-prev, .delivery-next")
    def step_record(self, event: Button.Pressed) -> None:
        self.record_index += -1 if event.button.has_class("delivery-prev") else 1
        self.inspect(self.selected, redraw=True)

    @on(Button.Pressed, ".delivery-export")
    def choose_delivery_export(self) -> None:
        delivery = self.entries.get(self.selected or "")
        if delivery is None:
            return
        visible = tuple(self.entries.values())
        record = self.record_index

        def export(selection: str | None) -> None:
            if selection:
                self.export_delivery(
                    visible if selection == "visible" else (delivery,),
                    record if selection == "record" else None,
                )

        self.app.push_screen(DeliveryExport(), export)

    @work
    async def export_delivery(self, deliveries: tuple[Delivery, ...], record: int | None) -> None:
        from burrow.app import BurrowApp

        output = Path(cast(BurrowApp, self.app).settings.output).expanduser()
        path = output / f"delivery-{uuid4().hex[:12]}.ndjson"
        try:
            count = await asyncio.to_thread(export_records, path, deliveries, record)
        except (OSError, ValueError, UnicodeError) as exc:
            self.notify(terminal_text(str(exc)), title="NDJSON export", severity="error")
            return
        if count:
            self.notify(f"Saved {count:,} records to {terminal_text(str(path))}")

    @on(Button.Pressed, ".delivery-related")
    @work(exclusive=True, group="delivery-context")
    async def show_related(self) -> None:
        from burrow.app import BurrowApp

        key = self.selected
        delivery = self.entries.get(key or "")
        if key is None or delivery is None or delivery.envelope is None:
            return
        envelope = delivery.envelope
        app = cast(BurrowApp, self.app)
        audit = envelope.kind == "audit-log"
        session = self.session_key
        if session is not None:
            try:
                history = await app.history()
                if history is None:
                    return
                candidates = await asyncio.to_thread(
                    history.delivery_context, session, int(key), envelope
                )
            except (OSError, ValueError, sqlite3.Error) as exc:
                self.notify(app.error_text(exc), title="Delivery context", severity="error")
                return
        else:
            candidates = []
            for entry in app.stream.frozen or app.stream.entries:
                if not audit and entry.key == key:
                    break
                if related_delivery(entry.delivery, envelope):
                    candidates.append(entry.delivery)
        if key != self.selected or session != self.session_key or not self.is_on_screen:
            return
        if audit:
            contents: list[RenderableType] = [
                Text(terminal_text(envelope.correlation)),
                *[
                    Text(
                        terminal_text(
                            f"{row.received}  {item.event}  {item.dataset}  {item.producer or '—'}"
                            f"  {item.message_id or '—'}"
                        )
                    )
                    for row in candidates
                    if (item := row.envelope) is not None
                ],
            ]
            if not candidates:
                contents.append(Text("No matching audit batches in this capture."))
            app.push_screen(DeliveryContext("Audit transaction", contents))
        else:
            app.push_screen(
                DeliveryContext("HDS schema", *self.schema_context(delivery, candidates))
            )

    @staticmethod
    def schema_context(
        delivery: Delivery, candidates: list[Delivery]
    ) -> list[list[RenderableType]]:
        current = delivery.batch
        if current is None:
            return []
        columns: list[list[RenderableType]] = []
        for side in ("active", "cold"):
            contents: list[RenderableType] = []
            columns.append(contents)
            older = [
                (
                    item.received,
                    item.envelope.version if item.envelope else "",
                    batch.templates[side],
                )
                for item in candidates
                if (batch := item.batch) is not None and side in batch.templates
            ]
            if side in current.templates:
                value = current.templates[side]
                stamp = delivery.received
                version = delivery.envelope.version if delivery.envelope else ""
            elif delivery.envelope and delivery.envelope.kind == "hds-data" and older:
                stamp, version, value = older.pop()
            else:
                contents.append(Text(f"No matching {side} template in this capture.", style="dim"))
                continue
            contents.append(Text(f"{side.upper()} · {version} · {stamp}", style="bold"))
            if older:
                difference = template_diff(older[-1][2], value, side)
                contents.append(
                    Text(difference[:40_000] or "No changes from the previous template.")
                )
            contents.append(
                Syntax(
                    json.dumps(value, indent=2, ensure_ascii=True)[:40_000], "json", word_wrap=True
                )
            )
        return columns


class OffsetForm(ModalScreen[Source]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, source: Source) -> None:
        super().__init__()
        self.source = source

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Read RabbitMQ stream", classes="dialog-title")
            yield Label("Offset: first, last, next, a number, relative time, or an ISO timestamp.")
            yield Input("next", id="stream-offset")
            yield Label("", id="form-error", markup=False)
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="cancel")
                yield Button("Read stream", id="confirm", variant="primary")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    @on(Input.Submitted)
    @on(Button.Pressed, "#confirm")
    def submit(self) -> None:

        from burrow.core.exports import parse_offset

        try:
            offset = parse_offset(self.query_one(Input).value)
        except ValueError as exc:
            self.query_one("#form-error", Label).update(str(exc))
            return
        self.dismiss(replace(self.source, offset=offset))

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss()
