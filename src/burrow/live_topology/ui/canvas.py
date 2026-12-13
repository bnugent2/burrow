"""Textual adapter for the terminal graph."""

from collections import defaultdict
from math import sin, tau
from time import perf_counter
from typing import TYPE_CHECKING

from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.binding import Binding
from textual.color import Color
from textual.geometry import Region
from textual.strip import Strip
from textual.widget import Widget

from burrow.live_topology.render import Point, particles
from burrow.live_topology.surface import Cell, CellRows, Surface

if TYPE_CHECKING:
    from burrow.live_topology.ui.view import LiveMap


class Canvas(Widget, can_focus=True):
    BINDINGS = [
        ("enter", "invoke('select')", "Inspect"),
        Binding("left", "invoke('left')", "Left", show=False),
        Binding("right", "invoke('right')", "Right", show=False),
        Binding("up", "invoke('up')", "Up", show=False),
        Binding("down", "invoke('down')", "Down", show=False),
        ("plus,equal", "invoke('zoom_in')", "Zoom in"),
        ("minus", "invoke('zoom_out')", "Zoom out"),
        ("f", "invoke('fit')", "Fit"),
        Binding("t", "invoke('trace')", "Trace", show=False),
        Binding("c", "invoke('cluster')", "Cluster", show=False),
        Binding("space", "invoke('pause')", "Pause", show=False),
        Binding("left_square_bracket", "invoke('slower')", "Slower", show=False),
        Binding("right_square_bracket", "invoke('faster')", "Faster", show=False),
        Binding("escape", "invoke('clear')", "Clear selection", show=False),
    ]

    def __init__(self, owner: LiveMap) -> None:
        super().__init__(id="live-map-canvas")
        self.owner = owner
        self.surface = Surface({}, {}, [], set(), {})
        self.cached: dict[int, Strip] = {}
        self.dynamic: dict[int, Strip] = {}
        self.drag: Point | None = None
        self.dragged = False
        self.styles_by_role: dict[str, Style] = {}
        self.blank_style = Style.null()

    def palette(self) -> None:
        theme = self.app.current_theme
        bg = Color.parse(theme.background or ("#101010" if theme.dark else "#ffffff"))
        fg = Color.parse(theme.foreground or ("#ffffff" if theme.dark else "#141414"))
        self.blank_style = Style(bgcolor=bg.hex)
        colors = {
            "exchange": theme.primary,
            "queue": theme.secondary or theme.primary,
            "consumer": theme.success or theme.primary,
            "warning": theme.warning or theme.primary,
            "critical": theme.error or theme.primary,
            "highlight": theme.accent or theme.primary,
        }
        self.styles_by_role = {
            role: Style(color=bg.blend(fg, strength).hex, bgcolor=bg.hex)
            for role, strength in (
                ("glow", 0.14),
                ("halo1", 0.20),
                ("halo2", 0.27),
                ("dim", 0.28),
                ("muted", 0.57),
            )
        }
        for role, color in colors.items():
            ink = Color.parse(color)
            # Keep label contrast adequate on both light and dark themes.
            while contrast(ink, bg) < 4.5 and ink != fg:
                adjusted = ink.blend(fg, 0.35)
                ink = fg if adjusted == ink else adjusted
            self.styles_by_role[role] = Style(
                color=ink.hex, bgcolor=bg.hex, bold=role == "highlight"
            )
        self.styles_by_role["neutral"] = Style(color=fg.hex, bgcolor=bg.hex)
        self.styles_by_role["neighbor"] = Style(color=fg.hex, bgcolor=bg.hex, bold=True)
        for level, strength in ((1, 0.32), (2, 0.56), (3, 1.0)):
            self.styles_by_role[f"flow{level}"] = Style(
                color=bg.blend(fg, strength).hex, bgcolor=bg.hex
            )

    def rebuild(self, surface: Surface) -> None:
        self.surface = surface
        self.cached = {y: self.strip(row) for y, row in surface.rows.items()}
        self.dynamic.clear()
        self.refresh()

    def strip(self, row: dict[int, Cell]) -> Strip:
        segments = []
        end = 0
        run: list[str] = []
        current = ""
        for x, (glyph, role) in sorted(row.items()):
            if end < x or role != current:
                if run:
                    segments.append(Segment("".join(run), self.styles_by_role[current]))
                    run.clear()
                if end < x:
                    segments.append(Segment(" " * (x - end), self.blank_style))
                current = role
            run.append(glyph)
            end = x + 1
        if run:
            segments.append(Segment("".join(run), self.styles_by_role[current]))
        width = self.size.width
        if end < width:
            segments.append(Segment(" " * (width - end), self.blank_style))
        return Strip(segments, width)

    def frame(self, now: float, cap: int, ascii_only: bool, pulse_at: float = 0) -> float:
        started = perf_counter()
        rows: CellRows = defaultdict(dict)
        if not ascii_only:
            # By using wall time for the alert phase the speed control cannot
            # accelerate an alert beyond this low-frequency pulse.
            wave = sin(tau * pulse_at / 2)
            halo = "halo2" if wave > 0.5 else "halo1" if wave > -0.5 else "glow"
            for (x, y), critical in self.surface.halos.items():
                if critical and (x, y) not in self.surface.occupied:
                    glyph, role = self.surface.rows[y].get(x, (" ", ""))
                    if role == "glow":
                        rows[y][x] = (glyph, halo)
        for (x, y), level in particles(self.surface.emitters, now, cap).items():
            if (x, y) not in self.surface.occupied:
                rows[y][x] = (
                    ("." if level < 3 else "*") if ascii_only else ("⠂" if level < 3 else "⠿"),
                    f"flow{level}",
                )
        dirty = rows.keys() | self.dynamic.keys()
        self.dynamic = {
            y: self.strip(self.surface.rows.get(y, {}) | row) for y, row in rows.items()
        }
        if dirty:
            self.refresh(*(Region(0, y, self.size.width, 1) for y in sorted(dirty)))
        return (perf_counter() - started) * 1000

    def render_line(self, y: int) -> Strip:
        return (
            self.dynamic.get(y)
            or self.cached.get(y)
            or Strip.blank(self.size.width, self.blank_style)
        )

    def action_invoke(self, action: str) -> None:
        self.owner.control(action)

    def on_resize(self) -> None:
        self.owner.resized()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self.drag is not None:
            if event.delta_x or event.delta_y:
                self.dragged = True
                self.owner.pan(-event.delta_x, -event.delta_y, instant=True)
        else:
            offset = event.get_content_offset_capture(self)
            self.owner.hover_at(offset.x, offset.y)

    def on_leave(self) -> None:
        self.owner.hover_at(-1, -1)

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button == 1:
            self.focus()
            self.drag = (int(event.x), int(event.y))
            self.dragged = False
            self.capture_mouse()

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if self.drag is not None:
            self.drag = None
            self.release_mouse()
            if not self.dragged:
                offset = event.get_content_offset_capture(self)
                self.owner.pick(self.surface.hit.get((offset.x, offset.y)))

    def on_mouse_scroll_up(self, event: events.MouseScrollUp) -> None:
        offset = event.get_content_offset_capture(self)
        self.owner.zoom(1.22, (offset.x, offset.y))
        event.stop()

    def on_mouse_scroll_down(self, event: events.MouseScrollDown) -> None:
        offset = event.get_content_offset_capture(self)
        self.owner.zoom(1 / 1.22, (offset.x, offset.y))
        event.stop()


def contrast(first: Color, second: Color) -> float:
    def luminance(color: Color) -> float:
        rgb = (channel / 255 for channel in color.rgb)
        linear = (
            value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in rgb
        )
        return sum(
            weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear, strict=True)
        )

    dim, bright = sorted((luminance(first), luminance(second)))
    return (bright + 0.05) / (dim + 0.05)
