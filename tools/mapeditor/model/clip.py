"""Copying a rectangle of cells, from one map or to another.

A copy takes the selected cells of every visible grid layer: Base, Detail, the tile layers and the
Collision layer. Hiding a layer leaves it out. Pasting puts each copied grid into the same layer of
the map it lands on (Base into Base, Collision into Collision, a tile layer into the tile layer with
the same name), and the pasted cells then match the copied ones exactly, empty cells included. Layers
that weren't copied don't change. Objects (doors, tile objects) aren't copied.

Tile ids only mean the same picture when both maps use the same tileset image; tileset_note() says
when they don't.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .document import GridLayer, LayerKind, MapDocument


@dataclass(frozen=True)
class ClipLayer:
    kind: LayerKind
    name: str
    values: tuple[int, ...]   # width * height values, row by row: tile ids, or flags for Collision


@dataclass(frozen=True)
class CellClip:
    width: int
    height: int
    layers: tuple[ClipLayer, ...]   # bottom to top, as they were on the map
    source: str                     # the map it was copied from, for messages
    tileset: Path | None
    tile_width: int
    tile_height: int

    @property
    def layer_names(self) -> list[str]:
        return [layer.name for layer in self.layers]


def clamp_rect(doc: MapDocument, rect: tuple[int, int, int, int]) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom), inclusive, cut to the map. None if nothing of it is on the map."""
    left, top, right, bottom = max(0, rect[0]), max(0, rect[1]), min(doc.width - 1, rect[2]), min(doc.height - 1, rect[3])
    return (left, top, right, bottom) if left <= right and top <= bottom else None


def copy_cells(doc: MapDocument, rect: tuple[int, int, int, int], source: str = '') -> CellClip | None:
    """The cells in `rect` (left, top, right, bottom, inclusive) of every visible grid layer.
    None if the rectangle is off the map or no grid layer is visible."""
    rect = clamp_rect(doc, rect)
    if rect is None:
        return None
    left, top, right, bottom = rect
    layers = tuple(
        ClipLayer(layer.kind, layer.name,
                  tuple(layer.data[y * doc.width + x] for y in range(top, bottom + 1) for x in range(left, right + 1)))
        for layer in doc.layers if layer.is_grid and layer.visible)
    if not layers:
        return None
    return CellClip(right - left + 1, bottom - top + 1, layers, source, doc.tileset, doc.tile_width, doc.tile_height)


def matching_layer(doc: MapDocument, kind: LayerKind, name: str) -> GridLayer | None:
    """The layer on `doc` that matches a layer of another map: the one of the same kind (Base, Detail,
    Collision), or for a tile layer, the tile layer with the same name. None if `doc` has no such layer."""
    if kind is LayerKind.TILES:
        return next((l for l in doc.layers if l.kind is LayerKind.TILES and l.name == name), None)
    return doc.layer_of(kind)


def target_layer(doc: MapDocument, layer: ClipLayer) -> GridLayer | None:
    """Where a copied layer goes on `doc` (see matching_layer)."""
    return matching_layer(doc, layer.kind, layer.name)


def paste_changes(doc: MapDocument, clip: CellClip, x: int, y: int) -> dict[GridLayer, dict[int, int]]:
    """{target layer: {cell index: value}} for the clip with its top-left cell at (x, y), cut to the map.
    Copied layers with no target on this map are left out (see missing_layers)."""
    out = {}
    for layer in clip.layers:
        target = target_layer(doc, layer)
        if target is None:
            continue
        cells = {}
        for dy in range(clip.height):
            for dx in range(clip.width):
                cx, cy = x + dx, y + dy
                if 0 <= cx < doc.width and 0 <= cy < doc.height:
                    cells[cy * doc.width + cx] = layer.values[dy * clip.width + dx]
        if cells:
            out[target] = cells
    return out


def missing_layers(doc: MapDocument, clip: CellClip) -> list[str]:
    """Names of copied tile layers that `doc` has no layer for."""
    return [layer.name for layer in clip.layers if target_layer(doc, layer) is None]


def tileset_note(doc: MapDocument, clip: CellClip) -> str | None:
    """Why pasted tiles may not look like the copied ones, or None if they will."""
    if (clip.tile_width, clip.tile_height) != (doc.tile_width, doc.tile_height):
        return (f'The copy has {clip.tile_width} x {clip.tile_height} tiles and this map {doc.tile_width} x '
                f'{doc.tile_height}, so the pasted tile numbers show other pictures.')
    if clip.tileset is not None and doc.tileset is not None and Path(clip.tileset) != Path(doc.tileset):
        return (f'The copy uses {Path(clip.tileset).name} and this map {Path(doc.tileset).name}, so the pasted '
                f'tile numbers show that tileset\'s pictures.')
    return None


__all__ = ['CellClip', 'ClipLayer', 'clamp_rect', 'copy_cells', 'matching_layer', 'missing_layers', 'paste_changes',
           'target_layer', 'tileset_note']
