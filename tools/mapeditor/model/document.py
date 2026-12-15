"""The map being edited, independent of any GUI.

Every map has four fixed layers, plus any number of custom tile layers:

* **Base**: ground tiles. Always drawn first.
* **Detail**: tiles drawn over the ground (flowers, rocks, signs, fences), always directly above
  Base. Their transparent pixels show the Base tile underneath. The game draws it too.
* **Objects**: free-positioned objects (tile sprites, rectangle zones, points). They don't
  snap to the grid. Doors, spawn points and triggers live here.
* **Collision**: per-cell flag bits from TileFlags.hpp. The game doesn't draw it, and it is
  always listed last (the editor shows it as an overlay). Tiles carry flags too (tiles.py): a
  cell's collision is what's painted here plus the flags of its Base and Detail tiles (flags_at).

Custom tile layers stick to the grid and can go anywhere between Detail and Collision,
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
    DETAIL = 'detail'
    TILES = 'tiles'
    OBJECTS = 'objects'
    COLLISION = 'collision'


FIXED_KINDS = (LayerKind.BASE, LayerKind.DETAIL, LayerKind.OBJECTS, LayerKind.COLLISION)
# Tile layers whose tiles' collision counts (and that the game reads): the ground and what's on it.
COLLIDING_KINDS = (LayerKind.BASE, LayerKind.DETAIL)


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
        return self.kind in (LayerKind.BASE, LayerKind.DETAIL, LayerKind.TILES)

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
    # The music played on this map: a file name the game looks up (e.g. "town.ogg"); "" for none.
    music: str = ''
    layers: list[Layer] = field(default_factory=list)
    animations: dict[int, list[Frame]] = field(default_factory=dict)
    # Names for (tile id, collision flags) pairs, used by the C++ snippet export.
    tile_names: dict[tuple[int, int], str] = field(default_factory=dict)
    next_object_id: int = 1
    # Format version of the file this map was read from (not saved; files are always written as the latest).
    format_version: int = 2
    # The collision flags and animations of the tileset's tiles (a tiles.TileProperties shared with every
    # map using that tileset). Attached by the editor after loading; not saved in the map.
    tile_properties: object = None

    @classmethod
    def new(cls, width: int = 20, height: int = 15, tile_width: int = 16, tile_height: int = 16,
            tileset: Path | None = None) -> MapDocument:
        doc = cls(width, height, tile_width, tile_height, tileset)
        cells = width * height
        doc.layers = [
            GridLayer('Base', LayerKind.BASE, [EMPTY_TILE] * cells),
            GridLayer('Detail', LayerKind.DETAIL, [EMPTY_TILE] * cells),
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
    def detail(self) -> GridLayer:
        return self.layer_of(LayerKind.DETAIL)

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

    # --- what tiles bring (from tile_properties) --------------------------------------------
    def tile_flags(self, tile: int) -> int:
        """The collision flags a tile has wherever it's used."""
        props = self.tile_properties
        return props.flags_of(tile) if props is not None and tile >= 0 else 0

    def colliding_tiles(self, i: int) -> list[int]:
        """The tiles in cell `i` whose collision counts: its Base and Detail tiles (empty ones left out)."""
        return [t for t in (self.base.data[i], self.detail.data[i]) if t >= 0]

    def tile_flags_at(self, i: int) -> int:
        """The flags cell `i` gets from its tiles (Base and Detail), without what's painted."""
        tile_flags = self.tile_flags
        return tile_flags(self.base.data[i]) | tile_flags(self.detail.data[i])

    def flags_at(self, x: int, y: int) -> int:
        """Collision of cell (x, y): its Base and Detail tiles' flags plus the flags painted on the Collision layer."""
        i = self.index(x, y)
        return self.collision.data[i] | self.tile_flags_at(i)

    def cell_flags(self) -> list[int]:
        """flags_at() for every cell, row by row."""
        tile_flags = self.tile_flags
        return [painted | tile_flags(base) | tile_flags(detail)
                for base, detail, painted in zip(self.base.data, self.detail.data, self.collision.data)]

    @property
    def tile_animations(self) -> dict[int, list[Frame]]:
        """The animations in effect: the tileset's, plus any still saved in this map (the tileset's win)."""
        props = self.tile_properties
        if props is None or not props.usable:
            return self.animations
        if not self.animations:
            return props.animations
        return {**self.animations, **props.animations}

    # --- layer order rules ----------------------------------------------------------------
    def can_move(self, layer: Layer, new_index: int) -> bool:
        """Base stays at the bottom with Detail right above it, and Collision at the top.
        Everything else moves between Detail and Collision."""
        last = len(self.layers) - 1
        return 1 < self.layers.index(layer) < last and 1 < new_index < last

    def insert_index_above(self, layer: Layer | None) -> int:
        """Where a new layer goes so it ends up just above `layer`, but above Detail and below Collision."""
        index = self.layers.index(layer) + 1 if layer in self.layers else len(self.layers) - 1
        return max(2, min(index, len(self.layers) - 1))

    def unique_layer_name(self, stem: str = 'Layer') -> str:
        names = {layer.name for layer in self.layers}
        n = 1
        while f'{stem} {n}' in names:
            n += 1
        return f'{stem} {n}'

    def normalize_order(self) -> None:
        """Move Base to the bottom, Detail just above it and Collision to the top. Other layers keep their order."""
        ends = (LayerKind.BASE, LayerKind.DETAIL, LayerKind.COLLISION)
        base = [l for l in self.layers if l.kind is LayerKind.BASE]
        detail = [l for l in self.layers if l.kind is LayerKind.DETAIL]
        coll = [l for l in self.layers if l.kind is LayerKind.COLLISION]
        rest = [l for l in self.layers if l.kind not in ends]
        self.layers = base + detail + rest + coll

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
        if (self.layers[0].kind is not LayerKind.BASE or self.layers[1].kind is not LayerKind.DETAIL
                or self.layers[-1].kind is not LayerKind.COLLISION):
            raise ValueError('Base must be the bottom layer, Detail right above it, and Collision the top layer')
        for layer in self.layers:
            if layer.is_grid and len(layer.data) != self.cell_count:
                raise ValueError(f"layer '{layer.name}' has {len(layer.data)} cells, expected {self.cell_count}")
        ids = [o.id for o in self.objects.objects]
        if len(ids) != len(set(ids)):
            raise ValueError('object ids must be unique')
