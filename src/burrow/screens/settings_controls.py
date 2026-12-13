from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, cast

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Button, Input, Label, Select, Switch

from burrow.core.file_paths import PathRequest
from burrow.screens.settings_schema import Setting
from burrow.ui.file_picker import PathField
from burrow.ui.theme_picker import ThemePicker, theme_label

if TYPE_CHECKING:
    from burrow.app import BurrowApp


class SettingRow(Vertical):
    def __init__(
        self,
        key: str,
        spec: Setting,
        value: str | bool | int,
        default: str | bool | int,
        *,
        control_id: str | None = None,
        profiles: Iterable[str] = (),
    ) -> None:
        super().__init__(classes="setting-row")
        self.key = key
        self.spec = spec
        self.initial = value
        self.default = default
        self.control_id = control_id or f"cfg-{key}"
        self.theme_value = str(value)
        self.profiles = tuple(profiles)

    @property
    def control(self) -> Widget:
        return self.query_one(f"#{self.control_id}")

    def compose(self) -> ComposeResult:
        yield Label(self.spec.label, classes="setting-title", markup=False)
        kind = self.spec.control
        if kind == "switch":
            yield Switch(bool(self.initial), id=self.control_id)
        elif kind in {"select", "profile"}:
            options = (
                [(name, name) for name in self.profiles] if kind == "profile" else self.spec.options
            )
            initial = str(self.initial)
            if kind == "profile":
                options = [("Launch environment / local defaults", ""), *options]
                if initial and initial not in self.profiles:
                    options.append((initial, initial))
            yield Select(options, value=initial, allow_blank=False, id=self.control_id)
        elif kind == "theme":
            yield Button("", id=self.control_id, classes="choose-theme")
        elif kind in {"file", "folder", "new-folder", "database"}:
            yield PathField(
                PathRequest(
                    self.spec.label,
                    "open" if kind == "file" else "save" if kind == "database" else "folder",
                    str(self.initial),
                    existing=kind == "database",
                    new_folder=kind in {"database", "new-folder"},
                ),
                control_id=self.control_id,
            )
        else:
            yield Input(
                str(self.initial),
                id=self.control_id,
                password=kind == "password",
                type="integer" if kind == "integer" else "text",
            )

    def on_mount(self) -> None:
        self.control.tooltip = Text(self.spec.describe(self.default))
        self.refresh_field()
        if self.spec.control == "theme":
            self.app.theme_changed_signal.subscribe(self, self.refresh_field)

    def value(self) -> str | int | bool:
        control = self.control
        if isinstance(control, Switch):
            return control.value
        if isinstance(control, Select):
            return "" if control.value is Select.NULL else str(control.value)
        if isinstance(control, Input):
            if self.spec.control == "integer":
                try:
                    return int(control.value)
                except ValueError:
                    raise ValueError(f"{self.spec.label}: {self.spec.allowed}") from None
            return control.value if self.spec.control == "password" else control.value.strip()
        return self.theme_value

    def reset(self) -> None:
        self.set_value(self.default, preview=True)

    def set_value(self, value: str | bool | int, *, preview: bool = False) -> None:
        control = self.control
        if isinstance(control, Switch):
            control.value = bool(value)
        elif isinstance(control, (Select, Input)):
            control.value = str(value)
        else:
            self.theme_value = str(value)
            if preview:
                cast("BurrowApp", self.app).set_theme_choice(self.theme_value)
            self.refresh_field()

    @on(Input.Changed)
    @on(Switch.Changed)
    @on(Select.Changed)
    def refresh_field(self, _theme: object = None) -> None:
        try:
            changed = self.value() != self.default
        except ValueError:
            changed = True
        default = self.spec.display(self.default)
        self.query_one(".setting-title", Label).update(
            f"{self.spec.label}{' *' if changed else ''}  ·  Default {default}"
        )
        if self.spec.control == "theme":
            app = cast("BurrowApp", self.app)
            self.query_one(Button).label = theme_label(self.theme_value, app.system_theme)

    @on(Button.Pressed, ".choose-theme")
    def open_themes(self, event: Button.Pressed) -> None:
        event.stop()
        self.app.push_screen(ThemePicker(self.theme_value), self.choose_theme)

    def choose_theme(self, choice: str | None) -> None:
        if choice is not None:
            self.theme_value = choice
            cast("BurrowApp", self.app).set_theme_choice(choice)
            self.refresh_field()


class SettingHelp(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(self, row: SettingRow) -> None:
        super().__init__()
        self.heading = row.spec.label
        self.description = row.spec.describe(row.default)

    def compose(self) -> ComposeResult:
        with Vertical(id="setting-help", classes="dialog"):
            yield Label(self.heading, classes="dialog-title", markup=False)
            with VerticalScroll():
                yield Label(self.description, markup=False)
            yield Button("Close", id="setting-help-close")

    @on(Button.Pressed, "#setting-help-close")
    def action_close(self) -> None:
        self.dismiss()
