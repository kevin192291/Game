"""Grid editing algorithms. Each returns {cell index: new value}, without changing anything,
so the caller can apply the result live or wrap it in an undo command."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Stamp:
    """A rectangle of values to paint: tile ids, or one flag value on the Collision layer.

    Patterns repeat: at(dx, dy) wraps around, so fills tile the stamp across an area.
    """
    width: int
    height: int
    values: tuple[int, ...]

    @classmethod
    def single(cls, value: int) -> Stamp:
        return cls(1, 1, (value,))

    @property
    def first(self) -> int:
        return self.values[0]

    def at(self, dx: int, dy: int) -> int:
        return self.values[(dy % self.height) * self.width + (dx % self.width)]


def normalized(x0: int, y0: int, x1: int, y1: int) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the rectangle spanned by two corners, inclusive."""
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def line(x0: int, y0: int, x1: int, y1: int) -> list[tuple[int, int]]:
    """Cells on a line from (x0, y0) to (x1, y1), inclusive (Bresenham).

    Used to fill the gaps between mouse events in a fast brush stroke.
    """
    cells = []
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx + dy
    while True:
        cells.append((x0, y0))
        if (x0, y0) == (x1, y1):
            return cells
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def stamp_changes(width: int, height: int, x: int, y: int, stamp: Stamp) -> dict[int, int]:
    """Stamp with its top-left corner at (x, y), clipped to the map."""
    out = {}
    for dy in range(stamp.height):
        for dx in range(stamp.width):
            cx, cy = x + dx, y + dy
            if 0 <= cx < width and 0 <= cy < height:
                out[cy * width + cx] = stamp.at(dx, dy)
    return out


def rect_changes(width: int, height: int, x0: int, y0: int, x1: int, y1: int, stamp: Stamp) -> dict[int, int]:
    """Fill the rectangle between two corners with the stamp's pattern, aligned to its top-left."""
    left, top, right, bottom = normalized(x0, y0, x1, y1)
    out = {}
    for cy in range(max(0, top), min(height - 1, bottom) + 1):
        for cx in range(max(0, left), min(width - 1, right) + 1):
            out[cy * width + cx] = stamp.at(cx - left, cy - top)
    return out


def flood_changes(data: list[int], width: int, height: int, x: int, y: int, stamp: Stamp) -> dict[int, int]:
    """Bucket fill: every cell connected to (x, y) that has the same value, filled with the
    stamp's pattern aligned to (x, y). Returns only the cells that actually change."""
    if not (0 <= x < width and 0 <= y < height):
        return {}
    start = y * width + x
    target = data[start]
    out = {}
    seen = {start}
    todo = [(x, y)]
    while todo:
        cx, cy = todo.pop()
        out[cy * width + cx] = stamp.at(cx - x, cy - y)
        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < width and 0 <= ny < height:
                i = ny * width + nx
                if i not in seen and data[i] == target:
                    seen.add(i)
                    todo.append((nx, ny))
    return {i: v for i, v in out.items() if data[i] != v}
