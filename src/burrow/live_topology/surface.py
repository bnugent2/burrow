"""Pure terminal rasterization of graph, text, and activity layers."""

from collections import defaultdict
from dataclasses import dataclass

from rich.cells import cell_len

from burrow.core.models import terminal_text
from burrow.live_topology.layout import Layout
from burrow.live_topology.model import Graph, Key, Metrics, edge_rates
from burrow.live_topology.render import Camera, Emitter, Point, edge_ink, middle, route

Cell = tuple[str, str]
CellRows = dict[int, dict[int, Cell]]


@dataclass
class Surface:
    rows: CellRows
    hit: dict[Point, Key]
    emitters: list[Emitter]
    occupied: set[Point]
    halos: dict[Point, bool]


def clean(value: str, ascii_only: bool = False) -> str:
    safe = terminal_text(value)
    # Every glyph in the graph grid must occupy exactly one cell.
    return "".join(
        char if cell_len(char) == 1 and (not ascii_only or char.isascii()) else "?" for char in safe
    )


def raster(
    graph: Graph,
    layout: Layout,
    metrics: dict[Key, Metrics],
    camera: Camera,
    size: Point,
    *,
    ascii_only: bool,
    trace: set[int],
    focus: Key | None,
    hover: Key | None,
    histories: dict[Key, list[int]],
    still: bool,
    depth_limit: int,
    unacked_limit: int,
    stale: bool,
    reveal: float = 1.0,
    added: frozenset[Key] = frozenset(),
    ghosts: tuple[Point, ...] = (),
    transition: float = 1.0,
    glow: bool = True,
) -> Surface:
    width, height = size
    overview = camera.zoom < 0.65
    detail = camera.zoom >= 1.15
    box = 3 if overview else min(21, max(9, round(20 * camera.zoom)))
    rows: CellRows = defaultdict(dict)
    hit = {}
    emitters = []
    occupied: set[Point] = set()
    halos: dict[Point, bool] = {}
    edge_cells: set[Point] = set()
    reveal_x = width * reveal
    labels = []
    active_consumers = set()
    traced_nodes = {
        node for index in trace for node in (graph.edges[index].source, graph.edges[index].target)
    }

    def ink(x: int, y: int, text: str, role: str) -> None:
        if 0 <= y < height:
            rows[y].update(
                {
                    x + index: (char, role)
                    for index, char in enumerate(text)
                    if 0 <= x + index < width
                }
            )

    for index, (edge, rate) in enumerate(zip(graph.edges, edge_rates(graph, metrics), strict=True)):
        sx, sy = camera.project(layout.positions[edge.source])
        dx, dy = camera.project(layout.positions[edge.target])
        back = index in layout.back_edges
        path = route(
            (sx + (0 if back else box), sy), (dx + (box if back else -1), dy), width, height
        )
        if reveal < 1:
            path = tuple(point for point in path if point[0] <= reveal_x)
        if not path:
            continue
        role = "highlight" if index in trace else "muted" if not focus else "dim"
        for (x, y), glyph in edge_ink(path, ascii_only):
            if index in trace or (x, y) not in edge_cells:
                ink(x, y, glyph, role)
            edge_cells.add((x, y))
        if still and rate > 0:
            x, y = path[len(path) // 2]
            ink(x, y, ("<" if back else ">") if ascii_only else ("‹" if back else "›"), role)
        if not overview and edge.routing_key and (detail or len(graph.edges) < 15):
            x, y = path[len(path) // 2]
            rate_text = f" ~{rate:.1f}/s" if still and rate else ""
            label = middle(
                clean(edge.routing_key, ascii_only) + rate_text, 21, "~" if ascii_only else "…"
            )
            labels.append((x - len(label) // 2, y - 1, label, role))
        if rate and edge.target[1] == "consumer":
            active_consumers.add(edge.target)
        if rate and (not focus or index in trace):
            emitters.append(Emitter(path, rate, float(index * 7 % 97)))

    for point in ghosts:
        x, y = camera.project(point)
        ink(x, y, "." if ascii_only else "·" if transition > 0.5 else "◦", "dim")

    for identity, node in graph.nodes.items():
        x, y = camera.project(layout.positions[identity])
        if x + box < 0 or x >= width or x > reveal_x or y < -2 or y >= height + 2:
            continue
        value = metrics.get(identity, Metrics())
        critical = value.ready >= depth_limit or value.unacked >= unacked_limit
        highlighted = identity in (focus, hover)
        role = (
            "highlight"
            if highlighted
            else "neutral"
            if stale
            else "neighbor"
            if identity in traced_nodes
            else "critical"
            if critical
            else "warning"
            if value.ready >= depth_limit // 4
            else {
                "exchange": "exchange",
                "queue": "queue",
                "consumer": "consumer",
                "cluster": "highlight",
            }[node.kind]
        )
        glyph = (
            {"exchange": "E", "queue": "Q", "consumer": "C", "cluster": "@"}[node.kind]
            if ascii_only
            else {"exchange": "◆", "queue": "■", "consumer": "●", "cluster": "▣"}[node.kind]
        )
        mark = "!" if critical else glyph
        growing = identity in added and transition < 0.6
        if overview or growing:
            ink(x, y, mark, "neutral" if growing else role)
            occupied.add((x, y))
            if node.kind == "cluster":
                ink(x + 1, y, f"{node.count} {value.publish or value.deliver:.0f}/s", role)
            hit[x, y] = identity
            continue
        name = f"{node.subtype.title()} ×{node.count}" if node.kind == "cluster" else node.name
        label = middle(mark + " " + clean(name, ascii_only), box - 2, "~" if ascii_only else "…")
        borders = {"fanout": "╔═╗║╚═╝", "topic": "╭─╮│╰─╯", "headers": "┏━┓┃┗━┛"}.get(
            node.subtype, "┌─┐│└─┘"
        )
        if ascii_only:
            borders = {"fanout": "+=+|+=+", "topic": "+~+|+~+", "headers": "+#+|+#+"}.get(
                node.subtype, "+-+|+-+"
            )
        tl, h, tr, v, bl, bottom, br = borders
        stats = ""
        if node.kind in {"queue", "cluster"}:
            depth = value.ready + value.unacked
            used = min(4, (depth * 4 + depth_limit - 1) // depth_limit)
            stats = ("#" if ascii_only else "━") * used + ("." if ascii_only else "·") * (4 - used)
            stats += f" {depth:,}"
            if node.kind == "cluster":
                stats = f"{value.publish or value.deliver:.1f}/s · {depth:,}"
            history = histories.get(identity, [])
            if detail and len(history) > 1 and not ascii_only:
                peak = max(1, max(history))
                stats += " " + "".join("▁▂▃▄▅▆▇█"[sample * 7 // peak] for sample in history[-6:])
        if detail and node.arguments:
            stats = f"{stats} +" if stats else "+"
        row_bottom = middle(stats, box - 2, "~" if ascii_only else "…").ljust(box - 2, bottom)
        for row, line in (
            (y - 1, tl + h * (box - 2) + tr),
            (y, v + label.ljust(box - 2) + v),
            (y + 1, bl + row_bottom + br),
        ):
            ink(x, row, line, role)
            for col in range(max(0, x), min(width, x + box)):
                hit[col, row] = identity
                occupied.add((col, row))
        if (
            glow
            and (value.active or highlighted or identity in active_consumers)
            and not (ascii_only or stale or still)
        ):
            for col in range(max(0, x - 1), min(width, x + box + 1)):
                for row, char in ((y - 2, "▄"), (y + 2, "▀")):
                    if (col, row) not in edge_cells and col not in rows.get(row, {}):
                        ink(col, row, char, "glow")
                        if 0 <= row < height:
                            halos[col, row] = critical
    hosts = {node[0] for node in graph.nodes}
    if len(hosts) > 1 and not overview:
        first_row: dict[str, int] = {}
        for (host, _, _), (_, y) in layout.positions.items():
            first_row[host] = min(y, first_row.get(host, y))
        for host, y in first_row.items():
            _, row = camera.project((0, y))
            text = f"[ {clean(host, ascii_only)} ]"
            ink(
                1,
                row - 3,
                middle(text, max(3, min(30, width - 2)), "~" if ascii_only else "…"),
                "muted",
            )
    for x, y, label, role in labels:
        cells = {(x + offset, y) for offset in range(len(label))}
        if not cells & (occupied | edge_cells) and all(
            col not in rows.get(y, {}) for col, _ in cells
        ):
            ink(x, y, label, role)
    return Surface(rows, hit, emitters, occupied, halos)
