"""Measure repeatable 120×40 topology layouts and Strip frames."""

import argparse
import cProfile
import io
import json
import pstats
from statistics import quantiles
from time import perf_counter

from rich.style import Style
from textual.geometry import Size

from burrow.live_topology.layout import place
from burrow.live_topology.model import aggregate, visible_graph
from burrow.live_topology.render import Camera
from burrow.live_topology.simulator import Simulator
from burrow.live_topology.surface import raster
from burrow.live_topology.ui.canvas import Canvas


class FrameCanvas(Canvas):
    """Draw the same Strips without an attached Textual compositor."""

    def __init__(self) -> None:
        super().__init__(None)
        self.styles_by_role = {
            role: Style(color=color)
            for role, color in (
                ("exchange", "bright_yellow"),
                ("queue", "cyan"),
                ("consumer", "green"),
                ("critical", "red"),
                ("warning", "yellow"),
                ("highlight", "magenta"),
                ("dim", "grey23"),
                ("muted", "grey46"),
                ("glow", "grey15"),
                ("neutral", "white"),
                ("neighbor", "white"),
                ("halo1", "grey23"),
                ("halo2", "grey30"),
                ("flow1", "grey46"),
                ("flow2", "grey70"),
                ("flow3", "white"),
            )
        }

    @property
    def size(self) -> Size:
        return Size(120, 40)

    def refresh(self, *regions, **flags):
        return self


def benchmark(count: int, expanded: bool, scenario: str = "large", frames: int = 150) -> dict:
    simulator = Simulator(scenario, count)
    full = simulator.structure("/")
    metrics = simulator.rates(full, 4)
    groups = (
        frozenset(("/", "cluster", kind) for kind in ("queue", "consumer"))
        if expanded
        else frozenset()
    )
    started = perf_counter()
    graph = visible_graph(full, metrics, active_only=False, expanded=groups)
    layout = place(graph)
    layout_ms = (perf_counter() - started) * 1000
    values = aggregate(graph, metrics)
    canvas = FrameCanvas()
    rebuild_ms = []
    frame_ms = []
    for index in range(frames):
        if index % 5 == 0:
            started = perf_counter()
            surface = raster(
                graph,
                layout,
                values,
                Camera(y=index // 5 * 4 if expanded else 0, zoom=0.95),
                (120, 40),
                ascii_only=False,
                trace=set(),
                focus=None,
                hover=None,
                histories={},
                still=False,
                depth_limit=1000,
                unacked_limit=500,
                stale=False,
            )
            canvas.rebuild(surface)
            rebuild_ms.append((perf_counter() - started) * 1000)
        frame_ms.append(canvas.frame(index / 30, 360, False))
    return {
        "scenario": scenario,
        "queues": count,
        "expanded": expanded,
        "nodes": len(graph.nodes),
        "layout_ms": round(layout_ms, 2),
        "static_rebuild_p95_ms": round(quantiles(rebuild_ms, n=20)[18], 2),
        "frame_p95_ms": round(quantiles(frame_ms, n=20)[18], 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--ci", action="store_true", help="apply generous regression ceilings")
    args = parser.parse_args()
    profiler = cProfile.Profile()
    if args.profile:
        profiler.enable()
    results = [benchmark(5, False, scenario) for scenario in ("fanout", "topic", "chain", "cycle")]
    results.extend(benchmark(size, expanded) for size in (300, 1000) for expanded in (False, True))
    if args.profile:
        profiler.disable()
        output = io.StringIO()
        pstats.Stats(profiler, stream=output).sort_stats("cumtime").print_stats(20)
        print(output.getvalue())
    print(json.dumps(results, indent=2))
    if args.ci and any(
        row["frame_p95_ms"] > 50 or row["static_rebuild_p95_ms"] > 120 or row["layout_ms"] > 600
        for row in results
    ):
        raise SystemExit("Topology benchmark exceeded a regression ceiling.")


if __name__ == "__main__":
    main()
