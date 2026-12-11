from __future__ import annotations

import asyncio
import json
from pathlib import Path

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static

from .broker import Broker, BrokerError, DemoBroker
from .config import write_private
from .models import Source, terminal_text
from .routing import compare_file, load_snapshot, policy_report, trace


class RouteScreen(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(self, broker: Broker | DemoBroker, source: Source, output: str) -> None:
        super().__init__()
        self.broker = broker
        self.source = source
        self.output = output
        self.data: dict | None = None

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label("Routing and policies", classes="dialog-title")
            yield Label("Exchange (blank for default)")
            yield Input(
                self.source.name if self.source.kind == "Exchange" else "", id="route-exchange"
            )
            yield Input(
                self.source.name if self.source.kind == "Queue" else "",
                placeholder="Routing key",
                id="route-key",
            )
            yield Input("{}", placeholder="Message headers (JSON)", id="route-headers")
            with VerticalScroll():
                yield Static("Reading the current virtual host…", id="route-details", markup=False)
            yield Input(str(Path(self.output) / "topology.json"), id="route-path")
            with Horizontal(classes="tool-actions"):
                yield Button("Trace", id="route-trace", variant="primary")
                yield Button("Save snapshot", id="route-save")
                yield Button("Compare file", id="route-compare")
                yield Button("Close", id="route-close")

    def on_mount(self) -> None:
        self.refresh_snapshot()

    @work(exclusive=True, group="routing-snapshot")
    async def refresh_snapshot(self) -> None:
        try:
            self.data = await load_snapshot(self.broker)
        except (BrokerError, ValueError, KeyError, TypeError) as exc:
            self.show_lines([str(exc)])
        else:
            self.show_lines(
                policy_report(self.data, self.source.kind, self.source.name)
                or ["Enter a routing key and trace."]
            )

    def show_lines(self, lines: list[str]) -> None:
        self.query_one("#route-details", Static).update(
            terminal_text("\n".join(lines), multiline=True)
        )

    @on(Button.Pressed, "#route-trace")
    def show_route(self) -> None:
        if self.data is None:
            return
        try:
            headers = json.loads(self.query_one("#route-headers", Input).value)
            if not isinstance(headers, dict):
                raise ValueError("Headers must be a JSON object.")
            destinations, notes = trace(
                self.data,
                self.query_one("#route-exchange", Input).value,
                self.query_one("#route-key", Input).value,
                headers,
            )
        except (ValueError, KeyError, TypeError) as exc:
            self.show_lines([str(exc)])
            return
        self.show_lines(
            [
                "Expected destinations from this snapshot",
                *(destinations or ["No matching visible queues"]),
                *notes,
                "",
                *policy_report(self.data, self.source.kind, self.source.name),
            ]
        )

    @on(Button.Pressed, "#route-compare, #route-save")
    @work
    async def snapshot_file(self, event: Button.Pressed) -> None:
        if self.data is None:
            return
        path = Path(self.query_one("#route-path", Input).value).expanduser()
        try:
            if event.button.id == "route-save":
                await asyncio.to_thread(write_private, path, self.data, exclusive=True)
                self.show_lines([f"Saved topology to {path}"])
            else:
                self.show_lines(await asyncio.to_thread(compare_file, self.data, path))
        except FileExistsError:
            self.show_lines(["Choose a new filename to save the snapshot."])
        except (ValueError, OSError, TypeError, KeyError) as exc:
            self.show_lines([str(exc)])

    @on(Button.Pressed, "#route-close")
    def action_close(self) -> None:
        self.dismiss()
