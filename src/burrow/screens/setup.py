from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Literal, cast

from textual import events, on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Button, ContentSwitcher, Label, Select

from burrow.core.config import Settings
from burrow.core.models import terminal_text
from burrow.screens.settings_controls import SettingRow
from burrow.screens.settings_schema import DEFAULT_SETTINGS, PREFERENCE_GROUPS, SETTINGS
from burrow.ui.theme_picker import theme_label

if TYPE_CHECKING:
    from burrow.app import BurrowApp

ConnectionChoice = Literal["kubeconfig", "plato", "tmx-cluster", "local", "docker"]
SetupChoice = Literal["kubeconfig", "plato", "tmx-cluster", "local", "docker", "skip", "customize"]
CONNECTION_NAMES = {
    "kubeconfig": "Kubeconfig",
    "plato": "Plato",
    "tmx-cluster": "tmx-cluster (legacy)",
    "local": "Local RabbitMQ",
    "docker": "Local Docker broker",
}


class SetupWizard(ModalScreen[SetupChoice]):
    BINDINGS = [("escape", "cancel", "Close")]

    def __init__(self, config: Settings) -> None:
        super().__init__()
        self.config = config
        self.quick_connection: ConnectionChoice | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="setup-dialog"):
            yield Label("Set up Burrow", id="setup-title")
            with ContentSwitcher(initial="setup-choices", id="setup-pages"):
                with Vertical(id="setup-choices"):
                    yield Label(
                        "Quick setup · choose a RabbitMQ connection", id="setup-description"
                    )
                    yield Button(
                        "Kubeconfig  ·  Existing context", id="kubeconfig", variant="primary"
                    )
                    yield Button("Plato  ·  Select a cluster", id="plato")
                    yield Button("tmx-cluster  ·  Legacy selector", id="tmx-cluster")
                    yield Button("Local RabbitMQ  ·  Use localhost", id="local")
                    yield Button("Docker  ·  Create a local broker", id="docker")
                    yield Button("Customize preferences", id="customize")
                    yield Button("Skip setup", id="skip")
                with Vertical(id="quick-review"):
                    yield Label("", id="quick-summary", markup=False)
                    yield Button("Continue to connection", id="quick-next", variant="primary")
                    yield Button("Back", id="quick-back")

    def on_mount(self) -> None:
        self.query_one("#kubeconfig").focus()

    def show_quick_review(self, choice: ConnectionChoice) -> None:
        self.quick_connection = choice
        default = self.config.profile or "Launch environment / local defaults"
        self.query_one("#setup-title", Label).update("Quick setup · 2/2 · Review")
        self.query_one("#quick-summary", Label).update(
            terminal_text(
                f"Connection method  {CONNECTION_NAMES[choice]}\n"
                f"Launch connection  {default}\n\n"
                "Check the connection settings in the next form before connecting.",
                multiline=True,
            )
        )
        self.query_one("#setup-pages", ContentSwitcher).current = "quick-review"
        self.query_one("#quick-next", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        choice = event.button.id
        if choice in ("kubeconfig", "plato", "tmx-cluster", "local", "docker"):
            self.show_quick_review(choice)
        elif choice == "quick-back":
            self.query_one("#setup-title", Label).update("Set up Burrow")
            self.query_one("#setup-pages", ContentSwitcher).current = "setup-choices"
            self.query_one(f"#{self.quick_connection or 'kubeconfig'}", Button).focus()
        elif choice == "quick-next":
            self.dismiss(self.quick_connection)
        elif choice in ("skip", "customize"):
            self.dismiss(choice)

    def action_cancel(self) -> None:
        self.dismiss()


class CustomizeSetup(ModalScreen[str]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, config: Settings) -> None:
        super().__init__()
        self.original = config
        self.index = 0
        self.steps = (("Connection", ("profile",)), *PREFERENCE_GROUPS)
        self.preview_before = ""
        self.saving = False
        self.saved = False

    @property
    def burrow(self) -> BurrowApp:
        return cast("BurrowApp", self.app)

    def compose(self) -> ComposeResult:
        with Vertical(id="customize-dialog", classes="dialog"):
            yield Label("", id="customize-title", classes="dialog-title", markup=False)
            with ContentSwitcher(initial="customize-step-0", id="customize-steps"):
                for index, (_, keys) in enumerate(self.steps):
                    with VerticalScroll(id=f"customize-step-{index}", classes="form-scroll"):
                        if index == 0:
                            yield Label("Connection to configure after saving")
                            yield Select(
                                [
                                    ("Decide later", ""),
                                    *((label, key) for key, label in CONNECTION_NAMES.items()),
                                ],
                                value="",
                                allow_blank=False,
                                id="customize-connection",
                            )
                        for key in keys:
                            yield SettingRow(
                                key,
                                SETTINGS[key],
                                getattr(self.original, key),
                                getattr(DEFAULT_SETTINGS, key),
                                profiles=sorted(self.original.profiles),
                            )
                with VerticalScroll(id=f"customize-step-{len(self.steps)}"):
                    yield Label("", id="customize-summary", markup=False)
            yield Label("", id="customize-help", markup=False)
            yield Label("", id="customize-error", markup=False)
            with Horizontal(id="customize-actions"):
                yield Button("Back", id="customize-back")
                yield Button("Skip", id="customize-skip")
                yield Button("Next", id="customize-next", variant="primary")

    def on_mount(self) -> None:
        self.preview_before = self.burrow.theme_choice
        self.show_step()

    def current_step(self) -> Widget:
        return self.query_one(f"#customize-step-{self.index}")

    def values(self) -> dict[str, str | int | bool]:
        return {row.key: row.value() for row in self.query(SettingRow)}

    def show_step(self) -> None:
        reviewing = self.index == len(self.steps)
        title = "Review before saving" if reviewing else self.steps[self.index][0]
        self.query_one("#customize-title", Label).update(
            f"{self.index + 1}/{len(self.steps) + 1}  ·  {title}"
        )
        self.query_one("#customize-steps", ContentSwitcher).current = f"customize-step-{self.index}"
        self.query_one("#customize-skip", Button).display = not reviewing
        next_button = self.query_one("#customize-next", Button)
        next_button.label = "Save" if reviewing else "Next"
        self.query_one("#customize-help", Label).update(
            "Arrows scroll. Tab to Save. Esc cancels."
            if reviewing
            else "Focus a setting for help. Esc cancels setup."
        )
        if self.index == 0:
            self.query_one("#customize-connection", Select).focus()
        elif reviewing:
            self.current_step().focus()
        else:
            next(iter(self.current_step().query(SettingRow))).control.focus()

    @on(Button.Pressed, "#customize-back")
    def back(self) -> None:
        if self.saving:
            return
        if self.index == 0:
            self.dismiss("back")
        else:
            self.index -= 1
            self.query_one("#customize-error", Label).update("")
            self.show_step()

    @on(Button.Pressed, "#customize-skip")
    def skip(self) -> None:
        if self.saving or self.index == len(self.steps):
            return
        for row in self.current_step().query(SettingRow):
            row.set_value(getattr(self.original, row.key), preview=row.key == "theme")
        if self.index == 0:
            self.query_one("#customize-connection", Select).value = ""
        self.advance()

    @on(Button.Pressed, "#customize-next")
    def advance(self) -> None:
        if self.saving:
            return
        error = self.query_one("#customize-error", Label)
        error.update("")
        try:
            if self.index == len(self.steps):
                self.save()
                return
            for row in self.current_step().query(SettingRow):
                row.value()
            if self.index + 1 == len(self.steps):
                values = self.values()
                replace(self.original, **values).validate()
                self.review(values)
        except ValueError as exc:
            error.update(terminal_text(str(exc)))
            return
        self.index += 1
        self.show_step()

    def review(self, values: dict[str, str | int | bool]) -> None:
        def label(key: str, value: str | int | bool) -> str:
            if key == "theme":
                return theme_label(str(value), self.burrow.system_theme)
            return SETTINGS[key].display(value)

        method = str(self.query_one("#customize-connection", Select).value)
        summary = [f"Connection setup  {CONNECTION_NAMES.get(method, 'Decide later')}", ""]
        for key, value in values.items():
            before = getattr(self.original, key)
            shown = label(key, value)
            if before != value:
                shown = f"{label(key, before)} → {shown}"
            summary.append(f"{SETTINGS[key].label}  {shown}")
        self.query_one("#customize-summary", Label).update(
            terminal_text("\n".join(summary), multiline=True)
        )

    @work
    async def save(self) -> None:
        if self.saving:
            return
        self.saving = True
        self.query_one("#customize-next", Button).disabled = True
        try:
            config = replace(self.burrow.settings, setup_complete=True, **self.values())
            await self.burrow.apply_preferences(config)
        except Exception as exc:
            message = str(exc) if isinstance(exc, ValueError) else self.burrow.error_text(exc)
            self.query_one("#customize-error", Label).update(terminal_text(message))
        else:
            self.saved = True
            self.burrow.settings_view.sync_preferences()
            self.dismiss(str(self.query_one("#customize-connection", Select).value) or "skip")
        finally:
            self.saving = False
            self.query_one("#customize-next", Button).disabled = False

    def on_descendant_focus(self, event: events.DescendantFocus) -> None:
        for parent in event.widget.ancestors:
            if isinstance(parent, SettingRow):
                self.query_one("#customize-help", Label).update(parent.spec.description)
                break

    def action_cancel(self) -> None:
        if not self.saving:
            self.dismiss()

    def on_unmount(self) -> None:
        if not self.saved and self.preview_before:
            self.burrow.set_theme_choice(self.preview_before)
