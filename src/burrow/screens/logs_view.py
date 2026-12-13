from __future__ import annotations

from collections import deque
from contextlib import aclosing
from typing import TYPE_CHECKING, cast

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, Label, RichLog, Select
from textual.worker import Worker

from burrow.broker.broker_logs import docker_log_command, kubernetes_log_command, stream_logs
from burrow.broker.client import Broker, BrokerError, DemoBroker
from burrow.broker.kube import rabbitmq_pods
from burrow.core.models import terminal_text

if TYPE_CHECKING:
    from burrow.app import BurrowApp


class BrokerLogs(Vertical):
    def __init__(self) -> None:
        super().__init__(id="broker-logs")
        self.lines: deque[str] = deque(maxlen=1000)
        self.active: Worker | None = None
        self.source_broker: Broker | DemoBroker | None = None

    @property
    def burrow(self) -> BurrowApp:
        return cast("BurrowApp", self.app)

    def compose(self) -> ComposeResult:
        with Horizontal(classes="toolbar"):
            yield Select([], prompt="Broker log source", id="logs-source")
            yield Button("Sources", id="logs-sources")
            yield Button("Last 200", id="logs-recent")
            yield Button("Follow", id="logs-follow", variant="primary")
            yield Button("Previous", id="logs-previous", disabled=True)
            yield Button("Stop", id="logs-stop")
        yield Input(placeholder="Filter buffered log lines", id="logs-filter")
        yield RichLog(id="logs-output", max_lines=1000, wrap=True, markup=False, highlight=False)
        yield Label("Select a log source.", id="logs-status", markup=False)

    def state(self, message: str) -> None:
        self.query_one("#logs-status", Label).update(message)

    def open(self) -> None:
        if self.source_broker is not self.burrow.broker:
            self.discover()

    def reset(self) -> None:
        self.stop()
        self.workers.cancel_group(self, "log-sources")
        self.source_broker = None
        self.lines.clear()
        self.query_one(RichLog).clear()
        self.query_one(Select).set_options([])
        self.state("Select a log source.")

    @on(Button.Pressed, "#logs-sources")
    @work(exclusive=True, group="log-sources")
    async def discover(self) -> None:
        self.stop()
        broker, tunnel = self.burrow.broker, self.burrow.tunnel
        self.source_broker = None
        profile = tunnel.profile if tunnel else None
        self.query_one("#logs-previous", Button).disabled = profile is None
        picker = self.query_one(Select)
        picker.set_options([])
        try:
            if isinstance(broker, DemoBroker):
                options = [("Simulated demo logs", "demo")]
            elif profile:
                pods, _ = await rabbitmq_pods(profile)
                options = [(terminal_text(pod.name), pod.name) for pod in pods]
            elif broker.docker_container:
                options = [(terminal_text(broker.docker_container), broker.docker_container)]
            else:
                self.state(
                    "Logs require a Kubernetes connection or a Burrow-managed Docker broker."
                )
                self.source_broker = broker
                return
        except (BrokerError, OSError, ValueError, KeyError, TypeError) as exc:
            self.state(
                str(exc) if isinstance(exc, BrokerError) else "Could not discover log sources."
            )
            return
        if self.burrow.broker is not broker:
            return
        self.source_broker = broker
        picker.set_options(options)
        if options:
            picker.value = options[0][1]
        self.state(
            "Select a source and choose Last 200 or Follow."
            if options
            else "No RabbitMQ pods found."
        )

    @on(Button.Pressed, "#logs-stop")
    def stop(self) -> None:
        if self.active is not None and not self.active.is_finished:
            self.active.cancel()
            self.state("Log stream stopped.")
        self.active = None

    @on(Button.Pressed, "#logs-recent, #logs-follow, #logs-previous")
    def start(self, event: Button.Pressed) -> None:
        source = self.query_one(Select).value
        if not isinstance(source, str) or self.source_broker is not self.burrow.broker:
            self.state("Select a source for the active broker.")
            return
        self.stop()
        self.lines.clear()
        self.query_one(RichLog).clear()
        self.active = self.load(
            source, event.button.id == "logs-follow", event.button.id == "logs-previous"
        )

    def append(self, line: str) -> None:
        line = terminal_text(line)
        self.lines.append(line)
        if self.query_one(Input).value.casefold() in line.casefold():
            self.query_one(RichLog).write(Text(line))

    @on(Input.Changed, "#logs-filter")
    def filter_logs(self) -> None:
        display = self.query_one(RichLog)
        display.clear()
        term = self.query_one(Input).value.casefold()
        for line in self.lines:
            if term in line.casefold():
                display.write(Text(line))

    @work(exclusive=True, group="broker-log-stream")
    async def load(self, source: str, follow: bool, previous: bool) -> None:
        broker, tunnel = self.burrow.broker, self.burrow.tunnel
        self.state("Following broker logs…" if follow else "Loading recent log lines…")
        try:
            if isinstance(broker, DemoBroker):
                self.append("[Simulation] RabbitMQ node started")
                self.append("[Simulation] Management listener ready; no resource alarms")
            else:
                profile = tunnel.profile if tunnel else None
                if profile:
                    command = kubernetes_log_command(
                        profile, source, follow=follow, previous=previous
                    )
                    env = None
                else:
                    command, env = await docker_log_command(broker.docker_container, follow=follow)
                async with aclosing(stream_logs(command, env)) as lines:
                    async for line in lines:
                        self.append(line)
        except (BrokerError, OSError, ValueError) as exc:
            self.state(
                str(exc)
                if isinstance(exc, (BrokerError, ValueError))
                else "Could not read broker logs."
            )
        else:
            self.state("Log stream ended." if follow else "Showing buffered log lines.")
