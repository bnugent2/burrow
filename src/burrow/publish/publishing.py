from __future__ import annotations

import base64
import json
from dataclasses import replace
from time import monotonic
from typing import TYPE_CHECKING, cast

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Switch, TextArea

from burrow.broker.client import Broker, BrokerError, DemoBroker
from burrow.catalog.store import MessageDraft
from burrow.core.amqp_payload import PROPERTIES
from burrow.core.amqp_payload import prepare_body as prepare_body
from burrow.core.models import Delivery, terminal_text
from burrow.notifications import NotificationEvent
from burrow.publish.delivery_view import DeliveryPublishScreen, DeliveryReview
from burrow.publish.templates import PayloadTemplate
from burrow.publish.templates_view import TemplateValues, template_toggle
from burrow.publish.workspace import CatalogEditor
from burrow.ui.widgets import Question

if TYPE_CHECKING:
    from burrow.app import BurrowApp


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
                yield template_toggle(bool(self.draft and self.draft.templated), "publish-template")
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
            templated=self.query_one("#publish-template", Switch).value,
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
    @work(exclusive=True, group="amqp-preview")
    async def review(self) -> None:
        if self.broker.read_only:
            self.query_one("#publish-status", Label).update("This connection profile is read-only.")
            return
        key = self.query_one("#publish-key", Input).value
        exchange = self.query_one("#publish-exchange", Input).value
        body = self.query_one("#publish-body", TextArea).text
        mode = str(self.query_one("#publish-format", Select).value)
        metadata = self.query_one("#publish-properties", TextArea).text
        templated = self.query_one("#publish-template", Switch).value
        try:
            if len(key.encode()) > 255 or len(exchange.encode()) > 255:
                raise ValueError("Exchange and routing key must be at most 255 bytes.")
            if templated:
                if mode == "base64":
                    raise ValueError("Templates use JSON or text bodies.")
                template = PayloadTemplate.compile(body, json_payload=mode == "json")
                prompts = (
                    await self.app.push_screen_wait(TemplateValues(template.prompts))
                    if template.prompts
                    else {}
                )
                if prompts is None:
                    return
                body = template.render(prompts)
            payload, props = prepare_body(body, mode, metadata)
            if self.draft is not None:
                props = self.draft.with_masks(props)
        except (ValueError, UnicodeError, RecursionError) as exc:
            self.query_one("#publish-status", Label).update(terminal_text(str(exc)))
            return
        target = f"{self.broker.label} / {exchange or '(default)'} / {key or '(empty key)'}"
        production = self.broker.production_risk
        title = "Publish to production?" if production else "Publish this message?"
        size = f"{target}\n{len(payload):,} bytes"
        if templated:
            preview = f"{size}\n\n{payload[:32_768].decode('utf-8', errors='replace')}"
            if len(payload) > 32_768:
                preview += "\n… Preview limited to the first 32 KiB."
            dialog = DeliveryReview(title, terminal_text(preview, multiline=True))
        else:
            dialog = Question(title, terminal_text(size, multiline=True), "Publish")
        self.app.push_screen(
            dialog, lambda accept: self.send(exchange, key, payload, props) if accept else None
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
