from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Switch

HELP = "{{uuid}}, {{timestamp}}, {{sequence}}, {{random}}, {{prompt:name}}"


def template_toggle(enabled: bool, id: str) -> Horizontal:
    return Horizontal(
        Label("Render payload template"), Switch(enabled, id=id, tooltip=HELP), classes="switch-row"
    )


class TemplateValues(ModalScreen[dict[str, str] | None]):
    BINDINGS = [("escape", "close", "Cancel")]

    def __init__(self, fields: tuple[str, ...]) -> None:
        super().__init__()
        self.fields = fields

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label("Template values", classes="dialog-title")
            with VerticalScroll():
                for index, field in enumerate(self.fields):
                    yield Label(field, markup=False)
                    yield Input(id=f"template-field-{index}", max_length=4096)
            yield Label("", id="template-error", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Preview", id="template-preview", variant="primary")
                yield Button("Cancel", id="template-cancel")

    @on(Button.Pressed, "#template-preview")
    def preview(self) -> None:
        values = {
            name: self.query_one(f"#template-field-{index}", Input).value
            for index, name in enumerate(self.fields)
        }
        if any(not value or len(value.encode()) > 4096 for value in values.values()):
            self.query_one("#template-error", Label).update("Enter each value, up to 4 KiB.")
            return
        self.dismiss(values)

    @on(Button.Pressed, "#template-cancel")
    def action_close(self) -> None:
        self.dismiss(None)
