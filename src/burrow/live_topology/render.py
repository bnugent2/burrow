"""Terminal-cell geometry and deterministic traffic frames."""

from collections.abc import Iterable
from dataclasses import dataclass
from math import log1p

Point = tuple[int, int]
Path = tuple[Point, ...]


def wire(start: Point, end: Point) -> Path:
    x, y = start
    a, b = end
    middle = (x + a) // 2
    return tuple(
        dict.fromkeys(
            [(i, y) for i in span(x, middle)]
            + [(middle, j) for j in span(y, b)]
            + [(i, b) for i in span(middle, a)]
        )
    )


def span(start: int, end: int) -> range:
    step = 1 if start <= end else -1
    return range(start, end + step, step)


@dataclass(frozen=True)
class Emitter:
    path: Path
    rate: float
    phase: float


def particles(emitters: Iterable[Emitter], now: float, cap: int = 500) -> dict[Point, int]:
    points: dict[Point, int] = {}
    remaining = cap
    for emitter in emitters:
        if not emitter.path or emitter.rate <= 0:
            continue
        count = min(6, 1 + int(log1p(emitter.rate)), remaining)
        length = len(emitter.path)
        for index in range(count):
            head = int(now * 13 + emitter.phase + index * length / count) % length
            for trail in range(3):
                if head >= trail:
                    point = emitter.path[head - trail]
                    points[point] = max(points.get(point, 0), 3 - trail)
        remaining -= count
        if remaining <= 0:
            break
    return points


@dataclass(frozen=True)
class Camera:
    x: float = 0
    y: float = 0
    zoom: float = 1

    def project(self, point: Point) -> Point:
        return round((point[0] - self.x) * self.zoom), round((point[1] - self.y) * self.zoom)


def ease(progress: float) -> float:
    value = max(0.0, min(1.0, progress))
    return value * value * (3 - 2 * value)


def middle(text: str, width: int, ellipsis: str) -> str:
    if len(text) <= width:
        return text
    front = (width - 1) // 2
    return text[:front] + ellipsis + text[-(width - front - 1) :]


def route(start: Point, end: Point, width: int, height: int) -> Path:
    """Clip orthogonal segments before expanding their cells."""
    x, y = start
    a, b = end
    mid = (x + a) // 2
    points = []
    for start_x, stop_x, row in ((x, mid, y), (mid, a, b)):
        if 0 <= row < height:
            first, last = max(0, min(start_x, stop_x)), min(width - 1, max(start_x, stop_x))
            if first <= last:
                segment = [(col, row) for col in range(first, last + 1)]
                points.append(segment if start_x <= stop_x else segment[::-1])
                continue
        points.append([])
    vertical = []
    if 0 <= mid < width:
        vertical = [(mid, row) for row in range(max(0, min(y, b)), min(height - 1, max(y, b)) + 1)]
        if y > b:
            vertical.reverse()
    return tuple(dict.fromkeys(points[0] + vertical + points[1]))


def edge_ink(path: Path, ascii_only: bool) -> Iterable[tuple[Point, str]]:
    for index, point in enumerate(path):
        if ascii_only:
            neighbors = path[max(0, index - 1) : index] + path[index + 1 : index + 2]
            yield point, "|" if neighbors and all(x == point[0] for x, _ in neighbors) else "-"
            continue
        bits = 0
        for neighbor in path[max(0, index - 1) : index] + path[index + 1 : index + 2]:
            dx, dy = neighbor[0] - point[0], neighbor[1] - point[1]
            if abs(dx) + abs(dy) == 1:
                bits |= {(-1, 0): 2, (1, 0): 16, (0, -1): 3, (0, 1): 68}[dx, dy]
        yield point, chr(0x2800 | (bits or 2))
