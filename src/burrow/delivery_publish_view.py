from __future__ import annotations

import asyncio
import gzip
import json
from contextlib import suppress
from dataclasses import replace
from itertools import cycle
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, cast

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static, Switch, TextArea

from .broker import Broker, BrokerError, DemoBroker
from .catalog import DELIVERY_INPUTS, DELIVERY_SELECTS, DELIVERY_SWITCHES, MessageDraft
from .delivery_publish import (
    FORMATS,
    MAX_BODY,
    DeliveryPublish,
    RunSize,
    example_payload,
    outgoing_properties,
)
from .delivery_stream import SCHEMA_TYPES
from .models import terminal_text
from .notifications import NotificationEvent
from .publish_workspace import CatalogEditor

if TYPE_CHECKING:
    from .app import BurrowApp


class DeliveryReview(ModalScreen[bool]):
    BINDINGS = [("escape", "close", "Cancel")]

    def __init__(self, title: str, preview: str) -> None:
        super().__init__()
        self.title_text = title
        self.preview = preview

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label(self.title_text, classes="dialog-title")
            with VerticalScroll():
                yield Static(self.preview, markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Back", id="delivery-back")
                yield Button("Confirm publish", id="delivery-confirm", variant="warning")

    def on_mount(self) -> None:
        app = cast("BurrowApp", self.app)
        app.notify(
            self.title_text,
            title="Confirmation",
            event=NotificationEvent.ATTENTION,
            prompt_visible=True,
            markup=False,
        )

    @on(Button.Pressed, "#delivery-confirm")
    def confirm(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#delivery-back")
    def action_close(self) -> None:
        self.dismiss(False)


class DeliveryPublishScreen(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(
        self,
        broker: Broker | DemoBroker,
        exchange: str,
        key: str,
        *,
        draft: MessageDraft | None = None,
    ) -> None:
        super().__init__()
        self.broker = broker
        self.exchange = draft.exchange if draft else exchange
        self.key = draft.routing_key if draft else key
        self.draft = draft
        self.stop = asyncio.Event()

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label("Publish Delivery Stream test data", classes="dialog-title")
            yield Label(terminal_text(self.broker.label), markup=False)
            with VerticalScroll():
                yield Label("Delivery Stream format")
                yield Select(
                    FORMATS,
                    value=str(self.option("format", "data-log")),
                    allow_blank=False,
                    id="delivery-format",
                )
                for label, name, value in (
                    ("Exchange (blank for default)", "exchange", self.exchange),
                    ("Routing key · namespace.dataset.version", "key", self.key),
                    ("Application ID · app.namespace", "app", "burrow.test"),
                    ("Source · cluster or server", "source", self.broker.cluster_hint),
                ):
                    yield Label(label)
                    yield Input(str(self.option(name, value)), id=f"delivery-{name}")
                yield Label("Environment / audit event")
                with Horizontal(classes="tool-actions"):
                    yield Select.from_values(
                        ("dev", "test", "staging", "prod"),
                        value=str(self.option("env", "dev")),
                        allow_blank=False,
                        id="delivery-env",
                    )
                    yield Select.from_values(
                        ("create", "update", "delete"),
                        value=str(self.option("event", "create")),
                        allow_blank=False,
                        id="delivery-event",
                    )
                yield Label("Audit correlation ID (blank generates one)")
                yield Input(str(self.option("correlation", "")), id="delivery-correlation")
                for label, name in (
                    ("Gzip payload", "gzip"),
                    ("Request low latency", "latency"),
                    ("Use legacy version header", "legacy"),
                ):
                    with Horizontal(classes="switch-row"):
                        yield Label(label)
                        yield Switch(bool(self.option(name, False)), id=f"delivery-{name}")
                yield Label("Payload")
                yield TextArea(
                    self.draft.body if self.draft else example_payload("data-log"),
                    id="delivery-body",
                )
                yield Input(placeholder="Path to a UTF-8 JSON or LSJ file", id="delivery-file")
                with Horizontal(classes="tool-actions"):
                    yield Button("Load file", id="delivery-load")
                    yield Button("Insert example", id="delivery-example")
                for label, name, default in (
                    ("Records per message (blank preserves the batch)", "batch", ""),
                    ("Message limit (blank for a duration-only run)", "count", "1"),
                    ("Max messages per second", "rate", "1"),
                    ("Duration in seconds (blank for count-only)", "seconds", ""),
                ):
                    yield Label(label)
                    yield Input(str(self.option(name, default)), id=f"delivery-{name}")
                yield Button("Save to catalog", id="delivery-save-draft")
            yield Label("", id="delivery-status", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Review run", id="delivery-review", variant="primary")
                yield Button("Stop", id="delivery-stop", disabled=True)
                yield Button("Close", id="delivery-close")

    def option(self, key: str, default: str | bool) -> str | bool:
        return self.draft.options.get(key, default) if self.draft else default

    @on(Button.Pressed, "#delivery-save-draft")
    def save_draft(self) -> None:
        if self.query_one("#delivery-review", Button).disabled:
            return
        old = self.draft or MessageDraft("delivery", "", "", "")
        options = {key: self.value(key) for key in DELIVERY_INPUTS}
        options.update({key: self.selection(key) for key in DELIVERY_SELECTS})
        draft = replace(
            old,
            exchange=self.value("exchange"),
            routing_key=self.value("key"),
            body=self.query_one("#delivery-body", TextArea).text,
            options={**options, **{key: self.enabled(key) for key in DELIVERY_SWITCHES}},
        )
        self.app.push_screen(CatalogEditor(draft), self.saved_draft)

    def saved_draft(self, draft: MessageDraft | None) -> None:
        if draft is not None:
            self.draft = draft

    def on_mount(self) -> None:
        self.update_format()

    @on(Select.Changed, "#delivery-format")
    def update_format(self) -> None:
        kind = self.selection("format")
        audit = kind == "audit-log"
        event = self.query_one("#delivery-event", Select)
        event.disabled = not audit
        if not audit:
            event.value = "create"
        self.query_one("#delivery-correlation", Input).disabled = not audit
        if audit:
            self.query_one("#delivery-latency", Switch).value = False
        self.query_one("#delivery-latency", Switch).disabled = audit
        self.query_one("#delivery-batch", Input).disabled = kind in SCHEMA_TYPES

    def value(self, field: str) -> str:
        return self.query_one(f"#delivery-{field}", Input).value.strip()

    def selection(self, field: str) -> str:
        return str(self.query_one(f"#delivery-{field}", Select).value)

    def enabled(self, field: str) -> bool:
        return self.query_one(f"#delivery-{field}", Switch).value

    def status(self, message: str) -> None:
        self.query_one("#delivery-status", Label).update(terminal_text(message))

    @on(Button.Pressed, "#delivery-example")
    def insert_example(self) -> None:
        self.query_one("#delivery-body", TextArea).load_text(
            example_payload(self.selection("format"))
        )
        self.status("Example loaded. Review the payload and destination before sending.")

    @on(Button.Pressed, "#delivery-load")
    @work(exclusive=True, group="delivery-import")
    async def load_file(self) -> None:
        def read(path: Path) -> str:
            with path.open("rb") as file:
                data = file.read(MAX_BODY + 1)
            if len(data) > MAX_BODY:
                raise ValueError("Load up to 8 MiB of UTF-8 input.")
            return data.decode("utf-8-sig")

        try:
            text = await asyncio.to_thread(read, Path(self.value("file")).expanduser())
        except UnicodeError:
            self.status("The payload file must be UTF-8.")
        except (ValueError, OSError) as exc:
            self.status(str(exc))
        else:
            self.query_one("#delivery-body", TextArea).load_text(text)
            self.status("Payload loaded.")

    @on(Button.Pressed, "#delivery-review")
    @work(exclusive=True, group="delivery-preview")
    async def review(self) -> None:
        if self.broker.read_only:
            self.status("This connection profile is read-only.")
            return
        spec = DeliveryPublish(
            self.value("exchange"),
            self.value("key"),
            self.value("app"),
            self.value("source"),
            self.selection("env"),
            self.selection("format"),
            self.selection("event"),
            self.enabled("gzip"),
            self.enabled("latency"),
            self.enabled("legacy"),
            self.value("correlation") if self.selection("format") == "audit-log" else "",
        )
        try:
            run = RunSize(
                int(self.value("count") or "0"),
                float(self.value("rate")),
                float(self.value("seconds") or "0"),
            )
            run.validate()
            groups = await asyncio.to_thread(
                spec.batches,
                self.query_one("#delivery-body", TextArea).text,
                int(self.value("batch") or "0"),
            )
        except (ValueError, UnicodeError, RecursionError) as exc:
            self.status(str(exc))
            return
        body, props = groups[0]
        display = gzip.decompress(body) if spec.compress else body
        limits = " or ".join(
            part
            for part in (
                f"{run.count:,} messages" if run.count else "",
                f"{run.seconds:g} seconds" if run.seconds else "",
            )
            if part
        )
        production = spec.environment == "prod" or any(
            "prod" in hint.casefold()
            for hint in (
                self.broker.cluster_hint,
                self.broker.cluster_name,
                self.broker.label,
            )
        )
        preview = (
            f"{self.broker.label}\nExchange {spec.exchange or '(default)'}\n"
            f"Routing key {spec.routing_key}\n"
            f"Stop after {limits}. Up to {run.rate:g} messages/s.\n"
            f"{len(groups):,} prepared batches. Longer runs repeat these batches.\n"
            "The run stops if RabbitMQ rejects a message or fails to confirm it.\n\n"
            f"First batch · {len(body):,} wire bytes\n"
            f"{json.dumps(props, indent=2)}\n"
            "Timestamp and audit message ID are set at send time.\n\n"
            f"{display[:32_768].decode('utf-8', errors='replace')}"
        )
        if len(display) > 32_768:
            preview += "\n… Preview limited to the first 32 KiB."
        self.app.push_screen(
            DeliveryReview(
                "Confirm production Delivery Stream run"
                if production
                else "Review Delivery Stream run",
                terminal_text(preview, multiline=True),
            ),
            lambda confirmed: self.send(spec, run, groups) if confirmed else None,
        )

    @work
    async def send(
        self, spec: DeliveryPublish, run: RunSize, groups: list[tuple[bytes, dict]]
    ) -> None:
        app = cast("BurrowApp", self.app)
        review = self.query_one("#delivery-review", Button)
        stop = self.query_one("#delivery-stop", Button)
        if review.disabled:
            return
        if app.broker is not self.broker:
            self.status("The active broker changed. Reopen the publisher.")
            return
        review.disabled = True
        stop.disabled = False
        self.stop.clear()
        self.status("Opening a confirmed RabbitMQ channel…")
        confirmed = 0
        run_started = monotonic()
        in_flight = False
        try:
            async with self.broker.publisher(spec.exchange, spec.routing_key) as publish:
                loop = asyncio.get_running_loop()
                deadline = loop.time() + run.seconds if run.seconds else float("inf")
                for body, properties in cycle(groups):
                    started = loop.time()
                    if self.stop.is_set() or started >= deadline:
                        break
                    in_flight = True
                    await publish(body, outgoing_properties(properties))
                    in_flight = False
                    confirmed += 1
                    self.status(f"{confirmed:,} confirmed · 0 failed")
                    if (run.count and confirmed >= run.count) or self.stop.is_set():
                        break
                    delay = min(started + 1 / run.rate, deadline) - loop.time()
                    if delay > 0:
                        with suppress(asyncio.TimeoutError):
                            await asyncio.wait_for(self.stop.wait(), delay)
        except BrokerError as exc:
            self.status(f"{confirmed:,} confirmed · {int(in_flight)} unconfirmed · {exc}")
            app.notify(str(exc), title="Delivery Stream", severity="error", markup=False)
        else:
            state = "Stopped" if self.stop.is_set() else "Finished"
            self.status(f"{state} · {confirmed:,} confirmed · 0 failed")
            app.notify(
                f"{state} · {confirmed:,} confirmed",
                title="Delivery Stream",
                event=NotificationEvent.INFO if self.stop.is_set() else NotificationEvent.DONE,
                duration=monotonic() - run_started,
            )
        finally:
            review.disabled = False
            stop.disabled = True

    @on(Button.Pressed, "#delivery-stop")
    def stop_run(self) -> None:
        self.stop.set()
        self.status("Stopping after the current publisher confirmation…")

    @on(Button.Pressed, "#delivery-close")
    def action_close(self) -> None:
        if not self.query_one("#delivery-review", Button).disabled:
            self.dismiss()
