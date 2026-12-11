"""The map being edited, independent of any GUI.

Every map has three fixed layers, plus any number of custom tile layers:

* **Base**: ground tiles. Always drawn first.
* **Objects**: free-positioned objects (tile sprites, rectangle zones, points). They don't
  snap to the grid. Doors, spawn points and triggers live here.
* **Collision**: per-cell flag bits from TileFlags.hpp. The game doesn't draw it, and it is
  always listed last (the editor shows it as an overlay).

Custom tile layers stick to the grid and can go anywhere between Base and Collision,
including above Objects (for example tree tops the player walks behind).
`layers` is in draw order, bottom to top.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import NamedTuple, Union

EMPTY_TILE = -1
MAX_CELLS = 250_000
MAX_TILE_SIZE = 512
MAX_FRAME_MS = 60_000


class LayerKind(str, Enum):
    BASE = 'base'
    TILES = 'tiles'
    OBJECTS = 'objects'
    COLLISION = 'collision'


FIXED_KINDS = (LayerKind.BASE, LayerKind.OBJECTS, LayerKind.COLLISION)


class Frame(NamedTuple):
    """One animation frame: show `tile` for `duration` milliseconds."""
    tile: int
    duration: int


def frame_at(frames: list[Frame], ms: int) -> int:
    """Tile shown `ms` milliseconds into a looping animation.

    This is the same rule as TileMap::update() in the game, so the editor preview matches it.
    """
    total = sum(f.duration for f in frames)
    if total <= 0:
        return frames[0].tile
    ms %= total
    for f in frames:
        if ms < f.duration:
            return f.tile
        ms -= f.duration
    return frames[-1].tile


@dataclass(eq=False)
class GridLayer:
    """A layer with one value per cell: tile ids (Base and custom layers) or flag bits (Collision)."""
    name: str
    kind: LayerKind
    data: list[int]
    visible: bool = True
    locked: bool = False

    is_grid = True  # class constants (not annotated, so not dataclass fields)

    @property
    def empty(self) -> int:
        """Value of a cleared cell."""
        return 0 if self.kind is LayerKind.COLLISION else EMPTY_TILE

    @property
    def is_tiles(self) -> bool:
        return self.kind in (LayerKind.BASE, LayerKind.TILES)

    @property
    def removable(self) -> bool:
        return self.kind is LayerKind.TILES

    def copy(self, name: str | None = None) -> GridLayer:
        return GridLayer(name or self.name, self.kind, list(self.data), self.visible, self.locked)


@dataclass(eq=False)
class MapObject:
    """Something placed freely on the Objects layer, at pixel coordinates (top-left).

    Its shape follows from its data:
      * tile object: `tile` is set. Drawn with that tileset tile (animated if the tile is).
      * rectangle:   no tile, non-zero size. Typical use: doors, warps, triggers.
      * point:       no tile, zero size. Typical use: spawn points.
    """
    id: int
    x: int
    y: int
    width: int = 0
    height: int = 0
    name: str = ''
    type: str = ''
    tile: int | None = None
    properties: dict[str, str | int | float | bool] = field(default_factory=dict)

    FIELDS = ('x', 'y', 'width', 'height', 'name', 'type', 'tile', 'properties')

    @property
    def shape(self) -> str:
        if self.tile is not None:
            return 'tile'
        return 'point' if self.width == 0 and self.height == 0 else 'rect'

    def state(self) -> dict:
        """Snapshot of the editable fields (used for undo)."""
        return {name: copy.deepcopy(getattr(self, name)) for name in self.FIELDS}

    def apply(self, state: dict) -> None:
        for name, value in state.items():
            setattr(self, name, copy.deepcopy(value))


@dataclass(eq=False)
class ObjectLayer:
    name: str = 'Objects'
    objects: list[MapObject] = field(default_factory=list)
    visible: bool = True
    locked: bool = False

    is_grid = False
    is_tiles = False
    kind = LayerKind.OBJECTS
    removable = False


Layer = Union[GridLayer, ObjectLayer]


@dataclass(eq=False)
class MapDocument:
    width: int
    height: int
    tile_width: int
    tile_height: int
    tileset: Path | None = None
    layers: list[Layer] = field(default_factory=list)
    animations: dict[int, list[Frame]] = field(default_factory=dict)
    # Names for (tile id, collision flags) pairs, used by the C++ snippet export.
    tile_names: dict[tuple[int, int], str] = field(default_factory=dict)
    next_object_id: int = 1
    # Format version of the file this map was read from (not saved; files are always written as the latest).
    format_version: int = 2

    @classmethod
    def new(cls, width: int = 20, height: int = 15, tile_width: int = 16, tile_height: int = 16,
            tileset: Path | None = None) -> MapDocument:
        doc = cls(width, height, tile_width, tile_height, tileset)
        cells = width * height
        doc.layers = [
            GridLayer('Base', LayerKind.BASE, [EMPTY_TILE] * cells),
            ObjectLayer(),
            GridLayer('Collision', LayerKind.COLLISION, [0] * cells),
        ]
        return doc

    # --- lookup ---------------------------------------------------------------------------
    def layer_of(self, kind: LayerKind) -> Layer:
        for layer in self.layers:
            if layer.kind is kind:
                return layer
        raise LookupError(f'map has no {kind.value} layer')

    @property
    def base(self) -> GridLayer:
        return self.layer_of(LayerKind.BASE)

    @property
    def objects(self) -> ObjectLayer:
        return self.layer_of(LayerKind.OBJECTS)

    @property
    def collision(self) -> GridLayer:
        return self.layer_of(LayerKind.COLLISION)

    def tile_layers(self) -> list[GridLayer]:
        """Base and custom tile layers, in draw order."""
        return [layer for layer in self.layers if layer.is_tiles]

    @property
    def cell_count(self) -> int:
        return self.width * self.height

    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def index(self, x: int, y: int) -> int:
        return y * self.width + x

    # --- layer order rules ----------------------------------------------------------------
    def can_move(self, layer: Layer, new_index: int) -> bool:
        """Base stays at the bottom and Collision at the top. Everything else moves between them."""
        last = len(self.layers) - 1
        return 0 < self.layers.index(layer) < last and 0 < new_index < last

    def insert_index_above(self, layer: Layer | None) -> int:
        """Where a new layer goes so it ends up just above `layer`, but still below Collision."""
        index = self.layers.index(layer) + 1 if layer in self.layers else len(self.layers) - 1
        return max(1, min(index, len(self.layers) - 1))

    def unique_layer_name(self, stem: str = 'Layer') -> str:
        names = {layer.name for layer in self.layers}
        n = 1
        while f'{stem} {n}' in names:
            n += 1
        return f'{stem} {n}'

    def normalize_order(self) -> None:
        """Move Base to the bottom and Collision to the top. Other layers keep their order."""
        base = [l for l in self.layers if l.kind is LayerKind.BASE]
        coll = [l for l in self.layers if l.kind is LayerKind.COLLISION]
        rest = [l for l in self.layers if l.kind not in (LayerKind.BASE, LayerKind.COLLISION)]
        self.layers = base + rest + coll

    # --- objects ----------------------------------------------------------------------------
    def take_object_id(self) -> int:
        object_id = self.next_object_id
        self.next_object_id += 1
        return object_id

    # --- resizing ---------------------------------------------------------------------------
    def resized_data(self, layer: GridLayer, width: int, height: int) -> list[int]:
        """`layer`'s data for a width x height map, anchored at the top-left corner."""
        out = [layer.empty] * (width * height)
        for y in range(min(height, self.height)):
            for x in range(min(width, self.width)):
                out[y * width + x] = layer.data[y * self.width + x]
        return out

    # --- validation -------------------------------------------------------------------------
    def check(self) -> None:
        """Raise ValueError if the document breaks the rules above."""
        for kind in FIXED_KINDS:
            count = sum(1 for l in self.layers if l.kind is kind)
            if count != 1:
                raise ValueError(f'a map needs exactly one {kind.value} layer (found {count})')
        if self.layers[0].kind is not LayerKind.BASE or self.layers[-1].kind is not LayerKind.COLLISION:
            raise ValueError('Base must be the bottom layer and Collision the top layer')
        for layer in self.layers:
            if layer.is_grid and len(layer.data) != self.cell_count:
                raise ValueError(f"layer '{layer.name}' has {len(layer.data)} cells, expected {self.cell_count}")
        ids = [o.id for o in self.objects.objects]
        if len(ids) != len(set(ids)):
            raise ValueError('object ids must be unique')
