"""Keyboard forms for the Query workbench's structured drafts."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Iterable
from dataclasses import replace
from typing import Literal, cast

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Switch, TextArea

from burrow.core.masking import MaskRule
from burrow.core.models import terminal_text
from burrow.query.builder import (
    AGGREGATES,
    COLUMNS,
    COMPARISONS,
    NULL_TESTS,
    TRANSFORMS,
    BuilderSpec,
    Field,
    Filter,
    Projection,
    suggest,
    validate,
)
from burrow.query.engine import QueryMessage

Step = Literal["fields", "filters", "group", "sort"]
STEP_LABELS: dict[Step, str] = {
    "fields": "Fields",
    "filters": "Filters",
    "group": "Group",
    "sort": "Sort / limit",
}


class BuilderPanel(Vertical):
    def compose(self) -> ComposeResult:
        with Horizontal(classes="query-toolbar"):
            for key, label in STEP_LABELS.items():
                yield Button(label, id=f"builder-{key}")
            yield Button("Open as SQL", id="builder-open-sql")
        yield TextArea(read_only=True, id="builder-sql")


class BuilderEdit(ModalScreen[BuilderSpec]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(
        self,
        step: Step,
        spec: BuilderSpec,
        messages: Iterable[QueryMessage],
        rules: tuple[MaskRule, ...],
    ) -> None:
        super().__init__()
        self.step = step
        self.spec = spec
        self.messages = messages
        self.rules = rules
        self.suggestions: dict[Field, tuple[str, ...]] = {}
        self.selected_field = Field("routing_key")
        self.fields = dict.fromkeys(
            (
                *(Field(name) for name in COLUMNS),
                *(item.field for item in spec.columns),
                *(item.field for item in spec.filters),
            )
        )

    def compose(self) -> ComposeResult:
        heading = "Group and aggregate" if self.step == "group" else STEP_LABELS[self.step]
        with Vertical(classes="dialog", id="builder-form"):
            yield Label(heading, classes="dialog-title")
            with VerticalScroll(id="builder-form-scroll"):
                if self.step == "sort":
                    yield Label("Sort by")
                    yield Select(
                        [("Unsorted", ""), *((Text(name), name) for name in self.spec.names)],
                        allow_blank=False,
                        value=self.spec.order,
                        id="builder-order",
                    )
                    with Horizontal(classes="switch-row"):
                        yield Label("Descending")
                        yield Switch(self.spec.descending, id="builder-descending")
                    yield Label("Row limit")
                    yield Input(
                        "" if self.spec.limit is None else str(self.spec.limit),
                        placeholder="Leave blank for the workbench limit",
                        type="integer",
                        id="builder-limit",
                    )
                else:
                    label = {"fields": "field", "filters": "filter", "group": "aggregate"}[
                        self.step
                    ]
                    yield Label(f"Add or edit a {label}")
                    yield Select(
                        [
                            (f"New {label}", -1),
                            *((Text(terminal_text(item.label)), key) for key, item in self.items()),
                        ],
                        allow_blank=False,
                        value=-1,
                        id="builder-item",
                    )
                    if self.step == "group":
                        yield Label("The selected fields become group keys.")
                    operations = (
                        COMPARISONS
                        if self.step == "filters"
                        else AGGREGATES
                        if self.step == "group"
                        else TRANSFORMS
                    )
                    yield Label("Operation")
                    yield Select(
                        [(label, key) for key, label in operations.items()],
                        allow_blank=False,
                        id="builder-operation",
                    )
                    yield Label("Field", id="builder-field-label")
                    yield Select(
                        self.field_options(),
                        allow_blank=False,
                        value=Field("routing_key"),
                        id="builder-field",
                    )
                    yield Input(
                        placeholder="JSON Pointer, e.g. /customer/region", id="builder-pointer"
                    )
                    if self.step == "filters":
                        yield Input(placeholder="Filter value", id="builder-value", max_length=512)
                        yield Select([], prompt="Sample values (masked)", id="builder-suggestion")
                    else:
                        yield Input(
                            placeholder="Output name (optional)", id="builder-alias", max_length=80
                        )
            yield Label("", id="builder-form-error", markup=False)
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="builder-form-cancel")
                if self.step != "sort":
                    yield Button("Remove", id="builder-remove", disabled=True)
                yield Button("Apply", variant="primary", id="builder-apply")

    def field_options(self) -> list[tuple[Text, Field]]:
        return [(Text(terminal_text(field.label)), field) for field in self.fields]

    def items(self) -> Iterable[tuple[int, Filter | Projection]]:
        if self.step == "filters":
            yield from enumerate(self.spec.filters)
        else:
            for key, item in enumerate(self.spec.columns):
                if (item.operation in AGGREGATES) == (self.step == "group"):
                    yield key, item

    def on_mount(self) -> None:
        if self.step == "sort":
            self.query_one("#builder-order").focus()
        else:
            self.query_one("#builder-item").focus()
            self.update_operation()
            self.sample()

    @work
    async def sample(self) -> None:
        try:
            self.suggestions = await asyncio.to_thread(suggest, self.messages, self.rules)
        except OSError, sqlite3.Error, ValueError, RecursionError:
            return
        if not self.is_mounted:
            return
        picker = self.query_one("#builder-field", Select)
        selected = picker.value
        self.fields.update(dict.fromkeys(self.suggestions))
        picker.set_options(self.field_options())
        picker.value = selected
        self.update_suggestions()

    def current_field(self) -> Field:
        field = self.query_one("#builder-field", Select).value
        if not isinstance(field, Field):
            field = self.selected_field
        return Field(field.column, self.query_one("#builder-pointer", Input).value)

    @on(Select.Changed, "#builder-field")
    def field_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, Field) and event.value == event.select.value:
            if event.value != self.selected_field:
                self.selected_field = event.value
                self.query_one("#builder-pointer", Input).value = event.value.pointer
            self.update_operation()

    @on(Input.Changed, "#builder-pointer")
    def update_suggestions(self) -> None:
        if self.step == "filters":
            values = self.suggestions.get(self.current_field(), ())
            self.query_one("#builder-suggestion", Select).set_options(
                [(Text(terminal_text(value)), value) for value in values]
            )

    @on(Select.Changed, "#builder-operation")
    def update_operation(self) -> None:
        operation = self.query_one("#builder-operation", Select).value
        picker = self.query_one("#builder-field", Select)
        has_field = operation != "count_rows"
        picker.disabled = not has_field
        self.query_one("#builder-field-label").display = has_field
        picker.display = has_field
        self.query_one("#builder-pointer").display = (
            has_field
            and isinstance(picker.value, Field)
            and picker.value.column in {"payload_json", "headers", "properties"}
        )
        if self.step == "filters":
            wants_value = operation not in NULL_TESTS
            self.query_one("#builder-value").display = wants_value
            self.query_one("#builder-suggestion").display = wants_value
            self.update_suggestions()

    @on(Select.Changed, "#builder-suggestion")
    def select_suggestion(self, event: Select.Changed) -> None:
        if isinstance(event.value, str) and event.value == event.select.value:
            self.query_one("#builder-value", Input).value = event.value

    @on(Select.Changed, "#builder-item")
    def edit_item(self, event: Select.Changed) -> None:
        if not isinstance(event.value, int):
            return
        key = event.value
        item = dict(self.items()).get(key)
        self.query_one("#builder-remove", Button).disabled = item is None
        if item is None:
            alias = "#builder-value" if self.step == "filters" else "#builder-alias"
            self.query_one(alias, Input).value = ""
            return
        self.query_one("#builder-field", Select).value = item.field
        self.query_one("#builder-pointer", Input).value = item.field.pointer
        operation = self.query_one("#builder-operation", Select)
        if isinstance(item, Filter):
            operation.value = item.comparison
            self.query_one("#builder-value", Input).value = item.value
        else:
            operation.value = item.operation
            self.query_one("#builder-alias", Input).value = item.alias

    @on(Button.Pressed, "#builder-form-cancel")
    def action_cancel(self) -> None:
        self.dismiss()

    @on(Button.Pressed, "#builder-apply, #builder-remove")
    def apply(self, event: Button.Pressed) -> None:
        remove = event.button.id == "builder-remove"
        try:
            spec = self.edited(remove=remove)
            validate(spec)
        except ValueError as error:
            self.query_one("#builder-form-error", Label).update(terminal_text(str(error)))
        else:
            self.dismiss(spec)

    def edited(self, *, remove: bool) -> BuilderSpec:
        if self.step == "sort":
            raw = self.query_one("#builder-limit", Input).value.strip()
            try:
                limit = int(raw) if raw else None
            except ValueError:
                raise ValueError("Enter a whole-number row limit.") from None
            return replace(
                self.spec,
                order=str(self.query_one("#builder-order", Select).value),
                descending=self.query_one("#builder-descending", Switch).value,
                limit=limit,
            )
        key = cast(int, self.query_one("#builder-item", Select).value)
        operation = str(self.query_one("#builder-operation", Select).value)
        field = self.current_field() if operation != "count_rows" else Field("message_id")
        if self.step == "filters":
            filters = list(self.spec.filters)
            if remove:
                filters.pop(key)
            else:
                value = (
                    "" if operation in NULL_TESTS else self.query_one("#builder-value", Input).value
                )
                item = Filter(field, operation, value)
                if key < 0:
                    filters.append(item)
                else:
                    filters[key] = item
            return replace(self.spec, filters=tuple(filters))
        columns = list(self.spec.columns)
        order = self.spec.order
        if remove:
            columns.pop(key)
        else:
            alias = self.query_one("#builder-alias", Input).value.strip() or default_name(
                field, operation
            )
            item = Projection(field, alias, operation)
            if key < 0:
                columns.append(item)
            else:
                if order == columns[key].alias:
                    order = alias
                columns[key] = item
        spec = replace(self.spec, columns=tuple(columns), order=order)
        return replace(spec, order="") if order and order not in spec.names else spec


def default_name(field: Field, operation: str) -> str:
    if operation == "count_rows":
        return "count"
    name = field.name or field.column
    return name if operation == "value" else f"{operation}_{name}"
