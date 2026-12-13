from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Switch

from burrow.core.config import Profile


class QuickConnection(ModalScreen[tuple[str, str, bool]]):
    BINDINGS = [("escape", "close", "Cancel")]

    def __init__(self, profiles: dict[str, Profile], current: str) -> None:
        super().__init__()
        self.profiles = profiles
        self.current = current if current in profiles else next(iter(sorted(profiles)))

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Switch broker or virtual host", classes="dialog-title")
            yield Select(
                [(name, name) for name in sorted(self.profiles)],
                value=self.current,
                allow_blank=False,
                id="quick-broker-profile",
            )
            yield Label("Virtual host (blank uses the profile)")
            yield Input(id="quick-vhost")
            with Horizontal(classes="switch-row"):
                yield Label("Use Kubernetes port forwards")
                yield Switch(self.has_kube(self.current), id="quick-use-kube")
            with Horizontal(classes="dialog-actions"):
                yield Button("Cancel", id="quick-broker-cancel")
                yield Button("Connect", id="quick-broker-connect", variant="primary")

    def has_kube(self, name: str) -> bool:
        profile = self.profiles[name]
        return bool(profile.context and profile.amqp_resource)

    @on(Select.Changed, "#quick-broker-profile")
    def profile_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, str):
            self.query_one("#quick-use-kube", Switch).value = self.has_kube(event.value)

    @on(Button.Pressed, "#quick-broker-connect")
    def connect(self) -> None:
        self.dismiss(
            (
                str(self.query_one(Select).value),
                self.query_one(Input).value.strip(),
                self.query_one(Switch).value,
            )
        )

    @on(Button.Pressed, "#quick-broker-cancel")
    def action_close(self) -> None:
        self.dismiss()
