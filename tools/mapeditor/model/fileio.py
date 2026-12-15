"""Reading and writing map JSON files.

Format version 2 (written by this editor):

    {
      "format": "classclass-map", "version": 2,
      "tileset": "tileset.gif",              # relative to the map file
      "music": "town.ogg",                   # a file name; "" for no music
      "width": 20, "height": 15, "tile_width": 16, "tile_height": 16,
      "layers": [                            # draw order, bottom to top
        {"name": "Base", "kind": "base", "visible": true, "locked": false, "tiles": [...]},
        {"name": "Detail", "kind": "detail", ..., "tiles": [...]},     # always right above Base
        {"name": "Decor", "kind": "tiles", ..., "tiles": [...]},
        {"name": "Objects", "kind": "objects", ..., "objects": [
            {"id": 1, "name": "front_door", "type": "door", "x": 152, "y": 224,
             "width": 16, "height": 16, "properties": {"to_map": "overworld", "to_x": 12, "to_y": 9, "facing": "down"}},
            {"id": 2, "name": "", "type": "", "x": 40, "y": 37, "width": 16, "height": 16, "tile": 26, "properties": {}}
        ]},
        {"name": "Collision", "kind": "collision", ..., "flags": [...]}
      ],
      "animations": [{"tile": 49, "frames": [{"tile": 49, "duration": 200}, ...]}],
      "next_object_id": 3,
      "tile_names": [[29, 0, "GRASS"], ...],
      "cells": [[29, 0], ...]
    }

`tiles` and `flags` are row-major, width * height values. They are written one map row per
line so they are readable and diff well. Tile -1 means an empty cell.

`cells` mirrors the Base tile and Collision flags of every cell in the version 1 layout.
The game used to read it; its MapLoader reads `layers` now, so WRITE_LEGACY_CELLS can be
set to False.

Maps written before the Detail layer existed get an empty one when they're read.

Version 1 files (the old Tk editor: `cells` only, no `layers`) are read and converted.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .document import (
    EMPTY_TILE, FIXED_KINDS, MAX_CELLS, MAX_FRAME_MS, MAX_TILE_SIZE,
    Frame, GridLayer, LayerKind, MapDocument, MapObject, ObjectLayer,
)
from .flags import MAX_FLAGS_VALUE

FORMAT_NAME = 'classclass-map'
FORMAT_VERSION = 2
WRITE_LEGACY_CELLS = True


class MapFormatError(ValueError):
    """The file isn't a map this editor can read. The message says why."""


# --- loading ------------------------------------------------------------------------------

def load_map(path: Path) -> MapDocument:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as e:
        raise MapFormatError(f'{path.name} is not valid JSON ({e})') from e
    return document_from_json(data, path)


def document_from_json(data: object, path: Path) -> MapDocument:
    if not isinstance(data, dict):
        raise MapFormatError('the file does not contain a map object')
    version = data.get('version', 1)
    if type(version) is not int or version > FORMAT_VERSION:
        raise MapFormatError(f'{path.name} uses map format {version!r}; this editor reads up to {FORMAT_VERSION}')

    width = _int(data.get('width'), 'width', 1)
    height = _int(data.get('height'), 'height', 1)
    tile_width = _int(data.get('tile_width'), 'tile_width', 1, MAX_TILE_SIZE)
    tile_height = _int(data.get('tile_height'), 'tile_height', 1, MAX_TILE_SIZE)
    if width * height > MAX_CELLS:
        raise MapFormatError(f'{width} x {height} is larger than the {MAX_CELLS:,} cell limit')

    tileset = data.get('tileset')
    if tileset is not None and not isinstance(tileset, str):
        raise MapFormatError('tileset must be a file path')
    doc = MapDocument(width, height, tile_width, tile_height, resolve_tileset(tileset, path.parent))
    doc.format_version = version
    doc.music = _str(data.get('music', ''), 'music')

    if 'layers' in data:
        layers = data['layers']
        if not isinstance(layers, list):
            raise MapFormatError('layers must be a list')
        doc.layers = [_layer_from_json(entry, n, doc.cell_count) for n, entry in enumerate(layers)]
    elif 'cells' in data:
        doc.layers = _layers_from_legacy_cells(data['cells'], doc.cell_count)
    else:
        raise MapFormatError('the map has neither "layers" nor "cells"')

    _add_missing_fixed_layers(doc)
    doc.normalize_order()
    try:
        doc.check()
    except ValueError as e:
        raise MapFormatError(str(e)) from e

    doc.animations = animations_from_json(data.get('animations') or [])
    doc.tile_names = _tile_names_from_json(data.get('tile_names') or [])
    ids = [o.id for o in doc.objects.objects]
    stored_next = data.get('next_object_id', 1)
    doc.next_object_id = max(stored_next if type(stored_next) is int else 1, max(ids, default=0) + 1)
    return doc


def resolve_tileset(stored: str | None, map_dir: Path) -> Path | None:
    """Find the tileset image a map refers to.

    Old maps stored absolute paths from another machine, so after the path as written this
    also tries the file name next to the map and in nearby assets/ folders. If nothing exists,
    returns the path as written (made absolute) so the editor can ask the user to locate it.
    """
    if not stored:
        return None
    written = Path(stored)
    if not written.is_absolute():
        written = map_dir / written
    candidates = [written, map_dir / written.name, map_dir / 'assets' / written.name,
                  map_dir.parent / 'assets' / written.name]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return written.resolve()


def _int(value: object, what: str, lo: int | None = None, hi: int | None = None) -> int:
    # bool is a subclass of int in Python, so check the exact type.
    if type(value) is not int:
        raise MapFormatError(f'{what} must be a whole number, got {value!r}')
    if (lo is not None and value < lo) or (hi is not None and value > hi):
        bounds = f'at least {lo}' if hi is None else f'between {lo} and {hi}'
        raise MapFormatError(f'{what} must be {bounds}, got {value}')
    return value


def _str(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise MapFormatError(f'{what} must be text, got {value!r}')
    return value


def _bool(value: object, what: str) -> bool:
    if not isinstance(value, bool):
        raise MapFormatError(f'{what} must be true or false, got {value!r}')
    return value


def _grid(values: object, what: str, count: int, lo: int, hi: int) -> list[int]:
    if not isinstance(values, list) or len(values) != count:
        size = len(values) if isinstance(values, list) else 'no'
        raise MapFormatError(f'{what} has {size} values, expected {count}')
    for v in values:
        if type(v) is not int or not lo <= v <= hi:
            raise MapFormatError(f'{what} contains {v!r}; values must be whole numbers from {lo} to {hi}')
    return list(values)


def _layer_from_json(entry: object, n: int, cells: int):
    if not isinstance(entry, dict):
        raise MapFormatError(f'layer {n} is not an object')
    try:
        kind = LayerKind(entry.get('kind'))
    except ValueError:
        raise MapFormatError(f'layer {n} has unknown kind {entry.get("kind")!r}') from None
    name = _str(entry.get('name', kind.value.title()), f'layer {n} name')
    where = f"layer {n} ('{name}')"
    visible = _bool(entry.get('visible', True), f'{where} visible')
    locked = _bool(entry.get('locked', False), f'{where} locked')
    if kind is LayerKind.OBJECTS:
        objects = entry.get('objects', [])
        if not isinstance(objects, list):
            raise MapFormatError(f'{where} objects must be a list')
        return ObjectLayer(name, [_object_from_json(o, f'{where} object {i}') for i, o in enumerate(objects)],
                           visible, locked)
    if kind is LayerKind.COLLISION:
        data = _grid(entry.get('flags'), f'{where} flags', cells, 0, MAX_FLAGS_VALUE)
    else:
        data = _grid(entry.get('tiles'), f'{where} tiles', cells, EMPTY_TILE, 2**31 - 1)
    return GridLayer(name, kind, data, visible, locked)


def _object_from_json(entry: object, where: str) -> MapObject:
    if not isinstance(entry, dict):
        raise MapFormatError(f'{where} is not an object')
    tile = entry.get('tile')
    properties = entry.get('properties', {})
    if not isinstance(properties, dict):
        raise MapFormatError(f'{where} properties must be an object')
    for key, value in properties.items():
        if not isinstance(value, (str, int, float, bool)):
            raise MapFormatError(f'{where} property {key!r} must be text, a number or true/false')
    return MapObject(
        id=_int(entry.get('id'), f'{where} id', 1),
        x=_int(entry.get('x'), f'{where} x'),
        y=_int(entry.get('y'), f'{where} y'),
        width=_int(entry.get('width', 0), f'{where} width', 0),
        height=_int(entry.get('height', 0), f'{where} height', 0),
        name=_str(entry.get('name', ''), f'{where} name'),
        type=_str(entry.get('type', ''), f'{where} type'),
        tile=None if tile is None else _int(tile, f'{where} tile', 0),
        properties=dict(properties),
    )


def _layers_from_legacy_cells(cells: object, count: int) -> list:
    if not isinstance(cells, list) or len(cells) != count:
        raise MapFormatError(f'cells has {len(cells) if isinstance(cells, list) else "no"} entries, expected {count}')
    tiles, flags = [], []
    for cell in cells:
        if not (isinstance(cell, list) and len(cell) == 2 and all(type(v) is int for v in cell)
                and cell[0] >= EMPTY_TILE and 0 <= cell[1] <= MAX_FLAGS_VALUE):
            raise MapFormatError(f'invalid cell {cell!r}; expected [tile id, flags]')
        tiles.append(cell[0])
        flags.append(cell[1])
    return [GridLayer('Base', LayerKind.BASE, tiles), GridLayer('Detail', LayerKind.DETAIL, [EMPTY_TILE] * count),
            ObjectLayer(), GridLayer('Collision', LayerKind.COLLISION, flags)]


def _add_missing_fixed_layers(doc: MapDocument) -> None:
    present = {layer.kind for layer in doc.layers}
    if LayerKind.BASE not in present:
        doc.layers.insert(0, GridLayer('Base', LayerKind.BASE, [EMPTY_TILE] * doc.cell_count))
    if LayerKind.DETAIL not in present:   # normalize_order() puts it right above Base
        doc.layers.insert(1, GridLayer('Detail', LayerKind.DETAIL, [EMPTY_TILE] * doc.cell_count))
    if LayerKind.OBJECTS not in present:
        doc.layers.insert(len(doc.layers) - (LayerKind.COLLISION in present), ObjectLayer())
    if LayerKind.COLLISION not in present:
        doc.layers.append(GridLayer('Collision', LayerKind.COLLISION, [0] * doc.cell_count))


def animations_from_json(entries: object) -> dict[int, list[Frame]]:
    """The "animations" list of a map or tile properties file. Raises MapFormatError."""
    if not isinstance(entries, list):
        raise MapFormatError('animations must be a list')
    out = {}
    for n, entry in enumerate(entries):
        if not isinstance(entry, dict) or not isinstance(entry.get('frames'), list) or not entry['frames']:
            raise MapFormatError(f'animation {n} needs a tile and a non-empty frames list')
        base = _int(entry.get('tile'), f'animation {n} tile', 0)
        frames = []
        for frame in entry['frames']:
            if not isinstance(frame, dict):
                raise MapFormatError(f'animation for tile {base} has an invalid frame {frame!r}')
            frames.append(Frame(_int(frame.get('tile'), f'animation {base} frame tile', 0),
                                _int(frame.get('duration'), f'animation {base} frame duration', 1, MAX_FRAME_MS)))
        out[base] = frames
    return out


def _tile_names_from_json(entries: object) -> dict[tuple[int, int], str]:
    out = {}
    if isinstance(entries, list):
        for entry in entries:
            if (isinstance(entry, list) and len(entry) == 3 and type(entry[0]) is int
                    and type(entry[1]) is int and isinstance(entry[2], str)):
                out[(entry[0], entry[1])] = entry[2]
    return out


# --- saving -------------------------------------------------------------------------------

def save_map(doc: MapDocument, path: Path) -> None:
    """Write atomically: a failed save never leaves a half-written map behind."""
    path = Path(path)
    text = map_to_json_text(doc, path.parent)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(text, encoding='utf-8')
    os.replace(tmp, path)


def map_to_json_text(doc: MapDocument, map_dir: Path) -> str:
    grids: list[tuple[list, object]] = []

    def grid(values: list, fmt) -> str:
        """Stand-in for a grid. Swapped for a row-per-line array after json.dumps."""
        grids.append((values, fmt))
        return f'@@GRID{len(grids) - 1}@@'

    layers = []
    for layer in doc.layers:
        entry = {'name': layer.name, 'kind': layer.kind.value, 'visible': layer.visible, 'locked': layer.locked}
        if layer.kind is LayerKind.OBJECTS:
            entry['objects'] = [_object_to_json(o) for o in layer.objects]
        elif layer.kind is LayerKind.COLLISION:
            entry['flags'] = grid(layer.data, _aligned(layer.data))
        else:
            entry['tiles'] = grid(layer.data, _aligned(layer.data))
        layers.append(entry)

    out = {
        'format': FORMAT_NAME,
        'version': FORMAT_VERSION,
        'tileset': _relative_path(doc.tileset, map_dir),
        'music': doc.music,
        'width': doc.width,
        'height': doc.height,
        'tile_width': doc.tile_width,
        'tile_height': doc.tile_height,
        'layers': layers,
        'animations': animations_to_json(doc.animations),
        'next_object_id': doc.next_object_id,
        'tile_names': [[tile, flags, name] for (tile, flags), name in sorted(doc.tile_names.items())],
    }
    if WRITE_LEGACY_CELLS:
        pairs = list(zip(doc.base.data, doc.collision.data))
        tile_w = max(len(str(t)) for t, _ in pairs)
        flag_w = max(len(str(f)) for _, f in pairs)
        out['cells'] = grid(pairs, lambda p: f'[{p[0]:>{tile_w}}, {p[1]:>{flag_w}}]')

    text = json.dumps(out, indent=2)

    def expand(match: re.Match) -> str:
        indent, prefix, n = match.group(1), match.group(2), int(match.group(3))
        values, fmt = grids[n]
        rows = [values[i:i + doc.width] for i in range(0, len(values), doc.width)]
        body = ',\n'.join(indent + '  ' + ', '.join(fmt(v) for v in row) for row in rows)
        return f'{indent}{prefix}[\n{body}\n{indent}]'

    return re.sub(r'^( *)(.*?)"@@GRID(\d+)@@"', expand, text, flags=re.M) + '\n'


def animations_to_json(animations: dict[int, list[Frame]]) -> list[dict]:
    return [{'tile': tile, 'frames': [{'tile': f.tile, 'duration': f.duration} for f in frames]}
            for tile, frames in sorted(animations.items())]


def _aligned(values: list[int]):
    width = max((len(str(v)) for v in values), default=1)
    return lambda v: f'{v:>{width}}'


def _relative_path(path: Path | None, base: Path) -> str | None:
    if path is None:
        return None
    try:
        return Path(os.path.relpath(Path(path).resolve(), Path(base).resolve())).as_posix()
    except ValueError:  # different drive on Windows
        return Path(path).resolve().as_posix()


def _object_to_json(obj: MapObject) -> dict:
    out = {'id': obj.id, 'name': obj.name, 'type': obj.type, 'x': obj.x, 'y': obj.y,
           'width': obj.width, 'height': obj.height}
    if obj.tile is not None:
        out['tile'] = obj.tile
    out['properties'] = dict(obj.properties)
    return out


__all__ = ['FORMAT_VERSION', 'WRITE_LEGACY_CELLS', 'MapFormatError', 'load_map', 'save_map',
           'document_from_json', 'map_to_json_text', 'resolve_tileset', 'FIXED_KINDS',
           'animations_from_json', 'animations_to_json']
