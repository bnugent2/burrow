"""The read-only map inside the Topology tab."""

import asyncio
import json
import os
from collections import defaultdict, deque
from collections.abc import Callable
from contextlib import suppress
from difflib import SequenceMatcher
from secrets import randbelow
from time import monotonic

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.timer import Timer
from textual.widgets import Button, Input, Label, Select, Static, Tree

from burrow.broker.client import Broker, DemoBroker
from burrow.core.models import terminal_text
from burrow.live_topology.api import Reader, TopologyError
from burrow.live_topology.layout import Layout, place
from burrow.live_topology.model import (
    Graph,
    Key,
    Metrics,
    RateHistory,
    aggregate,
    diff,
    edge_rates,
    interpolate,
    visible_graph,
)
from burrow.live_topology.render import Camera, Point, ease
from burrow.live_topology.simulator import Simulator
from burrow.live_topology.surface import raster
from burrow.live_topology.ui.canvas import Canvas


class LiveMap(Vertical):
    BINDINGS = [
        Binding("g", "list_view", "Graph/list"),
        Binding("slash", "search", "Find"),
        Binding("v", "vhost", "Vhost"),
        Binding("a", "active", "Active only", show=False),
        Binding("r", "reload", "Refresh", show=False),
        Binding("c", "cluster", "Cluster", show=False),
        Binding("t", "trace", "Trace", show=False),
        Binding("escape", "clear", "Clear selection", show=False),
        Binding("l", "legend", "Legend", show=False),
        Binding("m", "minimap", "Minimap", show=False),
        Binding("question_mark", "help", "Map help"),
        Binding("f12", "hud", "Frame stats", show=False),
    ]

    def __init__(
        self,
        scenario: str,
        *,
        ascii_only: bool,
        no_motion: bool,
        hud: bool,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        super().__init__(id="live-map")
        self.canvas = Canvas(self)
        self.clock = clock
        self.scenario = scenario
        self.ascii_only = ascii_only
        self.no_motion = no_motion
        self.hud = hud
        self.remote = bool(os.getenv("SSH_CONNECTION") or os.getenv("SSH_TTY"))
        self.reduce = no_motion
        self.rate_interval = 2.0
        self.structure_interval = 10.0
        self.depth_limit = 1000
        self.unacked_limit = 500
        self.opened = False
        self.demo = False
        self.broker: Broker | DemoBroker | None = None
        self.scope: str | None = "/"
        self.active_only = False
        self.list_mode = False
        self.paused = False
        self.static = False
        self.speed = 1.0
        self.trace = "both"
        self.selected: Key | None = None
        self.hovered: Key | None = None
        self.expanded: frozenset[Key] = frozenset()
        self.full = Graph({}, ())
        self.graph = self.full
        self.positions = place(self.graph)
        self.previous: Layout | None = None
        self.added: frozenset[Key] = frozenset()
        self.ghosts: tuple[Point, ...] = ()
        self.layout_at = 0.0
        self.intro_at: float | None = None
        self.camera = Camera()
        self.auto_fit = True
        self.camera_from: Camera | None = None
        self.camera_to = Camera()
        self.camera_at = 0.0
        self.metrics: dict[Key, Metrics] = {}
        self.metrics_from: dict[Key, Metrics] = {}
        self.metric_at = 0.0
        self.histories: dict[Key, list[int]] = {}
        self.timer: Timer | None = None
        self.last_frame = 0.0
        self.anim_time = 0.0
        self.frame_ms = 0.0
        self.governor = 0
        self.over = 0
        self.under = 0
        self.sampled: float | None = None
        self.error = ""
        self.epoch = 0.0
        self.refresh_at = asyncio.Event()
        self.show_minimap = False
        self.show_legend = True
        self.trace_started = float("-inf")

    def compose(self) -> ComposeResult:
        with Horizontal(id="live-map-toolbar"):
            yield Select(
                [("Active vhost", "active"), ("All accessible vhosts", "all")],
                value="active",
                allow_blank=False,
                id="live-map-scope",
            )
            yield Input(placeholder="Find a node · Enter to jump", id="live-map-find")
            yield Button("Fit", id="live-map-fit")
            yield Button("List", id="live-map-toggle")
            yield Button("Pause", id="live-map-pause")
            yield Button("Snapshot", id="live-map-snapshot")
            yield Button("Browser", id="map-source-browser")
        yield Label("", id="live-map-status", markup=False)
        with Horizontal(id="live-map-body"):
            yield self.canvas
            yield Tree("Topology", id="live-map-tree")
            with VerticalScroll(id="live-map-drawer"):
                yield Static("", id="live-map-details", markup=False)
        yield Label("", id="live-map-legend", markup=False)
        yield Label("", id="live-map-mini", markup=False)

    def on_mount(self) -> None:
        self.watch(self.app, "theme", self.theme_changed, init=False)
        self.query_one("#live-map-drawer").display = False

    def theme_changed(self) -> None:
        self.canvas.palette()
        if self.opened:
            self.draw()

    def open(
        self,
        broker: Broker | DemoBroker,
        *,
        reduced: bool,
        rate: float,
        structure: float,
        depth: int,
        unacked: int,
    ) -> None:
        self.reduce = self.no_motion or reduced or self.app.animation_level == "none"
        self.rate_interval, self.structure_interval = rate, structure
        self.depth_limit, self.unacked_limit = depth, unacked
        self.opened = True
        if broker is not self.broker:
            self.broker = broker
            self.demo = isinstance(broker, DemoBroker)
            self.scope = broker.vhost
            self.set_scopes([], "active")
            self.clear_data()
        self.epoch = self.clock()
        self.canvas.palette()
        self.resized()
        self.poll()
        self.load_scopes()
        self.focus_view()

    def set_scopes(self, hosts: list[str], selected: str) -> None:
        if self.broker is None:
            return
        scope = self.query_one("#live-map-scope", Select)
        scope.set_options(
            [
                (Text(f"Active vhost ({terminal_text(self.broker.vhost)})"), "active"),
                ("All accessible vhosts", "all"),
                *(
                    (Text(terminal_text(host)), f"vhost:{host}")
                    for host in hosts
                    if host != self.broker.vhost
                ),
            ]
        )
        scope.value = selected

    @work(exclusive=True, group="map-scopes")
    async def load_scopes(self) -> None:
        broker = self.broker
        if broker is None:
            return
        if isinstance(broker, DemoBroker):
            hosts = ["/", "delivery-lab"]
        else:
            reader = Reader(broker.management, broker.auth)
            try:
                hosts = await reader.vhosts()
            except TopologyError:
                return
            finally:
                await reader.close()
        scope = self.query_one("#live-map-scope", Select)
        if self.opened and self.broker is broker and isinstance(scope.value, str):
            self.set_scopes(hosts, scope.value)

    def clear_data(self) -> None:
        self.static = False
        self.query_one("#live-map-snapshot", Button).label = "Snapshot"
        self.query_one("#live-map-snapshot", Button).disabled = self.demo
        self.picked(None)
        self.expanded = frozenset()
        self.error = ""
        self.sampled = None
        self.full = self.graph = Graph({}, ())
        self.metrics = {}
        self.metrics_from = {}
        self.histories.clear()
        self.positions = place(self.graph)
        self.previous = None
        self.added, self.ghosts = frozenset(), ()
        self.intro_at = None
        self.camera = Camera()
        self.auto_fit = True
        self.camera_from = None
        self.hovered = None
        self.refresh_tree()

    def close(self) -> None:
        self.opened = False
        self.workers.cancel_group(self, "live-topology")
        self.workers.cancel_group(self, "map-layout")
        self.workers.cancel_group(self, "map-scopes")
        self.workers.cancel_group(self, "map-search")
        self.stop_timer()

    def focus_view(self) -> None:
        target = self.query_one("#live-map-tree") if self.use_list else self.canvas
        target.focus(scroll_visible=False)

    @property
    def compact(self) -> bool:
        return self.app.size.width < 100 or self.app.size.height < 30

    @property
    def use_list(self) -> bool:
        return self.compact or self.list_mode

    def resized(self) -> None:
        if not self.opened:
            return
        self.canvas.display = not self.use_list
        self.query_one("#live-map-tree").display = self.use_list
        self.query_one("#live-map-toggle", Button).label = "Graph" if self.use_list else "List"
        for control in ("fit", "toggle", "pause"):
            self.query_one(f"#live-map-{control}", Button).display = not self.compact
        if self.use_list:
            self.stop_timer()
        else:
            if self.auto_fit and self.positions.positions:
                self.fit(instant=True)
            else:
                self.draw()
            self.sync_timer()
        self.chrome()

    @work(exclusive=True, group="live-topology")
    async def poll(self) -> None:
        broker = self.broker
        if broker is None:
            return
        simulator = Simulator(self.scenario) if isinstance(broker, DemoBroker) else None
        reader = Reader(broker.management, broker.auth) if isinstance(broker, Broker) else None
        history = RateHistory()
        next_structure = next_rates = float("-inf")
        retries = 0
        jitter = 1 if simulator else 0.97 + randbelow(7) / 100
        try:
            while self.opened:
                now = self.clock()
                if self.refresh_at.is_set():
                    next_structure = next_rates = float("-inf")
                    self.refresh_at.clear()
                try:
                    refreshed = False
                    if now >= next_structure:
                        if simulator:
                            updated = simulator.structure(self.scope, now - self.epoch)
                        elif reader:
                            updated = await reader.structure(self.scope, definitions=self.static)
                        else:
                            return
                        refreshed = True
                        if updated != self.full:
                            self.full = updated
                            self.relayout()
                        next_structure = now + self.structure_interval * jitter
                    if not self.static and now >= next_rates:
                        if simulator:
                            samples = simulator.rates(self.full, now - self.epoch)
                        elif reader:
                            queues, exchanges = await reader.rates(self.scope)
                            samples = history.update(queues, exchanges, self.clock())
                        else:
                            return
                        self.sample(samples)
                        refreshed = True
                        next_rates = now + self.rate_interval * jitter
                    if self.static:
                        next_structure = next_rates = float("inf")
                    recovered = bool(self.error)
                    if refreshed:
                        self.sampled = self.clock()
                    self.error = ""
                    retries = 0
                    if recovered:
                        self.draw()
                    self.chrome()
                    deadline = min(next_rates, next_structure)
                    delay = min(1.0, max(0.05, deadline - self.clock()))
                except TopologyError as error:
                    self.error = str(error)
                    retries += 1
                    delay = min(30.0, 2 ** min(5, retries - 1))
                    next_structure = next_rates = float("-inf")
                    self.chrome()
                    self.draw()
                    self.sync_timer()
                with suppress(TimeoutError):
                    await asyncio.wait_for(
                        self.refresh_at.wait(), min(1.0, delay) if not retries else delay
                    )
                if retries:
                    self.chrome()
        finally:
            if reader:
                await reader.close()

    def sample(self, samples: dict[Key, Metrics]) -> None:
        self.metrics_from = self.metrics
        self.metrics = samples
        self.metric_at = self.clock()
        self.histories = {
            node: [*self.histories.get(node, [])[-59:], value.ready + value.unacked]
            for node, value in samples.items()
            if node[1] == "queue"
        }
        if self.active_only:
            self.relayout()
        else:
            self.draw()
        self.details()
        self.sync_timer()

    @work(exclusive=True, group="map-layout")
    async def relayout(self) -> None:
        full, metrics = self.full, self.metrics
        active, expanded, previous = self.active_only, self.expanded, self.positions

        def compute() -> tuple[Graph, Layout]:
            graph = visible_graph(full, metrics, active_only=active, expanded=expanded)
            return graph, place(graph, previous)

        graph, layout = await asyncio.to_thread(compute)
        if not self.opened or graph == self.graph and layout == self.positions:
            return
        first = not self.graph.nodes
        change = diff(self.graph, graph)
        self.added = change.added
        self.ghosts = tuple(self.positions.positions[key] for key in sorted(change.removed))
        self.graph = graph
        self.previous, self.positions = (None if first else self.positions), layout
        self.layout_at = self.clock()
        if self.selected not in graph.nodes:
            self.picked(None)
        self.refresh_tree()
        if first:
            self.fit(instant=True)
            if not (self.reduce or self.static or self.use_list):
                self.intro_at = self.clock()
        self.draw()
        self.sync_timer()

    def refresh_tree(self) -> None:
        tree = self.query_one(Tree)
        tree.clear()
        tree.show_root = False
        groups = {}
        selected = None
        order = {"exchange": 0, "queue": 1, "consumer": 2, "cluster": 3}
        for identity in sorted(
            self.graph.nodes, key=lambda item: (item[0], order[item[1]], item[2])
        ):
            node = self.graph.nodes[identity]
            vhost, kind, _ = identity
            if vhost not in groups:
                groups[vhost] = tree.root.add(Text(terminal_text(vhost)), expand=True)
            group = (vhost, kind)
            if group not in groups:
                groups[group] = groups[vhost].add(kind.title(), expand=True)
            label = f"{node.subtype} ({node.count})" if kind == "cluster" else node.name
            child = groups[group].add_leaf(Text(terminal_text(label)), identity)
            if identity == self.selected:
                selected = child
        tree.root.expand()
        if selected is not None:
            tree.move_cursor(selected)

    def chrome(self) -> None:
        scope = "all accessible vhosts" if self.scope is None else terminal_text(self.scope)
        backed = sum(
            value.ready >= self.depth_limit or value.unacked >= self.unacked_limit
            for key, value in self.metrics.items()
            if key[1] == "queue"
        )
        rate = sum(value.publish for key, value in self.metrics.items() if key[1] == "exchange")
        age = (
            f"{int(max(0, self.clock() - self.sampled))}s old"
            if self.sampled is not None
            else "waiting for data"
        )
        prefix = "SIMULATED" if self.demo else "READ ONLY"
        state = "Definitions snapshot" if self.static else "Live"
        if self.sampled is not None and not self.full.nodes:
            state += " · No topology resources"
        if self.compact:
            prefix = "Compact list · " + prefix
        status = self.query_one("#live-map-status", Label)
        if self.error:
            status.update(f"Reconnecting · {age} · {self.error}")
            status.tooltip = Text(self.error)
        else:
            status.update(
                f"{prefix}  ·  {scope}  ·  {rate:,.1f} exchange msg/s  ·  {backed} critical  ·  {age}  ·  {state}"
            )
            status.tooltip = None
        footer = self.query_one("#live-map-legend", Label)
        footer.display = self.show_legend or self.hud
        symbols = (
            "E Exchange  Q Queue  C Consumer"
            if self.ascii_only
            else "◆ Exchange  ■ Queue  ● Consumer"
        )
        legend = (
            f"{symbols}  ! Critical  ·  Edge traffic estimated  ·  Trace {self.trace}  ·  ? Help"
        )
        if self.active_only:
            legend += "  ·  Active only"
        if self.hud:
            fps = 15 if self.remote or self.governor else 30
            detail_level = (
                "overview"
                if self.camera.zoom < 0.65
                else "detail"
                if self.camera.zoom >= 1.15
                else "standard"
            )
            legend = (
                f"{fps if self.timer else 0} fps target  ·  {self.frame_ms:.2f} ms  ·  "
                f"{len(self.canvas.surface.emitters)} emitters  ·  "
                f"{detail_level}  ·  governor {self.governor}"
            )
        footer.update(legend)
        mini = self.query_one("#live-map-mini", Label)
        mini.display = self.show_minimap and not self.use_list
        if mini.display:
            columns, rows = 28, 3
            width, height = max(1, self.positions.width), max(1, self.positions.height)
            camera = self.camera

            def visible(col: int, row: int) -> bool:
                left, top = col * width / columns, row * height / rows
                right, bottom = left + width / columns, top + height / rows
                return (
                    right > camera.x
                    and bottom > camera.y
                    and left < camera.x + self.canvas.size.width / camera.zoom
                    and top < camera.y + self.canvas.size.height / camera.zoom
                )

            positions = {
                (min(columns - 1, x * columns // width), min(rows - 1, y * rows // height))
                for x, y in self.positions.positions.values()
            }
            lines = [
                "["
                + "".join(
                    "#"
                    if (col, row) in positions and visible(col, row)
                    else "+"
                    if (col, row) in positions
                    else "."
                    if visible(col, row)
                    else " "
                    for col in range(columns)
                )
                + "]"
                for row in range(rows)
            ]
            mini.update("\n".join(lines))

    def traces(self, start: Key | None) -> set[int]:
        if start is None:
            return set()
        result = set()
        for downstream in (False, True):
            if self.trace != "both" and downstream != (self.trace == "downstream"):
                continue
            links = defaultdict(list)
            for index, edge in enumerate(self.graph.edges):
                source, target = (
                    (edge.source, edge.target) if downstream else (edge.target, edge.source)
                )
                links[source].append((index, target))
            todo = deque([start])
            seen = {start}
            while todo:
                for index, target in links[todo.popleft()]:
                    result.add(index)
                    if target not in seen:
                        todo.append(target)
                        seen.add(target)
        return result

    def draw(self) -> None:
        if (
            not self.opened
            or self.use_list
            or not self.canvas.size.width
            or not self.canvas.size.height
        ):
            return
        now = self.clock()
        motion = not (self.reduce or self.paused or self.static)
        layout = self.positions
        transition = 1.0
        if motion and self.previous is not None:
            progress = ease((now - self.layout_at) / 0.4)
            transition = progress
            if progress >= 1:
                self.previous = None
            else:
                locations = {}
                for key, (x, y) in layout.positions.items():
                    px, py = self.previous.positions.get(key, (x, y))
                    locations[key] = (
                        round(px + (x - px) * progress),
                        round(py + (y - py) * progress),
                    )
                layout = Layout(locations, layout.back_edges, layout.width, layout.height)
        values = self.metrics
        if motion and self.metrics_from and now - self.metric_at < 0.35:
            progress = ease((now - self.metric_at) / 0.35)
            values = {
                key: interpolate(self.metrics_from.get(key, value), value, progress)
                for key, value in values.items()
            }
        traced = self.traces(self.selected or self.hovered)
        selected = self.selected
        if motion and selected and now - self.trace_started < 0.55:
            # Reveal successive hops as the trace leaves the selection.
            selected_x = layout.positions[selected][0]
            ordered = sorted(
                traced,
                key=lambda index: min(
                    abs(layout.positions[node][0] - selected_x)
                    for node in (self.graph.edges[index].source, self.graph.edges[index].target)
                ),
            )
            traced = set(ordered[: max(1, int(len(ordered) * (now - self.trace_started) / 0.55))])
        self.canvas.rebuild(
            raster(
                self.graph,
                layout,
                aggregate(self.graph, values),
                self.camera,
                (self.canvas.size.width, self.canvas.size.height),
                ascii_only=self.ascii_only,
                trace=traced,
                focus=self.selected,
                hover=self.hovered,
                histories=self.histories,
                still=not motion,
                glow=self.governor < 3,
                added=self.added,
                ghosts=self.ghosts if transition < 1 else (),
                transition=transition,
                depth_limit=self.depth_limit,
                unacked_limit=self.unacked_limit,
                stale=bool(self.error),
                reveal=(
                    ease((now - self.intro_at) / 0.9)
                    if motion and self.intro_at is not None
                    else 1.0
                ),
            )
        )

    def stop_timer(self) -> None:
        if self.timer:
            self.timer.stop()
            self.timer = None

    def sync_timer(self) -> None:
        moving = (
            self.opened and not self.use_list and not (self.reduce or self.paused or self.static)
        )
        moving = moving and bool(
            self.camera_from
            or self.previous
            or self.intro_at is not None
            or self.canvas.surface.emitters
            or any(self.canvas.surface.halos.values())
            or (self.selected and self.clock() - self.trace_started < 0.55)
        )
        if moving and not self.timer:
            self.last_frame = self.clock()
            self.timer = self.set_interval(
                1 / (15 if self.remote or self.governor else 30), self.tick
            )
        elif not moving:
            self.stop_timer()

    def tick(self) -> None:
        started = self.clock()
        self.anim_time += (started - self.last_frame) * self.speed * (0.35 if self.error else 1)
        self.last_frame = started
        cam = self.camera_from
        intro = self.intro_at
        if intro is not None and started - intro >= 0.9:
            self.intro_at = None
        tweens = (
            intro is not None
            or cam is not None
            or self.previous is not None
            or (self.metrics_from and started - self.metric_at < 0.45)
            or (self.selected and started - self.trace_started < 0.65)
        )
        if cam is not None:
            target = self.camera_to
            progress = ease((started - self.camera_at) / 0.28)
            self.camera = Camera(
                cam.x + (target.x - cam.x) * progress,
                cam.y + (target.y - cam.y) * progress,
                cam.zoom + (target.zoom - cam.zoom) * progress,
            )
            if progress >= 1:
                self.camera_from = None
        if tweens:
            self.draw()
        self.canvas.frame(
            self.anim_time,
            120 if self.remote or self.governor >= 2 else 360,
            self.ascii_only,
            pulse_at=started,
        )
        self.frame_ms = (self.clock() - started) * 1000
        self.over = self.over + 1 if self.frame_ms > 25 else 0
        self.under = self.under + 1 if self.frame_ms < 14 and not tweens else 0
        if (self.over >= 5 and self.governor < 3) or (self.under >= 120 and self.governor):
            self.governor += 1 if self.over >= 5 else -1
            self.over = self.under = 0
            self.stop_timer()
            self.draw()
        if self.show_minimap or self.hud:
            self.chrome()
        self.sync_timer()

    def move(self, target: Camera, *, instant: bool = False) -> None:
        if instant or self.reduce or self.paused or self.static:
            self.camera = target
            self.camera_from = None
            self.draw()
        else:
            self.camera_from = self.camera
            self.camera_to = target
            self.camera_at = self.clock()
            self.sync_timer()

    def fit(self, *, instant: bool = False) -> None:
        self.auto_fit = True
        zoom = min(
            1.0,
            self.canvas.size.width / max(1, self.positions.width),
            self.canvas.size.height / max(1, self.positions.height),
        )
        if zoom <= 0:
            return
        zoom = max(0.12, zoom)
        x = (self.positions.width - self.canvas.size.width / zoom) / 2
        self.move(Camera(x, 0, zoom), instant=instant)

    def zoom(self, factor: float, pivot: Point | None = None) -> None:
        self.auto_fit = False
        before = self.camera
        if pivot is None:
            pivot = (self.canvas.size.width // 2, self.canvas.size.height // 2)
            if self.selected in self.positions.positions:
                pivot = before.project(self.positions.positions[self.selected])
        zoom = min(2.2, max(0.12, before.zoom * factor))
        self.move(
            Camera(
                before.x + pivot[0] * (1 / before.zoom - 1 / zoom),
                before.y + pivot[1] * (1 / before.zoom - 1 / zoom),
                zoom,
            )
        )

    def pan(self, x: float, y: float, *, instant: bool = False) -> None:
        self.auto_fit = False
        camera = self.camera
        self.move(
            Camera(camera.x + x / camera.zoom, camera.y + y / camera.zoom, camera.zoom),
            instant=instant,
        )

    def center(self, identity: Key) -> None:
        if not self.use_list and identity in self.positions.positions:
            self.auto_fit = False
            x, y = self.positions.positions[identity]
            scale = max(0.8, self.camera.zoom)
            self.move(
                Camera(
                    x + 8 - self.canvas.size.width / (2 * scale),
                    y - self.canvas.size.height / (2 * scale),
                    scale,
                )
            )

    def hover_at(self, x: int, y: int) -> None:
        self.set_hover(self.canvas.surface.hit.get((x, y)))

    def set_hover(self, hovered: Key | None) -> None:
        if hovered == self.hovered:
            return
        self.hovered = hovered
        self.canvas.tooltip = None
        if hovered is not None and hovered in self.graph.nodes:
            value = aggregate(self.graph, self.metrics).get(hovered, Metrics())
            self.canvas.tooltip = Text(
                f"{terminal_text(self.graph.nodes[hovered].name)}\n"
                f"{value.publish:.1f} in/s · {value.deliver:.1f} out/s · {value.ready:,} ready"
            )
        self.draw()

    def picked(self, identity: Key | None) -> None:
        self.selected = identity
        self.trace_started = self.clock()
        self.query_one("#live-map-drawer").display = identity is not None
        self.details()

    def pick(self, identity: Key | None) -> None:
        self.picked(identity)
        self.draw()
        self.sync_timer()

    def details(self) -> None:
        if self.selected is None or self.selected not in self.graph.nodes:
            return
        node = self.graph.nodes[self.selected]
        values = aggregate(self.graph, self.metrics)
        value = values.get(node.key, Metrics())
        traffic = f"{value.publish:,.1f} publish/s · {value.deliver:,.1f} deliver/s"
        if node.kind == "consumer":
            rate = sum(
                rate
                for edge, rate in zip(self.graph.edges, edge_rates(self.graph, values), strict=True)
                if edge.target == node.key
            )
            traffic = f"~{rate:,.1f} estimated deliver/s"
        body = [
            terminal_text(node.name),
            f"{node.kind.title()} · {terminal_text(node.subtype)}",
            "Vhost " + terminal_text(node.key[0]),
            "",
            traffic,
            f"{value.ready:,} ready · {value.unacked:,} unacked",
            f"{value.consumers:,} consumers",
        ]
        if node.kind == "cluster":
            body.extend(("", f"{node.count:,} grouped nodes", "Press c to expand"))
        if node.durable is not None:
            body.append("Durable" if node.durable else "Transient")
        if node.arguments:
            body.extend(("", "Arguments", safe_arguments(node.arguments)))
        links = [edge for edge in self.graph.edges if node.key in (edge.source, edge.target)]
        if links:
            body.extend(("", f"Links ({len(links):,})"))
        for edge in links[:75]:
            outgoing = edge.source == node.key
            other = self.graph.nodes[edge.target if outgoing else edge.source]
            body.append(f"{'To' if outgoing else 'From'} {terminal_text(other.name)}")
            if edge.routing_key or edge.arguments:
                body.append(
                    "  " + terminal_text(edge.routing_key) + " " + safe_arguments(edge.arguments)
                )
        self.query_one("#live-map-details", Static).update("\n".join(body))

    def navigate(self, direction: str) -> None:
        delta = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}[direction]
        if self.selected not in self.positions.positions:
            self.pan(delta[0] * 7, delta[1] * 3)
            return
        x, y = self.positions.positions[self.selected]
        dx, dy = delta
        scores = {}
        for identity, (nx, ny) in self.positions.positions.items():
            along = (nx - x) * dx + (ny - y) * dy
            across = (nx - x) * dy - (ny - y) * dx
            if along > 0:
                scores[identity] = (along**2 + 4 * across**2, identity)
        if scores:
            dest = min(scores, key=scores.__getitem__)
            self.pick(dest)
            self.center(dest)

    def toggle_cluster(self) -> None:
        if self.selected is None:
            return
        vhost, kind, name = self.selected
        cluster = (vhost, "cluster", name if kind == "cluster" else kind)
        self.expanded = self.expanded ^ {cluster}
        self.relayout()

    def control(self, action: str) -> None:
        if self.intro_at is not None:
            self.intro_at = None
            self.draw()
            self.sync_timer()
        match action:
            case "select":
                if self.selected is None and self.positions.positions:
                    self.pick(
                        min(self.positions.positions, key=self.positions.positions.__getitem__)
                    )
            case "clear":
                self.pick(None)
            case "fit":
                self.fit()
            case "zoom_in" | "zoom_out":
                self.zoom(1.22 if action == "zoom_in" else 1 / 1.22)
            case "left" | "right" | "up" | "down":
                self.navigate(action)
            case "trace":
                options = ("both", "upstream", "downstream")
                self.trace = options[(options.index(self.trace) + 1) % len(options)]
                self.trace_started = self.clock()
                self.draw()
                self.sync_timer()
                self.chrome()
            case "cluster":
                self.toggle_cluster()
            case "pause":
                self.paused = not self.paused
                self.camera_from = None
                self.previous = None
                self.query_one("#live-map-pause", Button).label = (
                    "Resume" if self.paused else "Pause"
                )
                self.draw()
                self.sync_timer()
            case "slower" | "faster":
                self.speed = min(4, max(0.25, self.speed * (0.5 if action == "slower" else 2)))

    def on_key(self) -> None:
        if self.intro_at is not None:
            self.intro_at = None
            self.draw()
            self.sync_timer()

    def action_cluster(self) -> None:
        self.control("cluster")

    def action_trace(self) -> None:
        self.control("trace")

    def action_clear(self) -> None:
        self.control("clear")

    @on(Tree.NodeSelected, "#live-map-tree")
    def tree_select(self, event: Tree.NodeSelected) -> None:
        if event.node.data is not None:
            self.pick(event.node.data)

    @on(Input.Submitted, "#live-map-find")
    def search(self, event: Input.Submitted) -> None:
        query = event.value.casefold().strip()
        if not query or not self.full.nodes:
            return

        def score(key: Key) -> tuple[bool, bool, float, Key]:
            name = self.full.nodes[key].name.casefold()
            return (
                query != name,
                query not in name,
                -SequenceMatcher(None, query, name).ratio(),
                key,
            )

        identity = min(self.full.nodes, key=score)
        if score(identity)[1] and score(identity)[2] > -0.32:
            self.notify("No matching topology node.")
            return
        self.search_jump(identity)

    @work(exclusive=True, group="map-search")
    async def search_jump(self, identity: Key) -> None:
        if identity not in self.graph.nodes:
            self.active_only = False
            self.expanded |= {(identity[0], "cluster", identity[1])}
            await self.relayout().wait()
        self.pick(identity)
        self.refresh_tree()
        self.focus_view()
        self.center(identity)

    @on(Select.Changed, "#live-map-scope")
    def scope_changed(self, event: Select.Changed) -> None:
        if (
            not self.opened
            or self.broker is None
            or not isinstance(event.value, str)
            or event.value != event.select.value
        ):
            return
        scope = (
            None
            if event.value == "all"
            else self.broker.vhost
            if event.value == "active"
            else event.value.removeprefix("vhost:")
        )
        if scope != self.scope:
            self.scope = scope
            self.clear_data()
            self.draw()
            self.chrome()
            self.poll()

    @on(Button.Pressed, "#live-map-fit")
    def fit_button(self) -> None:
        self.fit()
        self.focus_view()

    @on(Button.Pressed, "#live-map-pause")
    def pause_button(self) -> None:
        self.control("pause")
        self.focus_view()

    @on(Button.Pressed, "#live-map-toggle")
    def action_list_view(self) -> None:
        if not self.compact:
            self.list_mode = not self.list_mode
            if self.list_mode:
                self.refresh_tree()
            self.resized()
            self.focus_view()
            if self.selected and not self.list_mode:
                self.center(self.selected)

    @on(Button.Pressed, "#live-map-snapshot")
    def snapshot(self) -> None:
        static = not self.static
        self.clear_data()
        self.static = static
        self.query_one("#live-map-snapshot", Button).label = "Go live" if static else "Snapshot"
        self.draw()
        self.chrome()
        self.sync_timer()
        self.poll()

    def action_search(self) -> None:
        self.query_one("#live-map-find").focus()

    def action_vhost(self) -> None:
        self.query_one("#live-map-scope").focus()

    def action_active(self) -> None:
        self.active_only = not self.active_only
        self.relayout()
        self.chrome()

    def action_reload(self) -> None:
        self.refresh_at.set()

    def action_legend(self) -> None:
        self.show_legend = not self.show_legend
        self.chrome()

    def action_minimap(self) -> None:
        self.show_minimap = not self.show_minimap
        self.chrome()

    def action_hud(self) -> None:
        self.hud = not self.hud
        self.chrome()

    def action_help(self) -> None:
        self.notify(
            "Find / · Vhost v · Fit f · Zoom +/− · Pan arrows or drag · Inspect Enter\n"
            "Trace t · Cluster c · Active a · Pause Space · Speed [ ] · Refresh r\n"
            "List g · Minimap m · Legend l · Clear Esc · Frame stats F12",
            title="Live map controls",
            timeout=12,
        )


def safe_arguments(arguments: dict) -> str:
    # Arbitrary custom fields can contain credentials. Show standard routing
    # values and list custom keys without exposing their payloads.
    visible = {
        "x-match",
        "x-message-ttl",
        "x-expires",
        "x-max-length",
        "x-max-length-bytes",
        "x-queue-type",
        "x-max-priority",
        "x-overflow",
    }
    return (
        terminal_text(
            json.dumps(
                {
                    key: value
                    if key in visible and isinstance(value, str | int | float | bool)
                    else "…"
                    for key, value in arguments.items()
                },
                ensure_ascii=False,
            )
        )
        if arguments
        else ""
    )
