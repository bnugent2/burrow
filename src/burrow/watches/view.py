"""Edit the watch rules for one capture source."""

from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select

from burrow.core.models import Source, terminal_text
from burrow.watches.core import MAX_RULES, WatchRule


class WatchRulesScreen(ModalScreen[tuple[WatchRule, ...]]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(self, source: Source, rules: tuple[WatchRule, ...]) -> None:
        super().__init__()
        self.source = source
        self.rules = rules

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog", id="watch-rule-dialog"):
            yield Label("Watch rules", classes="dialog-title")
            yield Label(terminal_text(self.source.label), markup=False)
            if self.source.kind == "Queue":
                yield Label("Queue reads can consume and acknowledge messages.")
            yield Select(
                [
                    ("New rule", -1),
                    *((terminal_text(rule.name), i) for i, rule in enumerate(self.rules)),
                ],
                value=-1,
                allow_blank=False,
                id="watch-rule-select",
            )
            yield Input(placeholder="Rule name", id="watch-rule-name", max_length=64)
            yield Input(
                placeholder="routing_key=order.* json.status=ready",
                id="watch-rule-condition",
                max_length=4096,
            )
            yield Label("Combine terms to match all of them. Use quotes for values with spaces.")
            yield Label("", id="watch-rule-status", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Save rule", id="watch-rule-save", variant="primary")
                yield Button("Remove rule", id="watch-rule-remove", disabled=True)
                yield Button("Cancel", id="watch-rule-cancel")

    @on(Select.Changed, "#watch-rule-select")
    def select_rule(self) -> None:
        index = self.index
        rule = self.rules[index] if index >= 0 else None
        self.query_one("#watch-rule-name", Input).value = rule.name if rule else ""
        self.query_one("#watch-rule-condition", Input).value = rule.condition if rule else ""
        self.query_one("#watch-rule-remove", Button).disabled = index < 0
        self.query_one("#watch-rule-status", Label).update("")

    @property
    def index(self) -> int:
        value = self.query_one("#watch-rule-select", Select).value
        return value if isinstance(value, int) else -1

    @on(Button.Pressed, "#watch-rule-save")
    def save_rule(self) -> None:
        status = self.query_one("#watch-rule-status", Label)
        rule = WatchRule(
            self.query_one("#watch-rule-name", Input).value.strip(),
            self.query_one("#watch-rule-condition", Input).value.strip(),
        )
        try:
            rule.validate()
            index = self.index
            existing = list(self.rules)
            if any(
                item.name.casefold() == rule.name.casefold() and i != index
                for i, item in enumerate(existing)
            ):
                raise ValueError("Choose a unique name on this source.")
            if index >= 0:
                existing[index] = rule
            elif len(existing) < MAX_RULES:
                existing.append(rule)
            else:
                raise ValueError(f"This source already has {MAX_RULES} rules.")
        except ValueError as exc:
            status.update(str(exc))
            return
        self.dismiss(tuple(existing))

    @on(Button.Pressed, "#watch-rule-remove")
    def remove_rule(self) -> None:
        index = self.index
        if index >= 0:
            self.dismiss(self.rules[:index] + self.rules[index + 1 :])

    @on(Button.Pressed, "#watch-rule-cancel")
    def action_close(self) -> None:
        self.dismiss()
