from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, cast

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Switch

from burrow.broker.client import BrokerError
from burrow.broker.local_broker import LocalBrokerSpec, lifecycle, prepare_broker, wait_ready
from burrow.core.models import terminal_text
from burrow.ui.widgets import ActivityLabel

if TYPE_CHECKING:
    from burrow.app import BurrowApp


class LocalBrokerScreen(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(self, name: str = "") -> None:
        super().__init__()
        self.initial_name = name
        self.busy = False

    @property
    def burrow(self) -> BurrowApp:
        return cast("BurrowApp", self.app)

    def compose(self) -> ComposeResult:
        defaults = LocalBrokerSpec()
        with Vertical(id="local-broker-dialog", classes="dialog tool-dialog"):
            yield Label("Local RabbitMQ with Docker", classes="dialog-title")
            with VerticalScroll():
                yield Label("Management and Streams · localhost ports · persistent volume")
                yield Label("Container and profile name")
                yield Input(self.initial_name or defaults.name, id="local-name")
                yield Label("Docker image")
                yield Input(defaults.image, id="local-image")
                with Horizontal(id="local-ports"):
                    for key, title in (
                        ("amqp", "AMQP port"),
                        ("management", "Management port"),
                        ("stream", "Stream port"),
                    ):
                        with Vertical():
                            yield Label(title)
                            yield Input(
                                str(getattr(defaults, key)), type="integer", id=f"local-{key}"
                            )
                yield Label("Username")
                yield Input(defaults.user, id="local-user")
                yield Label("Password (blank generates one)")
                yield Input(password=True, id="local-password")
                yield Label("Virtual host")
                yield Input(defaults.vhost, id="local-vhost")
                with Horizontal(classes="switch-row"):
                    yield Label("Use the new profile on launch")
                    yield Switch(id="local-default")
                if existing := sorted(
                    name
                    for name, profile in self.burrow.settings.profiles.items()
                    if profile.docker_container == name
                ):
                    yield Label(
                        terminal_text(f"Saved Docker brokers · {', '.join(existing)}"), markup=False
                    )
            yield ActivityLabel("", id="local-broker-status", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Create and connect", id="local-create", variant="primary")
                yield Button("Connect", id="local-connect")
                yield Button("Status", id="local-status")
                yield Button("Credentials", id="local-credentials")
            with Horizontal(classes="tool-actions"):
                yield Button("Start", id="local-start")
                yield Button("Stop", id="local-stop")
                yield Button("Restart", id="local-restart")
                yield Button("Close", id="local-close")

    def input_value(self, name: str) -> str:
        return self.query_one(f"#local-{name}", Input).value

    def show_status(self, message: str, *, working: bool = False) -> None:
        self.query_one("#local-credentials", Button).label = "Credentials"
        status = self.query_one("#local-broker-status", ActivityLabel)
        if working:
            status.show_activity(terminal_text(message))
        else:
            status.update(terminal_text(message))

    @on(
        Button.Pressed,
        "#local-create, #local-connect, #local-status, #local-start, #local-stop, #local-restart",
    )
    def choose(self, event: Button.Pressed) -> None:
        if not self.busy and event.button.id is not None:
            self.manage(event.button.id.removeprefix("local-"))

    @work
    async def manage(self, action: str) -> None:
        app = self.burrow
        if self.busy or app.settings_view.busy or (action != "status" and app.work_in_progress()):
            self.show_status("Finish the current capture, export or connection first.")
            return
        name = self.input_value("name").strip()
        config = app.settings
        profile = config.profiles.get(name)
        self.busy = True
        app.settings_view.busy = True
        for button in self.query(Button):
            button.disabled = True
        saved = False
        self.show_status("Checking Docker…", working=True)
        try:
            if action == "create":
                if profile is not None:
                    raise BrokerError(
                        "A saved profile already uses that name. Choose another name."
                    )
                spec = LocalBrokerSpec(
                    name=name,
                    image=self.input_value("image").strip(),
                    amqp=int(self.input_value("amqp")),
                    management=int(self.input_value("management")),
                    stream=int(self.input_value("stream")),
                    user=self.input_value("user").strip(),
                    password=self.input_value("password"),
                    vhost=self.input_value("vhost"),
                )
                async with prepare_broker(
                    spec, lambda message: self.show_status(message, working=True)
                ) as profile:
                    current = app.settings
                    await app.save_settings(
                        replace(
                            current,
                            profiles={**current.profiles, profile.name: profile},
                            profile=profile.name
                            if self.query_one("#local-default", Switch).value
                            else current.profile,
                            setup_complete=True,
                        )
                    )
                saved = True
                app.settings_view.select_saved_profile(profile)
                self.query_one("#local-password", Input).value = ""
                self.show_status("Starting RabbitMQ with Management and Streams…", working=True)
                await lifecycle(name, "start")
            elif action == "connect":
                if profile is None or profile.docker_container != name:
                    raise BrokerError(
                        "Create a local broker with Burrow before using this connection."
                    )
                if (await lifecycle(name, "status")).state != "running":
                    raise BrokerError("Start the Docker broker before connecting.")
            else:
                state = await lifecycle(name, action)
                if action in {"start", "restart"} and profile and profile.docker_container == name:
                    self.show_status("Waiting for RabbitMQ Management…", working=True)
                    await wait_ready(profile)
                stream = f" · Streams on 127.0.0.1:{state.stream_port}" if state.stream_port else ""
                self.show_status(f"{name} · {state.state}{stream}")
                return
            if profile is not None:
                self.show_status("Waiting for RabbitMQ Management…", working=True)
                broker = await wait_ready(profile)
                await app.use_connection(broker, None)
                app.first_run = False
                self.show_status(f"Connected · {name}")
        except (BrokerError, OSError, ValueError) as exc:
            message = (
                str(exc)
                if not isinstance(exc, OSError)
                else "Could not read or save the local broker profile."
            )
            self.show_status(f"Profile saved. {message}" if saved else message)
        finally:
            self.busy = False
            app.settings_view.busy = False
            for button in self.query(Button):
                button.disabled = False

    @on(Button.Pressed, "#local-credentials")
    def reveal_credentials(self) -> None:
        button = self.query_one("#local-credentials", Button)
        if str(button.label) == "Hide credentials":
            self.show_status("")
            button.label = "Credentials"
            return
        name = self.input_value("name").strip()
        profile = self.burrow.settings.profiles.get(name)
        if profile is None or profile.docker_container != name:
            self.show_status("No saved Docker broker credentials match that name.")
            return
        self.query_one("#local-broker-status", ActivityLabel).update(
            terminal_text(f"User  {profile.user}\nPassword  {profile.password}", multiline=True)
        )
        button.label = "Hide credentials"

    @on(Input.Changed, "#local-name")
    def hide_credentials(self) -> None:
        button = self.query_one("#local-credentials", Button)
        if str(button.label) == "Hide credentials":
            self.show_status("")
            button.label = "Credentials"

    @on(Button.Pressed, "#local-close")
    def action_close(self) -> None:
        if not self.busy:
            self.dismiss()
