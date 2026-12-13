from __future__ import annotations

import gzip
import json
import random
from functools import lru_cache
from importlib.resources import files

from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.color import Color
from textual.containers import Horizontal, Vertical
from textual.theme import Theme
from textual.timer import Timer
from textual.widgets import Button, Label, Static

from burrow.ui.theme import BURROW_CREAM, BURROW_PEACH, TRANSMAX_DEEP_TEAL, TRANSMAX_TEAL
from burrow.ui.widgets import ActivityLabel

WORDMARK = (
    "#####. ##..## #####. #####. .####. ##...##",
    "##..## ##..## ##..## ##..## ##..## ##...##",
    "##..## ##..## ##..## ##..## ##..## ##...##",
    "#####. ##..## #####. #####. ##..## ##.#.##",
    "##..## ##..## ##.##. ##.##. ##..## #######",
    "##..## ##..## ##..## ##..## ##..## ###.###",
    "#####. .####. ##..## ##..## .####. ##...##",
)
TUNNEL_ICON = (
    "....#####....",
    "..##.....##..",
    ".##.#####.##.",
    ".##.......##.",
    ".##.#####.##.",
    ".##.......##.",
    ".##.#####.##.",
)
BRAND_LOCKUP = tuple(f"{icon}   {word}" for icon, word in zip(TUNNEL_ICON, WORDMARK, strict=True))


def pixel_art(rows: list[str], palette: dict[str, str | None]) -> Text:
    art = Text(no_wrap=True)
    for index in range(0, len(rows), 2):
        if index:
            art.append("\n")
        for top, bottom in zip(rows[index], rows[index + 1], strict=True):
            upper, lower = palette[top], palette[bottom]
            if upper and upper == lower:
                art.append("█", Style(color=upper))
            elif upper and lower:
                art.append("▀", Style(color=upper, bgcolor=lower))
            elif upper or lower:
                art.append("▀" if upper else "▄", Style(color=upper or lower))
            else:
                art.append(" ")
    return art


def brand_art(stencil: tuple[str, ...], theme: Theme, *, monochrome: bool = False) -> Text:
    primary = Color.parse(theme.primary)
    highlight = primary.blend(
        Color.parse(BURROW_CREAM if theme.dark else BURROW_PEACH), 0.35 if theme.dark else 0.15
    )
    shadow = primary.blend(Color.parse(theme.background or theme.primary), 0.35)
    palette: dict[str, str | None] = {".": None, "s": None if monochrome else shadow.hex}
    rows: list[str] = []
    previous = ""
    for index, pattern in enumerate(stencil):
        key = str(index)
        palette[key] = (
            primary if monochrome else highlight.blend(primary, index / (len(stencil) - 1))
        ).hex
        rows.append(
            "".join(
                key if pixel == "#" else "s" if previous and previous[x] == "#" else "."
                for x, pixel in enumerate(pattern)
            )
        )
        previous = pattern
    rows.append(previous.replace("#", "s").replace(" ", "."))
    return pixel_art(rows, palette)


class Wordmark(Static):
    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, self.refresh_colors)

    def refresh_colors(self, _theme: object) -> None:
        self.refresh()

    def on_resize(self) -> None:
        self.refresh()

    def render(self) -> Text:
        if 0 < self.size.width < len(WORDMARK[0]):
            return Text("BURROW", style="bold")
        return brand_art(WORDMARK, self.app.current_theme)


class TransmaxWordmark(Wordmark):
    def render(self) -> Text:
        teal = TRANSMAX_TEAL if self.app.current_theme.dark else TRANSMAX_DEEP_TEAL
        return Text("TRANSMAX", style=Style(color=teal, bold=True))


Frame = tuple[str, int]
Sequence = list[tuple[int, list[str]]]
REACTIONS = ("annoyed", "coffee", "happy", "sleep")
DISSOLVE = ((0, 2), (3, 1))


@lru_cache(maxsize=1)
def mascot_pixels() -> tuple[dict[str, str | None], dict[str, dict[str, Sequence]]]:
    sprite = files("burrow").joinpath("assets/mascot.json.gz")
    pixels = json.loads(gzip.decompress(sprite.read_bytes()))
    return pixels.pop("palette"), pixels


@lru_cache(maxsize=72)
def mascot_art(size: str, frame: Frame, previous: Frame | None, step: int) -> Text:
    palette, frames = mascot_pixels()
    clip, index = frame
    rows = frames[size][clip][index][1]
    if previous is not None:
        old_clip, old_index = previous
        old_rows = frames[size][old_clip][old_index][1]
        rows = [
            "".join(
                new if DISSOLVE[y % 2][x % 2] < step else old
                for x, (old, new) in enumerate(zip(old_row, row, strict=True))
            )
            for y, (old_row, row) in enumerate(zip(old_rows, rows, strict=True))
        ]
    return pixel_art(rows, palette)


class Mascot(Static):
    def __init__(self, *, id: str) -> None:
        super().__init__(id=id, markup=False)
        self.frame: Frame = ("idle", 0)
        self.previous: Frame | None = None
        self.dissolve_step = 0
        self.idle_loops = random.randint(3, 6)  # noqa: S311 - visual animation only
        self.frame_timer: Timer | None = None

    def on_show(self) -> None:
        if self.frame_timer is None and self.app.animation_level == "full":
            self.frame_timer = self.set_timer(0.1, self.advance)

    def on_hide(self) -> None:
        if self.frame_timer is not None:
            self.frame_timer.stop()
            self.frame_timer = None

    def sync_motion(self) -> None:
        if self.app.animation_level != "full":
            self.on_hide()
            self.frame = ("idle", 0)
            self.previous = None
            self.refresh()
        elif self.is_on_screen:
            self.on_show()

    def advance(self) -> None:
        if self.frame_timer is None:
            return
        if not self.screen.is_current:
            self.frame_timer = self.set_timer(0.25, self.advance)
            return

        _, sprites = mascot_pixels()
        clip, index = self.frame
        sequence = sprites["full"][clip]
        if self.previous is not None:
            self.dissolve_step += 1
            if self.dissolve_step == 4:
                self.previous = None
        elif index + 1 < len(sequence):
            self.frame = (clip, index + 1)
        else:
            next_clip = "idle"
            if clip == "idle":
                self.idle_loops -= 1
                if self.idle_loops == 0:
                    next_clip = random.choice(REACTIONS)  # noqa: S311 - visual animation only
                    self.idle_loops = random.randint(3, 6)  # noqa: S311 - visual animation only
            self.previous = self.frame
            self.dissolve_step = 1
            self.frame = (next_clip, 0)
        clip, index = self.frame
        delay = 0.06 if self.previous is not None else sprites["full"][clip][index][0] / 1000
        self.frame_timer = self.set_timer(delay, self.advance)
        self.refresh()

    def on_resize(self) -> None:
        self.refresh()

    def render(self) -> Text:
        size = "compact" if self.size.height < 14 or self.size.width < 35 else "full"
        return mascot_art(size, self.frame, self.previous, self.dissolve_step)


class HomeView(Vertical):
    def __init__(self) -> None:
        super().__init__(id="home")

    def on_resize(self, event: events.Resize) -> None:
        width = event.size.width
        self.set_class(width < 76, "home-narrow")
        self.set_class(width < 54, "home-stacked")
        self.set_class(event.size.height < 29, "home-low")

    def compose(self) -> ComposeResult:
        with Vertical(id="home-layout"):
            with Horizontal(id="home-hero"):
                with Vertical(id="home-intro"):
                    yield TransmaxWordmark(id="home-brand", markup=False)
                    yield Wordmark(id="home-logo", markup=False)
                    yield Label(
                        "RabbitMQ Developer Workbench",
                        id="home-tagline",
                        markup=False,
                    )
                    yield ActivityLabel("Checking broker…", id="home-status", markup=False)
                    yield Label("", id="home-counts", markup=False)
                    yield Button("Connection setup", id="home-setup", variant="primary")
                yield Mascot(id="home-mascot")
            with Horizontal(id="home-actions"):
                yield Button(
                    "Topology\n[dim]Browse broker[/]",
                    id="home-topology",
                    variant="primary",
                    tooltip="Browse broker topology",
                )
                yield Button(
                    "Stream\n[dim]Watch messages[/]",
                    id="home-stream",
                    tooltip="Inspect the current stream",
                )
                yield Button(
                    "Sessions\n[dim]Saved history[/]",
                    id="home-sessions",
                    tooltip="Review local captures",
                )
                yield Button(
                    "Publish\n[dim]Compose messages[/]",
                    id="home-publish",
                    tooltip="Compose or reuse a saved message",
                )

    def update_broker(self, state: str, counts: str = "", *, checking: bool = False) -> None:
        status = self.query_one("#home-status", ActivityLabel)
        if checking:
            status.show_activity(state)
        else:
            status.update(state)
        unavailable = state == "Broker unavailable"
        status.set_class(bool(counts) and not unavailable, "good")
        status.set_class(unavailable, "error")
        self.query_one("#home-counts", Label).update(counts)
