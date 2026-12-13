from __future__ import annotations

import json
from dataclasses import replace
from typing import cast

from rich.console import Group
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Label, Static

from burrow.broker.client import Broker, BrokerError
from burrow.core.models import Source, terminal_text
from burrow.dead_letters.view import DeadLetterScreen
from burrow.live_topology.ui.view import LiveMap
from burrow.publish.delivery_stream import topology_dataset
from burrow.publish.publishing import PublishScreen
from burrow.routing.view import RouteScreen
from burrow.ui.message_tools import SourceTools
from burrow.ui.widgets import ActivityLabel, OffsetForm, Question, QueueForm, TapForm


class TopologyView(Vertical):
    def __init__(
        self,
        *,
        scenario: str = "fanout",
        ascii_only: bool = False,
        no_motion: bool = False,
        hud: bool = False,
    ) -> None:
        super().__init__(id="topology")
        self.map = LiveMap(scenario, ascii_only=ascii_only, no_motion=no_motion, hud=hud)
        self.map_mode = False
        self.sources: list[Source] = []
        self.selected: Source | None = None
        self.datasets_only = False
        self.audit_taps: list[Source] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="topology-browser"):
            yield from self.compose_browser()
        yield self.map

    @on(Button.Pressed, "#topology-open-map, #map-source-browser")
    def toggle_map(self) -> None:
        self.set_map(not self.map_mode)

    def set_map(self, enabled: bool) -> None:
        self.map_mode = enabled
        self.query_one("#topology-browser").display = not enabled
        self.map.display = enabled
        self.focus_current()

    def focus_current(self) -> None:
        if self.map_mode:
            app = self.rabbit_app
            if not self.map.opened or self.map.broker is not app.broker:
                settings = app.settings
                self.map.open(
                    app.broker,
                    reduced=settings.reduced_motion,
                    rate=settings.topology_rate_interval,
                    structure=settings.topology_structure_interval,
                    depth=settings.topology_depth_limit,
                    unacked=settings.topology_unacked_limit,
                )
            else:
                self.map.focus_view()
        else:
            self.map.close()
            if not self.sources and self.rabbit_app.topology_on_launch:
                self.refresh_topology()
            table = self.query_one("#sources")
            (table if table.display else self.query_one("#topology-search")).focus(
                scroll_visible=False
            )

    def compose_browser(self) -> ComposeResult:
        with Horizontal(classes="view-heading"):
            yield Label("Broker topology", classes="view-title")
            yield Label("MANAGEMENT API", id="topology-state", classes="badge")
            yield Button("Dead letters", id="topology-dead-letters")
            yield Button("Live map", id="topology-open-map")
        with Horizontal(classes="toolbar"):
            yield Input(placeholder="Filter exchanges and queues", id="topology-search")
            yield Button("Show all", id="topology-datasets")
            yield Button("Refresh", id="refresh")
            yield Button("New queue", id="new-queue", variant="primary")
        with Horizontal(classes="split"):
            with Vertical(classes="pane"):
                yield Label("EXCHANGES & QUEUES", classes="section")
                yield DataTable(cursor_type="row", id="sources")
                yield Static(
                    "○  No matching sources", id="no-sources", classes="empty", markup=False
                )
            with Vertical(classes="pane"):
                yield Label("BINDINGS", classes="section")
                with VerticalScroll(classes="detail-scroll"):
                    yield Static(
                        "Select an exchange or queue.",
                        id="bindings",
                        classes="detail",
                        markup=False,
                    )
                with Horizontal(classes="pane-actions"):
                    yield Button(
                        "Open stream", id="source-stream", variant="primary", disabled=True
                    )
                    yield Button("Tools", id="source-tools", disabled=True)
        yield ActivityLabel("", id="topology-summary", classes="summary", markup=False)

    @property
    def rabbit_app(self):
        from burrow.app import BurrowApp

        return cast(BurrowApp, self.app)

    def on_mount(self) -> None:
        self.map.display = False
        self.query_one(DataTable).add_columns("Name", "Kind", "Type")
        self.apply_profile()
        self.query_one("#no-sources").display = False
        if self.rabbit_app.first_run:
            self.rabbit_app.home.update_broker("No connection selected")
        elif not self.rabbit_app.topology_on_launch:
            self.refresh_topology()

    def apply_profile(self) -> None:
        self.datasets_only = self.rabbit_app.broker.delivery_stream
        self.query_one("#new-queue", Button).disabled = self.rabbit_app.broker.read_only
        button = self.query_one("#topology-datasets", Button)
        button.display = self.datasets_only
        button.label = "Show all"

    @on(Button.Pressed, "#topology-datasets")
    def toggle_datasets(self) -> None:
        self.datasets_only = not self.datasets_only
        self.query_one("#topology-datasets", Button).label = (
            "Show all" if self.datasets_only else "Datasets"
        )
        self.render_sources()

    @on(Button.Pressed, "#refresh")
    @work(exclusive=True, group="topology-list")
    async def refresh_topology(self) -> None:
        summary = self.query_one("#topology-summary", ActivityLabel)
        state = self.query_one("#topology-state", Label)
        summary.show_activity("Loading broker topology…")
        state.update("LOADING")
        self.rabbit_app.home.update_broker("Checking broker…", checking=True)
        state.remove_class("error")
        self.query_one(DataTable).loading = True
        try:
            self.sources = await self.rabbit_app.broker.topology()
            self.render_sources(reload_bindings=True)
            state.update("CONNECTED")
            exchanges = sum(source.kind == "Exchange" for source in self.sources)
            queues = sum(source.kind == "Queue" for source in self.sources)
            streams = len(self.sources) - exchanges - queues
            self.rabbit_app.home.update_broker(
                "●  Management API online",
                "  ·  ".join(
                    f"{count:,} {kind}{'' if count == 1 else 's'}"
                    for count, kind in (
                        (exchanges, "exchange"),
                        (queues, "queue"),
                        (streams, "stream"),
                    )
                ),
            )
            if self.query_one(DataTable).row_count and self.app.focused is self.app.query_one(
                "#nav-topology"
            ):
                self.query_one(DataTable).focus(scroll_visible=False)
        except Exception as exc:
            state.update("UNAVAILABLE")
            self.rabbit_app.home.update_broker("Broker unavailable", "Open Topology to retry.")
            state.add_class("error")
            summary.update(self.rabbit_app.error_text(exc) + "  Press Refresh to retry.")
        finally:
            self.query_one(DataTable).loading = False

    @on(Input.Changed, "#topology-search")
    def filter_sources(self) -> None:
        self.render_sources()

    def render_sources(self, *, reload_bindings: bool = False) -> None:
        query = self.query_one("#topology-search", Input).value.casefold().strip()
        table = self.query_one(DataTable)
        table.clear()
        preferred = 0
        indexed = list(enumerate(self.sources))
        if self.datasets_only:
            indexed = sorted(
                ((index, source) for index, source in indexed if topology_dataset(source.name)),
                key=lambda item: topology_dataset(item[1].name) or ("", ""),
            )
        for index, source in indexed:
            dataset = topology_dataset(source.name) if self.datasets_only else None
            heading = " / ".join(part for part in dataset if part) if dataset else source.name
            if (
                query
                not in f"{source.name} {heading} {source.kind} {source.exchange_type}".casefold()
            ):
                continue
            if source == self.selected:
                preferred = table.row_count
            table.add_row(
                terminal_text(heading) or "(default)",
                source.kind,
                source.exchange_type,
                key=str(index),
            )
        self.query_one("#no-sources").display = not table.row_count
        table.display = bool(table.row_count)
        table.move_cursor(row=preferred, animate=False)
        self.query_one("#topology-summary", Label).update(
            f"{table.row_count:,} of {len(self.sources):,} sources  ·  Enter opens the selected source"
        )
        if not table.row_count:
            self.selected = None
            self.query_one("#source-stream", Button).disabled = True
            self.query_one("#source-tools", Button).disabled = True
            self.query_one("#bindings", Static).update("Select an exchange or queue.")
        else:
            previous = self.selected
            self.select_source_row(
                int(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value or 0)
            )
            if reload_bindings and self.selected is not None and self.selected == previous:
                self.load_bindings(self.selected)

    @on(DataTable.RowHighlighted, "#sources")
    def select_source(self, event: DataTable.RowHighlighted) -> None:
        key = event.row_key.value
        table = self.query_one(DataTable)
        if key is None or not table.row_count or event.cursor_row != table.cursor_row:
            return
        if key != table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value:
            return
        self.select_source_row(int(key))

    def tap_for_queue(self, source: Source) -> Source | None:
        dataset = topology_dataset(source.name)
        if dataset is None or dataset == ("audit", "auditlog"):
            return None
        namespace, name = dataset
        return next(
            (
                replace(exchange, routing_key=f"{namespace}.{name}.#")
                for exchange in self.sources
                if exchange.kind == "Exchange"
                and exchange.exchange_type == "topic"
                and exchange.name == f"x.deliverystream.{namespace}"
            ),
            None,
        )

    def select_source_row(self, index: int) -> None:
        source = self.sources[index]
        if source != self.selected:
            self.selected = source
            self.audit_taps.clear()
            self.load_bindings(source)
        button = self.query_one("#source-stream", Button)
        button.disabled = False
        button.label = {
            "Exchange": "Tap exchange",
            "Queue": "Consume queue",
            "Stream": "Read stream",
        }[source.kind]
        if (
            self.rabbit_app.broker.delivery_stream
            and source.kind == "Queue"
            and topology_dataset(source.name)
        ):
            button.label = "Tap dataset"
            button.disabled = self.tap_for_queue(source) is None and len(self.audit_taps) != 1

        if self.rabbit_app.broker.read_only and source.kind != "Stream":
            button.disabled = True
        self.query_one("#source-tools", Button).disabled = False

    @on(Button.Pressed, "#topology-dead-letters")
    def open_dead_letters(self) -> None:
        self.app.push_screen(DeadLetterScreen(self.rabbit_app.broker))

    @on(Button.Pressed, "#source-tools")
    def open_tools(self) -> None:
        source = self.selected
        if source is None:
            return
        app = self.rabbit_app
        broker = app.broker
        writable = not broker.read_only
        ingests = broker.delivery_stream and topology_dataset(source.name) is not None

        def choose(result: tuple[str, int] | None) -> None:
            if result is None or app.broker is not broker:
                return
            action, limit = result
            if action == "diagnose":
                app.push_screen(RouteScreen(broker, source, app.settings.output))
            elif action == "dead-letters":
                app.push_screen(DeadLetterScreen(broker, source.name))
            elif action == "watch":
                app.push_screen(
                    Question(
                        "Watch queue bindings?",
                        "Burrow will bind a temporary queue to named exchanges. Direct publishes through the default exchange are not visible.",
                        "Start watch",
                    ),
                    lambda accepted: (
                        app.stream.open_source(replace(source, kind="Watch"))
                        if accepted and app.broker is broker
                        else None
                    ),
                )
            elif action == "publish" and isinstance(broker, Broker):
                exchange = source.name if source.kind == "Exchange" else ""
                app.push_screen(PublishScreen(broker, exchange, "" if exchange else source.name))
            elif action == "snapshot" and isinstance(broker, Broker):
                app.push_screen(
                    Question(
                        "Snapshot production queue and requeue?"
                        if broker.production_risk
                        else "Snapshot and requeue?",
                        f"Read up to {limit} messages from {terminal_text(source.name)}. Requeue can change order and delivery counts.",
                        "Read snapshot",
                    ),
                    lambda accepted: (
                        self.snapshot_queue(broker, source, limit) if accepted else None
                    ),
                )

        app.push_screen(
            SourceTools(
                source,
                writable=writable,
                can_publish=writable and isinstance(broker, Broker),
                can_snapshot=writable and isinstance(broker, Broker) and not ingests,
            ),
            choose,
        )

    @work(exclusive=True, group="queue-snapshot")
    async def snapshot_queue(self, broker: Broker, source: Source, limit: int) -> None:
        app = self.rabbit_app
        if app.broker is not broker or app.work_in_progress():
            self.notify("Finish the active capture or export before taking a snapshot.")
            return
        try:
            deliveries = await broker.snapshot(source, limit)
        except BrokerError as exc:
            self.notify(str(exc), title="Queue snapshot", severity="error")
        else:
            if app.broker is broker and not app.work_in_progress():
                app.stream.show_snapshot(source, deliveries)

    @work(exclusive=True, group="topology-bindings")
    async def load_bindings(self, source: Source) -> None:
        details = self.query_one("#bindings", Static)
        details.update("Loading bindings…")
        try:
            bindings = await self.rabbit_app.broker.bindings(source)
            if source != self.selected:
                return
            if (
                self.rabbit_app.broker.delivery_stream
                and source.kind == "Queue"
                and topology_dataset(source.name) == ("audit", "auditlog")
            ):
                self.audit_taps = [
                    replace(exchange, routing_key=binding.routing_key)
                    for binding in bindings
                    for exchange in self.sources
                    if exchange.kind == "Exchange"
                    and exchange.exchange_type in {"topic", "direct"}
                    and exchange.name == binding.destination
                ]
                if len(self.audit_taps) == 1 and not self.rabbit_app.broker.read_only:
                    self.query_one("#source-stream", Button).disabled = False
            lines: list[Text] = [Text(terminal_text(source.label), style="bold")]
            if len(self.audit_taps) > 1:
                lines.append(
                    Text("Multiple exchange bindings. Select one in topology to inspect it.")
                )
            if source.kind == "Queue" and source.ready is not None:
                lines.append(
                    Text(
                        f"{source.ready:,} ready  ·  {source.consumers or 0:,} consumers",
                        style="dim",
                    )
                )
            if not bindings:
                lines.append(Text("\n○  No bindings found", style="dim"))
            for binding in bindings:
                name = terminal_text(binding.destination) or "(default)"
                lines.append(Text(f"\n↳  {name}", style="bold"))
                lines.append(
                    Text(
                        f"   {binding.kind}  ·  key {terminal_text(binding.routing_key) or '〈empty〉'}"
                    )
                )
                if binding.arguments:
                    lines.append(Text("   " + json.dumps(binding.arguments, ensure_ascii=True)))
            details.update(Group(*lines))
            self.query_one(".detail-scroll").scroll_home(animate=False)
        except Exception as exc:
            if source == self.selected:
                details.update(self.rabbit_app.error_text(exc))

    @on(DataTable.RowSelected, "#sources")
    @on(Button.Pressed, "#source-stream")
    def open_stream(self) -> None:
        source = self.selected
        if source is None:
            return
        app = self.rabbit_app
        if app.broker.read_only and source.kind != "Stream":
            app.notify("This connection profile is read-only.", severity="warning")
            return
        if source.kind == "Queue":
            if app.broker.delivery_stream and topology_dataset(source.name):
                tap = self.tap_for_queue(source) or (
                    self.audit_taps[0] if len(self.audit_taps) == 1 else None
                )
                if tap is None:
                    app.notify("Use the originating exchange or a native stream for inspection.")
                else:
                    app.push_screen(
                        TapForm(tap),
                        lambda result: app.stream.open_source(result) if result else None,
                    )
                return
            app.push_screen(
                Question(
                    "Consume production queue?" if app.broker.production_risk else "Consume queue?",
                    f"Messages acknowledged from {terminal_text(source.name)} will be removed "
                    "from that queue. This consumer also competes with other consumers.",
                    "Start consuming",
                ),
                lambda confirmed: app.stream.open_source(source) if confirmed else None,
            )
        elif source.kind == "Stream":
            app.push_screen(
                OffsetForm(source),
                lambda result: app.stream.open_source(result) if result else None,
            )
        elif not source.name or source.exchange_type not in {"direct", "topic", "fanout"}:
            app.notify(
                "Use a direct, topic or fanout exchange, or select a queue.", severity="warning"
            )
        elif source.exchange_type == "fanout":
            app.stream.open_source(source)
        else:
            dataset = topology_dataset(source.name)
            if app.broker.delivery_stream and dataset and source.exchange_type == "topic":
                source = replace(source, routing_key=f"{dataset[0]}.#")
            app.push_screen(
                TapForm(source), lambda result: app.stream.open_source(result) if result else None
            )

    @on(Button.Pressed, "#new-queue")
    def new_queue(self) -> None:
        if self.rabbit_app.broker.read_only:
            return
        self.app.push_screen(
            QueueForm(), lambda result: self.create_queue(*result) if result else None
        )

    @work
    async def create_queue(self, name: str, durable: bool) -> None:
        button = self.query_one("#new-queue", Button)
        button.disabled = True
        try:
            await self.rabbit_app.broker.create_queue(name, durable)
            self.app.notify(f"Queue declared · {terminal_text(name)}")
            self.refresh_topology()
        except Exception as exc:
            self.app.notify(
                self.rabbit_app.error_text(exc), title="Queue declaration", severity="error"
            )
        finally:
            button.disabled = self.rabbit_app.broker.read_only
