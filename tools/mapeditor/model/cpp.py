"""C++ snippet export: the Base layer + collision flags as a `std::vector<Tile>` using the
named constants from src/tile.hpp (the editor's original export, kept for hand-written levels).
The game itself loads the JSON map, so this is optional.

A snippet doesn't go through MapLoader, so it can't read the tileset's tile properties: each
cell's flags here already include its tiles' (MapDocument.cell_flags). If the Detail layer has
tiles, they're a second list of tile ids, drawn over `level`."""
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
    """Every distinct (Base tile, collision flags) combination on the map."""
    return sorted(set(zip(doc.base.data, doc.cell_flags())))


def level_snippet(doc: MapDocument, names: dict[tuple[int, int], str], tileset_file: str) -> str:
    """The C++ code. Raises KeyError if a pair in use has no name."""
    rows, flags = [], doc.cell_flags()
    for y in range(doc.height):
        row = zip(doc.base.data[y * doc.width:(y + 1) * doc.width], flags[y * doc.width:(y + 1) * doc.width])
        rows.append('    ' + ', '.join(names[pair] for pair in row) + ',')
    code = 'const std::vector<Tile> level = {\n' + '\n'.join(rows) + '\n};\n\n'
    detail = doc.detail.data
    extra = ''
    if any(t >= 0 for t in detail):
        width = max(len(str(t)) for t in detail)
        lines = ['    ' + ', '.join(f'{t:>{width}}' for t in detail[y * doc.width:(y + 1) * doc.width]) + ','
                 for y in range(doc.height)]
        code += '// The Detail layer, drawn over the level (-1: nothing).\n'
        code += 'const std::vector<int> detail = {\n' + '\n'.join(lines) + '\n};\n\n'
        extra = ', {}, detail'
    return (code + 'TileMap map;\n'
            f'if (!map.load({json.dumps("assets/" + tileset_file)}, {{{doc.tile_width}, {doc.tile_height}}}, '
            f'level, {{{doc.width}, {doc.height}}}{extra}))\n{{\n    return 1;\n}}\n')
