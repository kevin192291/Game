"""Doors: zones on the Objects layer that send the player to a cell on another map (or this one).

A door is a rectangle object with type "door" and these custom properties:

    to_map   string  target map name: its path relative to the maps folder, without ".json".
                     That is exactly what the game's MapLoader::load() takes. "" means this map.
    to_x     int     arrival cell column in the target map
    to_y     int     arrival cell row
    facing   string  direction the player faces on arrival: keep, up, down, left or right
                     ("keep" = the direction they were walking)

    one_way  bool    only written when true: the door deliberately has no door back

The arrival is stored on the door itself, so the game needs nothing else to follow a door.

Doors come in pairs. A door and its "door back" lead to each other's map, and each one puts the
player just in front of the other. Nothing extra is stored for that: two doors are partners when
each one's arrival cell is on or next to the other door (partner_of). The editor keeps pairs in
step: making a door adds its door back, and moving or deleting one updates or deletes the other.

The "maps folder" is the project folder (assets/ in this project), which is also the folder the
game loads maps from. Map names are always relative to it.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .document import MapDocument, MapObject
from .flags import FLAGS

DOOR_TYPE = 'door'
PROP_MAP, PROP_X, PROP_Y, PROP_FACING, PROP_ONE_WAY = 'to_map', 'to_x', 'to_y', 'facing', 'one_way'
LINK_PROPERTIES = (PROP_MAP, PROP_X, PROP_Y, PROP_FACING, PROP_ONE_WAY)
FACINGS = ('keep', 'up', 'down', 'left', 'right')
THIS_MAP = ''
MAX_SCANNED_FILES = 500
MAX_MAP_BYTES = 20_000_000
NO_DOOR_BACK = 'No door back: {where} has no door leading back here next to where the player arrives.'

_SOLID, _WATER, _DAMAGE = (FLAGS[0].mask, FLAGS[1].mask, FLAGS[2].mask)


@dataclass(frozen=True)
class DoorLink:
    map: str        # THIS_MAP or a map name
    x: int          # arrival cell
    y: int
    facing: str = 'keep'
    one_way: bool = False

    @property
    def same_map(self) -> bool:
        return self.map == THIS_MAP

    def properties(self) -> dict:
        out = {PROP_MAP: self.map, PROP_X: self.x, PROP_Y: self.y, PROP_FACING: self.facing}
        if self.one_way:
            out[PROP_ONE_WAY] = True
        return out


@dataclass(frozen=True)
class Issue:
    level: str      # 'error' (can't be used as is) or 'warning' (allowed, but probably a mistake)
    text: str

    @property
    def is_error(self) -> bool:
        return self.level == 'error'


def is_door(obj: MapObject) -> bool:
    return obj.shape == 'rect' and obj.type.strip().lower() == DOOR_TYPE


def link_of(obj: MapObject) -> DoorLink | None:
    """The door's destination, or None if it has none (or a half-typed one)."""
    p = obj.properties
    target, x, y = p.get(PROP_MAP), p.get(PROP_X), p.get(PROP_Y)
    if not isinstance(target, str) or type(x) is not int or type(y) is not int:
        return None
    facing = p.get(PROP_FACING, 'keep')
    return DoorLink(target.strip(), x, y, facing if facing in FACINGS else 'keep', p.get(PROP_ONE_WAY) is True)


def with_link(properties: dict, link: DoorLink) -> dict:
    """`properties` with the link written into it; any other custom properties are kept."""
    out = {k: v for k, v in properties.items() if k not in LINK_PROPERTIES}
    out.update(link.properties())
    return out


def describe(link: DoorLink | None) -> str:
    if link is None:
        return 'no destination yet'
    where = 'this map' if link.same_map else link.map
    facing = '' if link.facing == 'keep' else f', facing {link.facing}'
    return f'{where}, cell {link.x}, {link.y}{facing}'


# --- map names ------------------------------------------------------------------------------

def map_name(path: Path, maps_dir: Path) -> str:
    """'assets/dungeon/cave.json' -> 'dungeon/cave' (relative to maps_dir, '/' separators)."""
    path = Path(path).resolve()
    stem = path.with_name(path.stem) if path.suffix.lower() == '.json' else path
    return Path(os.path.relpath(stem, Path(maps_dir).resolve())).as_posix()


def map_path(name: str, maps_dir: Path) -> Path:
    return (Path(maps_dir) / f'{name}.json').resolve()


def outside_maps_dir(name: str) -> bool:
    return name.startswith('../') or name == '..' or Path(name).is_absolute()


def looks_like_map(path: Path) -> bool:
    """Cheap check that a .json file is a map (so other JSON files in assets/ aren't listed)."""
    try:
        if path.stat().st_size > MAX_MAP_BYTES:
            return False
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeDecodeError):
        return False
    return isinstance(data, dict) and 'width' in data and 'height' in data and ('layers' in data or 'cells' in data)


def find_maps(maps_dir: Path) -> list[tuple[str, Path]]:
    """(name, path) of every map under maps_dir, sorted by name. Hidden folders are skipped."""
    maps_dir = Path(maps_dir)
    found: list[tuple[str, Path]] = []
    if not maps_dir.is_dir():
        return found
    for n, path in enumerate(sorted(maps_dir.rglob('*.json'))):
        if n >= MAX_SCANNED_FILES:
            break
        relative = path.relative_to(maps_dir)
        if any(part.startswith('.') for part in relative.parts):
            continue
        if looks_like_map(path):
            found.append((map_name(path, maps_dir), path.resolve()))
    return sorted(found, key=lambda entry: entry[0].lower())


def unique_door_name(doc: MapDocument, target: str, exclude: MapObject | None = None) -> str:
    stem = 'door_to_' + (Path(target).name.replace(' ', '_') if target else 'here')
    names = {o.name for o in doc.objects.objects if o is not exclude}
    if stem not in names:
        return stem
    n = 2
    while f'{stem}_{n}' in names:
        n += 1
    return f'{stem}_{n}'


# --- geometry -------------------------------------------------------------------------------

def zone_cells(doc: MapDocument, obj_or_rect) -> tuple[int, int, int, int]:
    """Cells (left, top, right, bottom, inclusive) a zone covers. Accepts an object or (x, y, w, h)."""
    x, y, w, h = (obj_or_rect.x, obj_or_rect.y, obj_or_rect.width, obj_or_rect.height) \
        if isinstance(obj_or_rect, MapObject) else obj_or_rect
    tw, th = doc.tile_width, doc.tile_height
    return x // tw, y // th, (x + max(w, 1) - 1) // tw, (y + max(h, 1) - 1) // th


def cell_in_zone(doc: MapDocument, cx: int, cy: int, obj_or_rect) -> bool:
    left, top, right, bottom = zone_cells(doc, obj_or_rect)
    return left <= cx <= right and top <= cy <= bottom


def clamp_zone(doc: MapDocument, left: int, top: int, right: int, bottom: int) -> tuple[int, int, int, int] | None:
    """A cell rectangle cut to the map, as a pixel rectangle (x, y, w, h). None if it's all outside."""
    left, right = max(left, 0), min(right, doc.width - 1)
    top, bottom = max(top, 0), min(bottom, doc.height - 1)
    if left > right or top > bottom:
        return None
    tw, th = doc.tile_width, doc.tile_height
    return left * tw, top * th, (right - left + 1) * tw, (bottom - top + 1) * th


def doors(doc: MapDocument) -> list[MapObject]:
    return [o for o in doc.objects.objects if is_door(o)]


def door_at_cell(doc: MapDocument, cx: int, cy: int, exclude: MapObject | None = None) -> MapObject | None:
    for obj in doors(doc):
        if obj is not exclude and cell_in_zone(doc, cx, cy, obj):
            return obj
    return None


def _overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    """Do two cell rectangles (left, top, right, bottom) share a cell?"""
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def near_zone(doc: MapDocument, obj_or_rect, cx: int, cy: int) -> bool:
    """Is cell (cx, cy) inside the zone or touching it (diagonals count)?"""
    left, top, right, bottom = zone_cells(doc, obj_or_rect)
    return left - 1 <= cx <= right + 1 and top - 1 <= cy <= bottom + 1


def _free(doc: MapDocument, cx: int, cy: int, blocked=(), ignore=()) -> bool:
    """On the map, not solid, and not inside a door (other than `ignore`d ones) or a `blocked` zone."""
    if not doc.in_bounds(cx, cy) or doc.collision.data[doc.index(cx, cy)] & _SOLID:
        return False
    if any(cell_in_zone(doc, cx, cy, zone) for zone in blocked):
        return False
    return not any(obj not in ignore and cell_in_zone(doc, cx, cy, obj) for obj in doors(doc))


def in_front_of(doc: MapDocument, door, blocked=(), ignore=()) -> tuple[int, int, str] | None:
    """The cell just outside `door` (an object or (x, y, w, h)) where the player should appear,
    and the facing that walks away from it: (x, y, facing). None if every side is blocked.

    The cell must be free (see _free; `blocked` zones and `ignore`d doors are for doors that are
    about to be added or moved). A side wins when the opposite side is a wall: off the map
    (a door on the map's edge) or solid (a door in a wall). Otherwise: below, above, left, right.
    """
    left, top, right, bottom = zone_cells(doc, door)
    mid_x, mid_y = (left + right) // 2, (top + bottom) // 2
    sides = ((mid_x, bottom + 1, 'down', (mid_x, top - 1)), (mid_x, top - 1, 'up', (mid_x, bottom + 1)),
             (left - 1, mid_y, 'left', (right + 1, mid_y)), (right + 1, mid_y, 'right', (left - 1, mid_y)))
    best, best_score = None, -1
    for x, y, facing, (bx, by) in sides:
        if not _free(doc, x, y, blocked, ignore):
            continue
        if not doc.in_bounds(bx, by):
            score = 2
        elif doc.collision.data[doc.index(bx, by)] & _SOLID:
            score = 1
        else:
            score = 0
        if score > best_score:
            best, best_score = (x, y, facing), score
    return best


def facing_away_from_door(doc: MapDocument, cx: int, cy: int) -> str:
    """'down' if a door is right above the cell, 'up' if below, and so on; 'keep' if none touches it."""
    for dx, dy, facing in ((0, -1, 'down'), (0, 1, 'up'), (-1, 0, 'right'), (1, 0, 'left')):
        if door_at_cell(doc, cx + dx, cy + dy) is not None:
            return facing
    return 'keep'


def return_doors(target: MapDocument, source_name: str | None) -> list[MapObject]:
    """Doors in `target` that lead to the map called `source_name`."""
    if not source_name:
        return []
    out = []
    for obj in doors(target):
        link = link_of(obj)
        if link is not None and link.map == source_name:
            out.append(obj)
    return out


def leads_back(link: DoorLink, here_name: str | None, same_doc: bool) -> bool:
    """Does `link` (on a door in the target map) lead to the map called here_name?"""
    if link.same_map:
        return same_doc
    return here_name is not None and link.map == here_name


def partner_of(doc: MapDocument, door: MapObject, target: MapDocument, here_name: str | None,
               link: DoorLink | None = None) -> MapObject | None:
    """The door back of `door` (on `doc`, called here_name): a door in `target` (the map `door`
    leads to, which is `doc` itself for a warp) that leads back to `doc`, where each door's
    arrival is on or next to the other door. None if there isn't one."""
    link = link or link_of(door)
    if link is None:
        return None
    same = target is doc
    for other in doors(target):
        if other is door or (same and other.id == door.id):   # (a copy of the door, as it was before an edit)
            continue
        back = link_of(other)
        if back is None or not leads_back(back, here_name, same):
            continue
        if near_zone(target, other, link.x, link.y) and near_zone(doc, door, back.x, back.y):
            return other
    return None


def fit_zone(doc: MapDocument, cx: int, cy: int, width: int, height: int) -> tuple[int, int, int, int]:
    """A width x height cell zone with its top-left at (cx, cy), moved (not cut) to fit on the map,
    as a pixel rectangle (x, y, w, h). Only a zone bigger than the map is made smaller."""
    width, height = max(1, min(width, doc.width)), max(1, min(height, doc.height))
    cx = max(0, min(cx, doc.width - width))
    cy = max(0, min(cy, doc.height - height))
    tw, th = doc.tile_width, doc.tile_height
    return cx * tw, cy * th, width * tw, height * th


def zone_size(doc: MapDocument, obj_or_rect) -> tuple[int, int]:
    """Size of a zone in whole cells."""
    left, top, right, bottom = zone_cells(doc, obj_or_rect)
    return right - left + 1, bottom - top + 1


def arrival_in_front(doc: MapDocument, zone, blocked=(), ignore=()) -> tuple[int, int, str]:
    """in_front_of(), or the middle of the zone itself if every side is blocked (which arrival_issues reports)."""
    spot = in_front_of(doc, zone, blocked, ignore)
    if spot is not None:
        return spot
    left, top, right, bottom = zone_cells(doc, zone)
    return (left + right) // 2, (top + bottom) // 2, 'keep'


def pair_links(doc: MapDocument, zone, here_name: str | None, target: MapDocument, back_zone,
               there_name: str | None, *, door: MapObject | None = None,
               back_door: MapObject | None = None) -> tuple[DoorLink, DoorLink]:
    """Links for a door covering `zone` on `doc` and its door back covering `back_zone` on `target`
    (the same document for a warp): each one puts the player in front of the other.

    door / back_door: the existing objects, if they exist already, so their current positions
    don't count as obstacles (they are about to move)."""
    same = target is doc
    ignore = tuple(o for o in (door, back_door) if o is not None)
    there = arrival_in_front(target, back_zone, [zone] if same else [], ignore)
    here = arrival_in_front(doc, zone, [back_zone] if same else [], ignore)
    out = DoorLink(THIS_MAP if same else (there_name or ''), there[0], there[1], there[2])
    back = DoorLink(THIS_MAP if same else (here_name or ''), here[0], here[1], here[2])
    return out, back


def back_zone_issues(target: MapDocument, back_zone, *, same_map: bool, zone=None,
                     back_door: MapObject | None = None, door: MapObject | None = None) -> list[Issue]:
    """Problems with putting a door back covering `back_zone` on `target`.

    back_door: the existing door being reused or moved as the door back (it may overlap itself)."""
    cells = zone_cells(target, back_zone)
    issues = []
    if same_map and zone is not None and _overlaps(cells, zone_cells(target, zone)):
        issues.append(Issue('error', 'The door back can\'t overlap this door.'))
    for other in doors(target):
        if other is back_door or other is door:
            continue
        if _overlaps(cells, zone_cells(target, other)):
            name = f"'{other.name}'" if other.name else 'another door'
            issues.append(Issue('error', f'The door back would overlap {name}. Click that door to use it as the '
                                         'door back, or pick another spot.'))
            break
    left, top, right, bottom = cells
    if all(target.collision.data[target.index(x, y)] & _SOLID
           for x in range(left, right + 1) for y in range(top, bottom + 1) if target.in_bounds(x, y)):
        issues.append(Issue('warning', 'The door back is on solid cells, so the player can\'t walk into it.'))
    return issues


# --- validation -----------------------------------------------------------------------------

def arrival_issues(target: MapDocument, x: int, y: int, *, same_map: bool = False, source_zone=None,
                   door: MapObject | None = None, ignore=()) -> list[Issue]:
    """Problems with arriving at cell (x, y) of `target`.

    same_map + source_zone: the door being made/edited is on `target` itself, and covers that zone
    (an object or (x, y, w, h)). `door` is the door's own object, so it isn't reported as "another door".
    ignore: doors that are about to move, so where they are now doesn't count.
    """
    if not target.in_bounds(x, y):
        return [Issue('error', f'Cell {x}, {y} is outside the map ({target.width} x {target.height} tiles). '
                               'Was the map made smaller?')]
    issues = []
    if same_map and source_zone is not None and cell_in_zone(target, x, y, source_zone):
        issues.append(Issue('error', 'That cell is inside this door: the player would be sent straight back.'))
    flags = target.collision.data[target.index(x, y)]
    if flags & _SOLID:
        issues.append(Issue('warning', 'That cell is solid: the player would be stuck in it.'))
    if flags & _WATER:
        issues.append(Issue('warning', 'That cell is water.'))
    if flags & _DAMAGE:
        issues.append(Issue('warning', 'That cell hurts the player.'))
    other = next((d for d in doors(target) if cell_in_zone(target, x, y, d) and d not in ignore
                  and not (same_map and d is door)), None)
    if other is not None:
        name = f" '{other.name}'" if other.name else ''
        issues.append(Issue('warning', f'That cell is on door{name}. The game must only fire a door when the player '
                                       'walks into it, or they will bounce straight through it.'))
    return issues


def check_doors(doc: MapDocument, maps_dir: Path, this_path: Path | None,
                load: Callable[[Path], MapDocument]) -> list[tuple[MapObject, list[Issue]]]:
    """Every door in `doc` with its problems (an empty list means it's fine).

    `load` reads another map (normally fileio.load_map). Each target is read once.
    """
    cache: dict[Path, MapDocument | Exception] = {}
    results = []
    this_path = Path(this_path).resolve() if this_path else None
    here_name = map_name(this_path, maps_dir) if this_path else None
    for door in doors(doc):
        link = link_of(door)
        if link is None:
            results.append((door, [Issue('error', 'No destination. Double-click it to choose one.')]))
            continue
        issues = []
        if link.same_map:
            target = doc
        else:
            path = map_path(link.map, maps_dir)
            if outside_maps_dir(link.map):
                issues.append(Issue('warning', f"'{link.map}' is outside the maps folder, where the game looks for maps."))
            if path == this_path:
                target = doc
            elif not path.is_file():
                results.append((door, issues + [Issue('error', f"Map '{link.map}' not found. Was it renamed or deleted?")]))
                continue
            else:
                if path not in cache:
                    try:
                        cache[path] = load(path)
                    except Exception as e:   # any reason the file can't be read is reported, not raised
                        cache[path] = e
                target = cache[path]
                if isinstance(target, Exception):
                    results.append((door, issues + [Issue('error', f"Map '{link.map}' can't be read: {target}")]))
                    continue
        issues += arrival_issues(target, link.x, link.y, same_map=target is doc, source_zone=door, door=door)
        if not link.one_way and not any(i.is_error for i in issues) \
                and partner_of(doc, door, target, here_name, link) is None:
            issues.append(Issue('warning', NO_DOOR_BACK.format(where='this map' if target is doc else f"'{link.map}'")))
        results.append((door, issues))
    return results
