from __future__ import annotations

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Label, SelectionList, TextArea

from burrow.broker.client import Broker, BrokerError, DemoBroker
from burrow.core.models import Source, terminal_text
from burrow.routing.filter import RoutingFilter


class RoutingFilterScreen(ModalScreen[RoutingFilter]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(
        self,
        broker: Broker | DemoBroker,
        source: Source,
        choices: RoutingFilter,
        observed: tuple[str, ...],
    ):
        super().__init__()
        self.broker = broker
        self.source = source
        self.choices = choices
        self.observed = tuple(dict.fromkeys((*choices.keys, *observed)))

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label("Routing keys", classes="dialog-title")
            yield Label("Observed and bound keys")
            yield SelectionList(
                *(
                    (terminal_text(key) or "(empty key)", (key, False), key in self.choices.keys)
                    for key in self.observed
                ),
                id="routing-key-choices",
            )
            yield Label("One topic pattern per line · * one word · # zero or more")
            yield TextArea("\n".join(self.choices.patterns), id="routing-patterns")
            yield Checkbox(
                "Capture matching only", value=self.choices.capture_only, id="routing-capture-only"
            )
            if self.source.kind == "Queue":
                yield Label("Queue reads still affect delivery of non-matching messages.")
            yield Label("", id="routing-filter-status", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Apply", id="routing-filter-apply", variant="primary")
                yield Button("Clear", id="routing-filter-clear")
                yield Button("Cancel", id="routing-filter-cancel")

    @work
    async def on_mount(self) -> None:
        picker = self.query_one(SelectionList)
        picker.focus()
        try:
            keys = tuple(
                dict.fromkeys(
                    binding.routing_key for binding in await self.broker.bindings(self.source)
                )
            )
        except BrokerError:
            self.query_one("#routing-filter-status", Label).update(
                "Bound keys unavailable. Observed keys can still be used."
            )
            return
        picker.add_options(
            (
                f"{terminal_text(key)} (pattern)"
                if pattern
                else terminal_text(key) or "(empty key)",
                (key, pattern),
                False,
            )
            for key in keys[:128]
            if (
                pattern := (
                    (self.source.kind != "Exchange" or self.source.exchange_type == "topic")
                    and any(word in {"*", "#"} for word in key.split("."))
                )
            )
            or key not in self.observed
        )

    @on(Button.Pressed, "#routing-filter-apply")
    def apply(self) -> None:
        selected = self.query_one(SelectionList).selected
        keys = tuple(key for key, pattern in selected if not pattern)
        patterns = tuple(
            dict.fromkeys(
                (
                    *(key for key, pattern in selected if pattern),
                    *(line for line in self.query_one(TextArea).text.splitlines() if line),
                )
            )
        )
        candidate = RoutingFilter(
            keys, patterns, bool(keys or patterns) and self.query_one(Checkbox).value
        )
        try:
            candidate.validate()
        except ValueError as exc:
            self.query_one("#routing-filter-status", Label).update(str(exc))
        else:
            self.dismiss(candidate)

    @on(Button.Pressed, "#routing-filter-clear")
    def clear(self) -> None:
        self.dismiss(RoutingFilter())

    @on(Button.Pressed, "#routing-filter-cancel")
    def action_close(self) -> None:
        self.dismiss()
