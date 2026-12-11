"""C++ snippet export: the Base layer + Collision flags as a `std::vector<Tile>` using the
named constants from src/tile.hpp (the editor's original export, kept for hand-written levels).
The game itself loads the JSON map, so this is optional."""
from __future__ import annotations

import json
import re

from .document import MapDocument
from .flags import FLAGS

_COMMENTS = re.compile(r'/\*.*?\*/|//[^\n]*', re.S)
_TILE_DECL = re.compile(r'\bTile\s+(\w+)\s*(?:=\s*)?\{\s*(-?\d+)\s*(?:,\s*([^}]+))?\}\s*;')
IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z_0-9]*')


def parse_tile_names(source: str) -> dict[tuple[int, int], str]:
    """Find `Tile NAME{id, FLAG | FLAG};` declarations. Returns {(id, flags): NAME}."""
    found = {}
    by_name = {f.cpp_name: f.mask for f in FLAGS}
    for name, tile, expr in _TILE_DECL.findall(_COMMENTS.sub('', source)):
        flags = 0
        for part in (expr.split('|') if expr else []):
            part = part.strip()
            if part in by_name:
                flags |= by_name[part]
            elif part not in ('TILE_NONE', '0'):
                break  # an expression we don't understand: skip this declaration
        else:
            found[(int(tile), flags)] = name
    return found


def used_pairs(doc: MapDocument) -> list[tuple[int, int]]:
    """Every distinct (Base tile, Collision flags) combination on the map."""
    return sorted(set(zip(doc.base.data, doc.collision.data)))


def level_snippet(doc: MapDocument, names: dict[tuple[int, int], str], tileset_file: str) -> str:
    """The C++ code. Raises KeyError if a pair in use has no name."""
    rows = []
    for y in range(doc.height):
        row = zip(doc.base.data[y * doc.width:(y + 1) * doc.width], doc.collision.data[y * doc.width:(y + 1) * doc.width])
        rows.append('    ' + ', '.join(names[pair] for pair in row) + ',')
    return ('const std::vector<Tile> level = {\n' + '\n'.join(rows) + '\n};\n\n'
            'TileMap map;\n'
            f'if (!map.load({json.dumps("assets/" + tileset_file)}, {{{doc.tile_width}, {doc.tile_height}}}, '
            f'level, {{{doc.width}, {doc.height}}}))\n{{\n    return 1;\n}}\n')
