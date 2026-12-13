from dataclasses import replace
from typing import TYPE_CHECKING, cast

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Switch

from burrow.notifications.settings import NotificationSettings

if TYPE_CHECKING:
    from burrow.app import BurrowApp

SWITCHES = {
    "enabled": "External notifications",
    "toast": "In-app toasts",
    "sound": "Sounds",
    "bell": "Terminal bell",
    "desktop": "Desktop notifications",
    "only_when_unfocused": "Show external popups only when unfocused",
    "show_details": "Include details in external popups",
    "info_external": "Send informational alerts externally",
}
FIELDS = {
    "sound_volume": "Volume (0–1)",
    "min_duration_seconds": "Minimum task duration (seconds)",
    "debounce_ms": "Minimum time between alerts (milliseconds)",
    "sound_dir": "Custom sound directory",
}


class NotificationPreferences(ModalScreen[None]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, settings: NotificationSettings) -> None:
        super().__init__()
        self.settings = settings
        self.saving = False

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label("Notifications", classes="dialog-title")
            with VerticalScroll():
                for key, label in SWITCHES.items():
                    with Horizontal(classes="switch-row"):
                        yield Label(label)
                        yield Switch(getattr(self.settings, key), id=f"notify-{key}")
                for key, label in FIELDS.items():
                    yield Label(label)
                    yield Input(str(getattr(self.settings, key)), id=f"notify-{key}")
                yield Label("Terminal notification protocol")
                yield Select(
                    [
                        ("Auto", "auto"),
                        ("Off", "off"),
                        ("OSC 9", "9"),
                        ("OSC 777", "777"),
                        ("OSC 99", "99"),
                    ],
                    value=self.settings.osc,
                    allow_blank=False,
                    id="notify-osc",
                )
            yield Label("", id="notify-settings-status", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Cancel", id="notify-cancel")
                yield Button("Save", id="notify-save", variant="primary")

    def action_cancel(self) -> None:
        if not self.saving:
            self.dismiss()

    @on(Button.Pressed, "#notify-cancel")
    def cancel(self) -> None:
        self.action_cancel()

    @on(Button.Pressed, "#notify-save")
    def save(self) -> None:
        self.save_preferences()

    @work
    async def save_preferences(self) -> None:
        if self.saving:
            return
        self.saving = True
        save = self.query_one("#notify-save", Button)
        save.disabled = True
        app = cast("BurrowApp", self.app)
        values = {key: self.query_one(f"#notify-{key}", Input).value for key in FIELDS}
        switches = {key: self.query_one(f"#notify-{key}", Switch).value for key in SWITCHES}
        try:
            settings = replace(
                self.settings,
                **switches,
                sound_volume=float(values["sound_volume"]),
                sound_dir=values["sound_dir"].strip(),
                debounce_ms=int(values["debounce_ms"]),
                min_duration_seconds=float(values["min_duration_seconds"]),
                osc=str(self.query_one("#notify-osc", Select).value),
            )
            settings.validate()
            await app.save_settings(replace(app.settings, notifications=settings))
        except (ValueError, OSError) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "Could not save settings."
            self.query_one("#notify-settings-status", Label).update(message)
        else:
            self.dismiss()
        finally:
            self.saving = False
            save.disabled = False
