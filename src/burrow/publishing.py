from __future__ import annotations

import base64
import binascii
import json
from dataclasses import replace
from time import monotonic
from typing import TYPE_CHECKING, cast

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, TextArea

from .broker import Broker, BrokerError, DemoBroker
from .catalog import MessageDraft
from .delivery_publish_view import DeliveryPublishScreen
from .models import Delivery, terminal_text
from .notifications import NotificationEvent
from .publish_workspace import CatalogEditor
from .widgets import Question

if TYPE_CHECKING:
    from .app import BurrowApp

PROPERTIES = {
    "content_type",
    "content_encoding",
    "headers",
    "delivery_mode",
    "priority",
    "correlation_id",
    "reply_to",
    "message_id",
    "type",
    "app_id",
}


def prepare_body(body: str, mode: str, metadata: str) -> tuple[bytes, dict]:
    props = json.loads(metadata or "{}")
    if not isinstance(props, dict) or props.keys() - PROPERTIES:
        raise ValueError("Enter a JSON object containing supported AMQP properties.")
    if "headers" in props and not isinstance(props["headers"], dict):
        raise ValueError("AMQP headers must be a JSON object.")
    if mode == "base64":
        try:
            payload = base64.b64decode("".join(body.split()), validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("Enter valid Base64 or choose a text format.") from None
    else:
        payload = body.encode("utf-8")
        if mode == "json":
            json.loads(body)
            props.setdefault("content_type", "application/json")
        else:
            props.setdefault("content_type", "text/plain")
        if props.get("content_encoding"):
            raise ValueError(
                "Remove content_encoding for text, or choose Base64 for encoded bytes."
            )
    if len(payload) > 8 * 1024 * 1024:
        raise ValueError("Publish a body of at most 8 MiB.")
    return payload, props


class PublishScreen(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(
        self,
        broker: Broker | DemoBroker,
        exchange: str = "",
        key: str = "",
        delivery: Delivery | None = None,
        *,
        draft: MessageDraft | None = None,
    ) -> None:
        super().__init__()
        self.broker = broker
        self.initial_exchange = draft.exchange if draft else exchange
        self.initial_key = draft.routing_key if draft else key
        self.delivery = delivery
        self.draft = draft

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label("Publish a test message", classes="dialog-title")
            yield Label(terminal_text(self.broker.label), markup=False)
            with VerticalScroll():
                yield Label("Exchange (blank for default)")
                yield Input(self.initial_exchange, id="publish-exchange")
                yield Label("Routing key")
                yield Input(self.initial_key, id="publish-key")
                yield Select(
                    [("JSON", "json"), ("Text", "text"), ("Base64 bytes", "base64")],
                    value=self.option("format", "base64" if self.delivery else "json"),
                    allow_blank=False,
                    id="publish-format",
                )
                yield Label("Message body")
                body = (
                    base64.b64encode(self.delivery.body).decode("ascii") if self.delivery else "{}"
                )
                yield TextArea(self.draft.body if self.draft else body, id="publish-body")
                yield Label("AMQP properties and headers (JSON)")
                props = (
                    {
                        key: val
                        for key, val in self.delivery.metadata.items()
                        if key in PROPERTIES and val is not None
                    }
                    if self.delivery
                    else {}
                )
                yield TextArea(
                    self.option("properties", json.dumps(props, indent=2)), id="publish-properties"
                )
                yield Button("Save to catalog", id="publish-save-draft")
            yield Label("", id="publish-status", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Review publish", id="publish-review", variant="primary")
                yield Button("Delivery Stream", id="publish-delivery")
                yield Button("Close", id="publish-close")

    def option(self, key: str, default: str) -> str:
        return str(self.draft.options.get(key, default)) if self.draft else default

    @on(Button.Pressed, "#publish-save-draft")
    def save_draft(self) -> None:
        old = self.draft or MessageDraft("amqp", "", "", "")
        draft = replace(
            old,
            exchange=self.query_one("#publish-exchange", Input).value,
            routing_key=self.query_one("#publish-key", Input).value,
            body=self.query_one("#publish-body", TextArea).text,
            options={
                "format": str(self.query_one("#publish-format", Select).value),
                "properties": self.query_one("#publish-properties", TextArea).text,
            },
        )
        self.app.push_screen(CatalogEditor(draft), self.saved_draft)

    def saved_draft(self, draft: MessageDraft | None) -> None:
        if draft is not None:
            self.draft = draft

    @on(Button.Pressed, "#publish-delivery")
    def open_delivery(self) -> None:
        if not self.query_one("#publish-review", Button).disabled:
            self.app.push_screen(
                DeliveryPublishScreen(
                    self.broker,
                    self.query_one("#publish-exchange", Input).value,
                    self.query_one("#publish-key", Input).value,
                )
            )

    @on(Button.Pressed, "#publish-review")
    def review(self) -> None:
        if self.broker.read_only:
            self.query_one("#publish-status", Label).update("This connection profile is read-only.")
            return
        key = self.query_one("#publish-key", Input).value
        exchange = self.query_one("#publish-exchange", Input).value
        try:
            if len(key.encode()) > 255 or len(exchange.encode()) > 255:
                raise ValueError("Exchange and routing key must be at most 255 bytes.")
            payload, props = prepare_body(
                self.query_one("#publish-body", TextArea).text,
                str(self.query_one("#publish-format", Select).value),
                self.query_one("#publish-properties", TextArea).text,
            )
        except (ValueError, UnicodeError) as exc:
            self.query_one("#publish-status", Label).update(terminal_text(str(exc)))
            return
        target = f"{self.broker.label} / {exchange or '(default)'} / {key or '(empty key)'}"
        production = any(
            "prod" in name.casefold()
            for name in (self.broker.cluster_hint, self.broker.cluster_name)
        )
        self.app.push_screen(
            Question(
                "Publish to production?" if production else "Publish this message?",
                terminal_text(f"{target}\n{len(payload):,} bytes", multiline=True),
                "Publish",
            ),
            lambda accept: self.send(exchange, key, payload, props) if accept else None,
        )

    @work
    async def send(self, exchange: str, key: str, payload: bytes, props: dict) -> None:
        app = cast("BurrowApp", self.app)
        status = self.query_one("#publish-status", Label)
        button = self.query_one("#publish-review", Button)
        if button.disabled:
            return
        if app.broker is not self.broker:
            status.update("The active broker changed. Reopen the publisher for the new connection.")
            return
        button.disabled = True
        status.update("Waiting for RabbitMQ confirmation…")
        started = monotonic()
        try:
            await self.broker.publish(exchange, key, payload, props)
        except BrokerError as exc:
            status.update(terminal_text(str(exc)))
            app.notify(
                terminal_text(str(exc)), title="RabbitMQ publish", severity="error", markup=False
            )
        else:
            status.update("RabbitMQ confirmed the publish.")
            app.notify(
                "RabbitMQ confirmed the publish.",
                title="RabbitMQ publish",
                event=NotificationEvent.DONE,
                duration=monotonic() - started,
            )
        finally:
            button.disabled = False

    @on(Button.Pressed, "#publish-close")
    def action_close(self) -> None:
        if not self.query_one("#publish-review", Button).disabled:
            self.dismiss()
