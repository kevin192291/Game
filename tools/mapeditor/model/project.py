"""A project: the maps folder, plus world.json, which places every map in one big world.

The project folder is the folder the game loads maps from (assets/ here). Every map file in it,
including subfolders, belongs to the project. world.json sits next to the maps:

    {
      "format": "classclass-world", "version": 1,
      "name": "assets",
      "maps": [
        {"map": "house1",       "x": 0,   "y": 0, "width": 320, "height": 240},
        {"map": "house1-room2", "x": 320, "y": 0, "width": 320, "height": 240}
      ]
    }

"map" is the name MapLoader::load() takes. x, y, width and height are world pixels: the map's
top-left corner and its size. Maps whose edges touch are neighbours, which is where the game
can scroll from one map to the next. Maps that touch nothing (house interiors, caves) are only
reached through doors. width and height are written for the game's convenience; the editor
keeps them up to date when maps are saved.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

WORLD_FILE = 'world.json'
FORMAT_NAME = 'classclass-world'
FORMAT_VERSION = 1
GAP = 48            # world pixels between maps that are placed automatically
MAX_COORD = 10_000_000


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

        Maps that have no position yet are placed (and remembered) in a row below the others.
        Maps that aren't in `sizes` (deleted files) are left out but keep their position, in
        case the file comes back."""
        new = sorted((n for n in sizes if n not in self.positions), key=str.lower)
        if new:
            placed = [Placement(n, *self.positions[n], *sizes[n]) for n in sizes if n in self.positions]
            x = min((p.x for p in placed), default=0)
            y = max((p.bottom for p in placed), default=-GAP) + GAP
            for name in new:
                self.positions[name] = (x, y)
                x += sizes[name][0] + GAP
        return [Placement(n, *self.positions[n], *sizes[n]) for n in sorted(sizes, key=str.lower)]

    def move(self, name: str, x: int, y: int) -> None:
        self.positions[name] = (int(x), int(y))

    # --- saving -----------------------------------------------------------------------------
    def to_json_text(self, sizes: dict[str, tuple[int, int]]) -> str:
        """world.json for the maps in `sizes`. Remembered sizes are updated to match."""
        self.sizes = dict(sizes)
        entries = [{'map': p.name, 'x': p.x, 'y': p.y, 'width': p.width, 'height': p.height}
                   for p in self.placements(sizes)]
        lines = ',\n'.join('    ' + json.dumps(e) for e in entries)
        head = json.dumps({'format': FORMAT_NAME, 'version': FORMAT_VERSION, 'name': self.name})[:-1]
        return f'{head},\n  "maps": [\n{lines}\n  ]\n}}\n' if entries else f'{head}, "maps": []}}\n'

    def save(self, sizes: dict[str, tuple[int, int]]) -> None:
        """Write world.json (through a temporary file, so a crash can't leave half a file)."""
        text = self.to_json_text(sizes)
        tmp = self.path.with_name(self.path.name + '.tmp')
        tmp.write_text(text, encoding='utf-8')
        tmp.replace(self.path)

    def needs_saving(self, sizes: dict[str, tuple[int, int]]) -> bool:
        """True if world.json is missing or out of date for these maps (new, resized or removed maps)."""
        return not self.path.is_file() or self.sizes != sizes or any(n not in self.positions for n in sizes)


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
    """Position for a map being dragged to (x, y): on the grid, and pulled against the edges of
    `others` that are within `threshold` pixels, so maps line up edge to edge."""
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
