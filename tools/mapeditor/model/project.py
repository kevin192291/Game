"""A project: the maps folder, plus world.json, which places every map in one big world grid.

The project folder is the folder the game loads maps from (assets/ here). Every map file in it,
including subfolders, belongs to the project. world.json sits next to the maps:

    {
      "format": "classclass-world", "version": 1,
      "name": "assets", "cell_width": 320, "cell_height": 240,
      "maps": [
        {"map": "house1",       "x": 0,   "y": 0, "width": 320, "height": 240, "col": 0, "row": 0},
        {"map": "house1-room2", "x": 320, "y": 0, "width": 320, "height": 240, "col": 1, "row": 0}
      ]
    }

The world is a grid of cells, each cell_width x cell_height pixels (one screen of the game).
Cell (col, row) has its top-left corner at (col * cell_width, row * cell_height); col and row
can be negative. A map on the grid has its top-left corner on a cell corner, and "col"/"row"
say which cell. A map bigger than a cell covers the cells to its right and below it. A map off
the grid (moved with Shift, or placed by an older editor) has no "col"/"row".

"map" is the name MapLoader::load() takes. x, y, width and height are world pixels: the map's
top-left corner and its size. Maps whose edges touch are neighbours, which is where the game
can scroll from one map to the next. Maps that touch nothing (house interiors, caves) are only
reached through doors. width and height are written for the game's convenience; the editor
keeps them up to date when maps are saved.
"""
from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

WORLD_FILE = 'world.json'
FORMAT_NAME = 'classclass-world'
FORMAT_VERSION = 1
MAX_COORD = 10_000_000
MAX_CELL = 65_536
DEFAULT_CELL = (320, 240)   # one screen: 20 x 15 tiles of 16 px, the New Map default


class WorldFormatError(ValueError):
    """world.json can't be read. The message says why."""


class Placement(NamedTuple):
    """A map's rectangle in the world, in pixels."""
    name: str
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height


@dataclass
class Project:
    folder: Path
    name: str = ''
    positions: dict[str, tuple[int, int]] = field(default_factory=dict)
    sizes: dict[str, tuple[int, int]] = field(default_factory=dict)   # as last written, in pixels
    cell: tuple[int, int] | None = None     # grid cell size in pixels; None until the first placements() call
    cell_in_file: tuple[int, int] | None = field(default=None, repr=False)

    @property
    def path(self) -> Path:
        return self.folder / WORLD_FILE

    @classmethod
    def load(cls, folder: Path) -> Project:
        """The project in `folder`. A folder without world.json is a new, empty project."""
        folder = Path(folder).resolve()
        project = cls(folder, folder.name)
        path = project.path
        if not path.is_file():
            return project
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, UnicodeDecodeError) as e:
            raise WorldFormatError(f'cannot read {path.name}: {e}') from e
        except ValueError as e:
            raise WorldFormatError(f'{path.name} is not valid JSON ({e})') from e
        if not isinstance(data, dict) or not isinstance(data.get('maps', []), list):
            raise WorldFormatError(f'{path.name} is not a world file')
        version = data.get('version', 1)
        if type(version) is not int or version > FORMAT_VERSION:
            raise WorldFormatError(f'{path.name} uses world format {version!r}; this editor reads up to {FORMAT_VERSION}')
        if isinstance(data.get('name'), str) and data['name'].strip():
            project.name = data['name'].strip()
        if 'cell_width' in data or 'cell_height' in data:
            cell = data.get('cell_width'), data.get('cell_height')
            if any(type(v) is not int or not 0 < v <= MAX_CELL for v in cell):
                raise WorldFormatError(f'{path.name}: cell_width and cell_height must be whole numbers from 1 to '
                                       f'{MAX_CELL}')
            project.cell = project.cell_in_file = cell
        for n, entry in enumerate(data.get('maps', [])):
            if not isinstance(entry, dict) or not isinstance(entry.get('map'), str):
                raise WorldFormatError(f'{path.name}: maps[{n}] needs a "map" name')
            values = [entry.get(k, 0) for k in ('x', 'y', 'width', 'height')]
            if any(type(v) is not int or abs(v) > MAX_COORD for v in values):
                raise WorldFormatError(f'{path.name}: maps[{n}] x, y, width and height must be whole numbers')
            x, y, w, h = values
            project.positions[entry['map']] = (x, y)
            project.sizes[entry['map']] = (w, h)
        return project

    # --- layout -----------------------------------------------------------------------------
    def placements(self, sizes: dict[str, tuple[int, int]]) -> list[Placement]:
        """Where each map in `sizes` ({name: (width, height) in pixels}) is in the world.

        The first call decides the grid's cell size if world.json didn't have one. Maps that have
        no position yet are placed (and remembered) in free cells, in a row below the others with
        an empty cell between them, so they aren't anyone's neighbour until you move them. Maps
        that aren't in `sizes` (deleted files) are left out but keep their position, in case the
        file comes back."""
        if self.cell is None:
            self.cell = default_cell(sizes)
        new = sorted((n for n in sizes if n not in self.positions), key=str.lower)
        if new:
            cw, ch = self.cell
            placed = [Placement(n, *self.positions[n], *sizes[n]) for n in sizes if n in self.positions]
            col = min((p.x // cw for p in placed), default=0)
            row = max((-(-p.bottom // ch) + 1 for p in placed), default=0)   # one empty row below the lowest map
            for name in new:
                self.positions[name] = (col * cw, row * ch)
                col += span(*sizes[name], self.cell)[0] + 1
        return [Placement(n, *self.positions[n], *sizes[n]) for n in sorted(sizes, key=str.lower)]

    def move(self, name: str, x: int, y: int) -> None:
        self.positions[name] = (int(x), int(y))

    # --- saving -----------------------------------------------------------------------------
    def to_json_text(self, sizes: dict[str, tuple[int, int]]) -> str:
        """world.json for the maps in `sizes`. Remembered sizes are updated to match."""
        self.sizes = dict(sizes)
        placements = self.placements(sizes)          # decides the cell size, if it isn't yet
        entries = []
        for p in placements:
            entry = {'map': p.name, 'x': p.x, 'y': p.y, 'width': p.width, 'height': p.height}
            cell = cell_of(p, self.cell)
            if cell is not None:
                entry['col'], entry['row'] = cell
            entries.append(entry)
        lines = ',\n'.join('    ' + json.dumps(e) for e in entries)
        head = json.dumps({'format': FORMAT_NAME, 'version': FORMAT_VERSION, 'name': self.name,
                           'cell_width': self.cell[0], 'cell_height': self.cell[1]})[:-1]
        return f'{head},\n  "maps": [\n{lines}\n  ]\n}}\n' if entries else f'{head}, "maps": []}}\n'

    def save(self, sizes: dict[str, tuple[int, int]]) -> None:
        """Write world.json (through a temporary file, so a crash can't leave half a file)."""
        text = self.to_json_text(sizes)
        tmp = self.path.with_name(self.path.name + '.tmp')
        tmp.write_text(text, encoding='utf-8')
        tmp.replace(self.path)
        self.cell_in_file = self.cell

    def needs_saving(self, sizes: dict[str, tuple[int, int]]) -> bool:
        """True if world.json is missing or out of date for these maps (new, resized or removed maps,
        or no grid cell size yet)."""
        return (not self.path.is_file() or self.sizes != sizes or any(n not in self.positions for n in sizes)
                or self.cell is None or self.cell != self.cell_in_file)


# --- the grid -------------------------------------------------------------------------------------

def default_cell(sizes: dict[str, tuple[int, int]]) -> tuple[int, int]:
    """The cell size for a project that has none yet: its most common map size (one map, one screen)."""
    counts = Counter(sizes[n] for n in sorted(sizes, key=str.lower) if min(sizes[n]) > 0)
    return counts.most_common(1)[0][0] if counts else DEFAULT_CELL


def cell_of(p: Placement, cell: tuple[int, int]) -> tuple[int, int] | None:
    """(col, row) of the cell whose corner the map's top-left is on. None if it's off the grid."""
    cw, ch = cell
    if p.x % cw or p.y % ch:
        return None
    return p.x // cw, p.y // ch


def cell_at(x: float, y: float, cell: tuple[int, int]) -> tuple[int, int]:
    """(col, row) of the cell that contains the world point (x, y)."""
    return math.floor(x / cell[0]), math.floor(y / cell[1])


def span(width: int, height: int, cell: tuple[int, int]) -> tuple[int, int]:
    """How many cells (across, down) a map of this size covers."""
    return max(1, -(-width // cell[0])), max(1, -(-height // cell[1]))


def snap_to_cell(x: float, y: float, cell: tuple[int, int]) -> tuple[int, int]:
    """The cell corner nearest to (x, y), for a map being dragged."""
    cw, ch = cell
    return math.floor(x / cw + 0.5) * cw, math.floor(y / ch + 0.5) * ch


def occupied_cells(placements: list[Placement], cell: tuple[int, int]) -> set[tuple[int, int]]:
    """Every cell that some map covers, even partly."""
    cw, ch = cell
    out = set()
    for p in placements:
        if p.width <= 0 or p.height <= 0:
            continue
        for col in range(p.x // cw, -(-p.right // cw)):
            for row in range(p.y // ch, -(-p.bottom // ch)):
                out.add((col, row))
    return out


def _overlaps(x: int, y: int, width: int, height: int, others: list[Placement]) -> bool:
    return any(x < o.right and o.x < x + width and y < o.bottom and o.y < y + height for o in others)


def nearest_free_cell(width: int, height: int, x: float, y: float, others: list[Placement],
                      cell: tuple[int, int]) -> tuple[int, int]:
    """The cell corner nearest to (x, y) where a map of this size overlaps none of `others`."""
    cw, ch = cell
    c0, r0 = math.floor(x / cw + 0.5), math.floor(y / ch + 0.5)
    for reach in (8, 32, 128):
        candidates = [(c0 + dc, r0 + dr) for dc in range(-reach, reach + 1) for dr in range(-reach, reach + 1)]
        candidates.sort(key=lambda c: (math.hypot(c[0] * cw - x, c[1] * ch - y), c[1], c[0]))
        for col, row in candidates:
            if not _overlaps(col * cw, row * ch, width, height, others):
                return col * cw, row * ch
    # A world so full that nothing nearby is free: put it below everything.
    bottom = max((o.bottom for o in others), default=0)
    return c0 * cw, -(-bottom // ch) * ch


def align_to_grid(placements: list[Placement], cell: tuple[int, int]) -> dict[str, tuple[int, int]]:
    """New positions for the maps that are off the grid: each goes to the nearest cell where it
    overlaps no other map. Maps already on the grid stay where they are."""
    fixed = [p for p in placements if cell_of(p, cell) is not None]
    moving = sorted((p for p in placements if cell_of(p, cell) is None), key=lambda p: (p.y, p.x, p.name.lower()))
    out = {}
    for p in moving:
        x, y = nearest_free_cell(p.width, p.height, p.x, p.y, fixed, cell)
        out[p.name] = (x, y)
        fixed.append(p._replace(x=x, y=y))
    return out


def regrid(placements: list[Placement], old: tuple[int, int], new: tuple[int, int]) -> dict[str, tuple[int, int]]:
    """New positions when the cell size changes from `old` to `new`: maps on the grid keep their
    (col, row). Maps off the grid stay where they are."""
    out = {}
    for p in placements:
        cell = cell_of(p, old)
        if cell is not None:
            position = (cell[0] * new[0], cell[1] * new[1])
            if position != (p.x, p.y):
                out[p.name] = position
    return out


# --- geometry, for the world view and the game --------------------------------------------------

def seams(placements: list[Placement]) -> list[tuple[str, str, int, int, int, int]]:
    """Edges where two maps touch: (map a, map b, x1, y1, x2, y2). The player can walk across these."""
    out = []
    for i, a in enumerate(placements):
        for b in placements[i + 1:]:
            for left, right in ((a, b), (b, a)):
                if left.right == right.x:
                    top, bottom = max(a.y, b.y), min(a.bottom, b.bottom)
                    if bottom > top:
                        out.append((left.name, right.name, right.x, top, right.x, bottom))
            for upper, lower in ((a, b), (b, a)):
                if upper.bottom == lower.y:
                    left_x, right_x = max(a.x, b.x), min(a.right, b.right)
                    if right_x > left_x:
                        out.append((upper.name, lower.name, left_x, lower.y, right_x, lower.y))
    return out


def neighbours(placements: list[Placement], name: str, margin: tuple[int, int]) -> list[Placement]:
    """The maps that come within `margin` (x, y pixels) of the map called `name`: on the world grid, the
    eight around it (left, right, above, below and the four corners). Maps that overlap it are left out."""
    me = next((p for p in placements if p.name == name), None)
    if me is None:
        return []
    mx, my = margin
    left, top, right, bottom = me.x - mx, me.y - my, me.right + mx, me.bottom + my
    return [p for p in placements
            if p.name != name and p.x < right and left < p.right and p.y < bottom and top < p.bottom
            and not (p.x < me.right and me.x < p.right and p.y < me.bottom and me.y < p.bottom)]


def overlapping(placements: list[Placement]) -> set[str]:
    """Names of maps that overlap another map (which makes the world ambiguous)."""
    out = set()
    for i, a in enumerate(placements):
        for b in placements[i + 1:]:
            if a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom:
                out.update((a.name, b.name))
    return out


def snap(x: float, y: float, width: int, height: int, others: list[Placement], threshold: float,
         grid: tuple[int, int] = (1, 1)) -> tuple[int, int]:
    """Position for a map being dragged freely (Shift) to (x, y): on the tile grid, and pulled
    against the edges of `others` that are within `threshold` pixels, so maps line up edge to edge."""
    gx, gy = max(1, grid[0]), max(1, grid[1])
    sx, sy = round(x / gx) * gx, round(y / gy) * gy

    def best(value, candidates):
        close = [c for c in candidates if abs(c - value) <= threshold]
        return min(close, key=lambda c: abs(c - value)) if close else None

    # Only maps close enough to touch pull on an edge (not every map lined up far away).
    near = [o for o in others if o.x - threshold <= x + width and x <= o.right + threshold
            and o.y - threshold <= y + height and y <= o.bottom + threshold]
    xs = [c for o in near for c in (o.right, o.x - width, o.x, o.right - width)]
    ys = [c for o in near for c in (o.bottom, o.y - height, o.y, o.bottom - height)]
    bx, by = best(x, xs), best(y, ys)
    return (bx if bx is not None else sx), (by if by is not None else sy)
