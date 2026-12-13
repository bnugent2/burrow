from __future__ import annotations

import asyncio
import json
from pathlib import Path

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static

from burrow.broker.client import Broker, BrokerError, DemoBroker
from burrow.core.config import write_private
from burrow.core.file_paths import PathRequest
from burrow.core.models import Source, terminal_text
from burrow.routing.core import compare_file, dry_run, load_snapshot, policy_report
from burrow.ui.file_picker import FilePicker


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
            yield Label("Route dry run", classes="dialog-title")
            with Horizontal(classes="tool-actions"):
                yield Input(self.broker.vhost, placeholder="Virtual host", id="route-vhost")
                yield Input(
                    self.source.name if self.source.kind == "Exchange" else "",
                    placeholder="Exchange (blank for default)",
                    id="route-exchange",
                )
            with Horizontal(classes="tool-actions"):
                yield Input(
                    self.source.name if self.source.kind == "Queue" else "",
                    placeholder="Routing key",
                    id="route-key",
                )
                yield Input(placeholder="Message headers (JSON)", id="route-headers")
            with VerticalScroll():
                yield Static("Reading the current virtual host…", id="route-details", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button("Dry run", id="route-trace", variant="primary")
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
                or ["Enter routing inputs and run a preview. Broker inspection is read-only."]
            )

    def show_lines(self, lines: list[str]) -> None:
        self.query_one("#route-details", Static).update(
            terminal_text("\n".join(lines), multiline=True)
        )

    @on(Button.Pressed, "#route-trace")
    @work(exclusive=True, group="routing-snapshot")
    async def show_route(self) -> None:
        try:
            headers = json.loads(self.query_one("#route-headers", Input).value or "{}")
            if not isinstance(headers, dict):
                raise ValueError("Headers must be a JSON object.")
            vhost = self.query_one("#route-vhost", Input).value
            exchange = self.query_one("#route-exchange", Input).value
            key = self.query_one("#route-key", Input).value
            self.show_lines(["Reading routing data…"])
            data = await load_snapshot(self.broker, vhost)
            self.data = data
            result = await asyncio.to_thread(dry_run, data, exchange, key, headers)
            details = await asyncio.to_thread(
                policy_report, data, self.source.kind, self.source.name
            )
        except (BrokerError, ValueError, KeyError, TypeError) as exc:
            self.show_lines([str(exc)])
            return
        self.show_lines(
            [
                f"Expected destinations in {vhost}",
                *(result.destinations or ["No matching visible queues"]),
                *result.notes,
                "",
                *(
                    f"{'Matched' if binding.matched else 'Skipped'} · "
                    f"{binding.exchange or '(default)'} → {binding.kind} "
                    f"{binding.destination} [{binding.pattern or '(empty key)'}]\n"
                    f"  {binding.reason}"
                    for binding in result.bindings
                ),
                "",
                *details,
            ]
        )

    @on(Button.Pressed, "#route-compare, #route-save")
    @work
    async def snapshot_file(self, event: Button.Pressed) -> None:
        if self.data is None or self.data["vhost"] != self.query_one("#route-vhost", Input).value:
            self.show_lines(["Run the preview to load this virtual host first."])
            return
        saving = event.button.id == "route-save"
        path = await self.app.push_screen_wait(
            FilePicker(
                PathRequest(
                    "Save topology snapshot" if saving else "Open topology snapshot",
                    "save" if saving else "open",
                    Path(self.output) / "topology.json" if saving else self.output,
                    new_folder=saving,
                )
            )
        )
        if path is None:
            return
        try:
            if saving:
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
