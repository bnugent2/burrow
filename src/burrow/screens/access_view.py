from __future__ import annotations

import webbrowser

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Label, Select, Static

from burrow.broker.access import credentials_for, endpoints
from burrow.broker.client import BrokerError
from burrow.broker.kube import Tunnel, service_endpoints
from burrow.core.config import Profile
from burrow.core.models import terminal_text


class TunnelScreen(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Stop and close")]

    def __init__(self, profile: Profile) -> None:
        super().__init__()
        self.profile = profile
        self.tunnel = Tunnel()
        self.urls: dict[str, str] = {}

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label("Kubernetes access", classes="dialog-title")
            yield Label(
                terminal_text(f"{self.profile.context} / {self.profile.namespace}"), markup=False
            )
            yield Select(
                [("AMQP and Management", "both"), ("AMQP", "amqp"), ("Management", "management")],
                value="both",
                allow_blank=False,
                id="tunnel-mode",
            )
            with VerticalScroll():
                yield Static("Select which ports to forward.", id="tunnel-info", markup=False)
                yield Static("", id="tunnel-credentials", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Start", id="tunnel-start", variant="primary")
                yield Button("Credentials", id="tunnel-reveal", disabled=not self.profile.secret)
                yield Button("Open UI", id="tunnel-browser", disabled=True)
                yield Button("Close", id="tunnel-close")

    @on(Button.Pressed, "#tunnel-start")
    @work(exclusive=True, group="standalone-tunnel")
    async def start(self) -> None:
        button = self.query_one("#tunnel-start", Button)
        browser = self.query_one("#tunnel-browser", Button)
        info = self.query_one("#tunnel-info", Static)
        button.disabled = True
        info.update("Starting loopback forwards…")
        try:
            mode = str(self.query_one(Select).value)
            self.urls = endpoints(self.profile, await self.tunnel.open_ports(self.profile, mode))
            lines = [f"{key}  {value}" for key, value in self.urls.items()]
            info.update(terminal_text("\n".join(lines), multiline=True))
            browser.disabled = "management" not in self.urls
            self.check_endpoints(lines)
            await self.tunnel.wait()
            info.update("A forward stopped. Check the pod and choose Start to reconnect.")
        except (BrokerError, OSError, ValueError) as exc:
            info.update(terminal_text(str(exc)))
        finally:
            await self.tunnel.close()
            self.urls.clear()
            browser.disabled = True
            button.disabled = False

    @work(exclusive=True, group="standalone-endpoints")
    async def check_endpoints(self, lines: list[str]) -> None:
        current = self.urls.copy()
        resources = {
            (self.profile.management_resource or self.profile.amqp_resource)
            if key == "management"
            else self.profile.amqp_resource
            for key in self.urls
            if key in {"management", "amqp"}
        }
        for resource in sorted(resources):
            try:
                status = await service_endpoints(self.profile, resource)
                if status:
                    lines.append(status)
            except BrokerError, ValueError, KeyError, TypeError:
                lines.append(f"{resource}: endpoint readiness unavailable")
        if current and current == self.urls:
            self.query_one("#tunnel-info", Static).update(
                terminal_text("\n".join(lines), multiline=True)
            )

    @on(Button.Pressed, "#tunnel-reveal")
    @work(exclusive=True, group="standalone-credentials")
    async def reveal(self) -> None:
        button = self.query_one("#tunnel-reveal", Button)
        view = self.query_one("#tunnel-credentials", Static)
        if str(button.label) == "Hide":
            view.update("")
            button.label = "Credentials"
            return
        try:
            user, password = await credentials_for(self.profile)
            view.update(terminal_text(f"Username  {user}\nPassword  {password}", multiline=True))
            button.label = "Hide"
        except BrokerError as exc:
            view.update(terminal_text(str(exc)))

    @on(Button.Pressed, "#tunnel-browser")
    @work(thread=True, exclusive=True)
    def open_management(self) -> None:
        url = self.urls.get("management")
        if url:
            webbrowser.open(url)

    @on(Button.Pressed, "#tunnel-close")
    def action_close(self) -> None:
        self.dismiss()

    async def on_unmount(self) -> None:
        await self.tunnel.close()
