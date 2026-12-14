"""Tile properties: what a tile is wherever it's used. The collision flags and animations of the
tiles of one tileset image, shared by every map that uses that image.

They're saved next to the image, in "<image file name>.tiles.json" (tileset.png ->
tileset.png.tiles.json), so they go wherever the image goes: to another map, another project,
another computer.

    {
      "format": "classclass-tiles", "version": 1,
      "tile_width": 16, "tile_height": 16,
      "tiles": [
        {"tile": 4, "flags": 1},
        {"tile": 61, "flags": 3}
      ],
      "animations": [
        {"tile": 220, "frames": [{"tile": 220, "duration": 550}, {"tile": 221, "duration": 550}]}
      ]
    }

`flags` are the bits from src/TileFlags.hpp (see flags.py), the same bits a map's Collision layer
holds. Only tiles that have flags are listed. The file is for tiles of tile_width x tile_height;
a map that cuts the image into another size doesn't use it.

A cell's collision is the flags of its Base and Detail tiles plus the flags painted on the map's
Collision layer (MapDocument.flags_at). The game does the same (src/MapLoader.hpp). Tiles on other
tile layers add no collision, in either.

Animations used to be saved in each map. When a map that still has some is opened, the ones its
tileset doesn't have yet move into the tileset's file (TileLibrary.attach), and the map is saved
without them. For a tile that both have, the tileset's animation wins, in the editor and the game.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .document import MAX_TILE_SIZE, Frame
from .fileio import MapFormatError, animations_from_json, animations_to_json
from .flags import MAX_FLAGS_VALUE

FORMAT_NAME = 'classclass-tiles'
FORMAT_VERSION = 1
SUFFIX = '.tiles.json'
MAX_FILE_BYTES = 8 * 1024 * 1024


def properties_path(image: Path) -> Path:
    """tileset.png -> tileset.png.tiles.json, next to it."""
    image = Path(image)
    return image.with_name(image.name + SUFFIX)


@dataclass(eq=False)
class TileProperties:
    path: Path                  # the .tiles.json file
    tile_width: int
    tile_height: int
    flags: dict[int, int] = field(default_factory=dict)              # tile -> collision flags (never 0)
    animations: dict[int, list[Frame]] = field(default_factory=dict)  # tile -> frames
    exists: bool = False        # the file is on disk: it was read, or written by us
    error: str | None = None    # why the file can't be used for these tiles. Then nothing in it applies.

    @property
    def usable(self) -> bool:
        return self.error is None

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def image_name(self) -> str:
        return self.path.name[:-len(SUFFIX)]

    def flags_of(self, tile: int) -> int:
        return self.flags.get(tile, 0) if self.error is None else 0


# --- reading and writing ------------------------------------------------------------------------

def read_tile_properties(path: Path, tile_width: int, tile_height: int) -> TileProperties:
    """The tile properties in `path`, for tiles of tile_width x tile_height. A missing file gives
    empty properties. A broken file, or one for another tile size, gives properties with `error` set."""
    props = TileProperties(Path(path), tile_width, tile_height)
    if not props.path.exists():
        return props
    props.exists = True
    try:
        if props.path.stat().st_size > MAX_FILE_BYTES:
            raise MapFormatError(f'it is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB')
        data = json.loads(props.path.read_text(encoding='utf-8'))
        _fill(props, data)
    except (OSError, UnicodeDecodeError) as e:
        props.error = f'{props.name} can\'t be read ({e})'
    except json.JSONDecodeError as e:
        props.error = f'{props.name} is not valid JSON ({e})'
    except MapFormatError as e:
        props.error = f'{props.name}: {e}'
    if props.error is not None:
        props.flags, props.animations = {}, {}
    return props


def _int(value: object, what: str, lo: int, hi: int) -> int:
    if type(value) is not int or not lo <= value <= hi:
        raise MapFormatError(f'{what} must be a whole number from {lo} to {hi}, got {value!r}')
    return value


def _fill(props: TileProperties, data: object) -> None:
    if not isinstance(data, dict):
        raise MapFormatError('the file does not contain an object')
    if data.get('format', FORMAT_NAME) != FORMAT_NAME:
        raise MapFormatError(f'format is {data.get("format")!r}, expected {FORMAT_NAME!r}')
    version = data.get('version', FORMAT_VERSION)
    if type(version) is not int or version > FORMAT_VERSION:
        raise MapFormatError(f'version {version!r}; this editor reads up to {FORMAT_VERSION}')
    size = (_int(data.get('tile_width'), 'tile_width', 1, MAX_TILE_SIZE),
            _int(data.get('tile_height'), 'tile_height', 1, MAX_TILE_SIZE))
    if size != (props.tile_width, props.tile_height):
        raise MapFormatError(f'it is for {size[0]} x {size[1]} tiles, and this map uses '
                             f'{props.tile_width} x {props.tile_height}, so it doesn\'t apply')
    tiles = data.get('tiles', [])
    if not isinstance(tiles, list):
        raise MapFormatError('tiles must be a list')
    for n, entry in enumerate(tiles):
        if not isinstance(entry, dict):
            raise MapFormatError(f'tiles entry {n} is not an object')
        tile = _int(entry.get('tile'), f'tiles entry {n} tile', 0, 2**31 - 1)
        flags = _int(entry.get('flags', 0), f'flags of tile {tile}', 0, MAX_FLAGS_VALUE)
        if tile in props.flags:
            raise MapFormatError(f'tile {tile} is listed twice')
        if flags:
            props.flags[tile] = flags
    props.animations = animations_from_json(data.get('animations') or [])


def tile_properties_text(props: TileProperties) -> str:
    """The file's text: one tile or animation per line, so it reads well and diffs well."""
    def block(key: str, entries: list) -> str:
        if not entries:
            return f'  "{key}": []'
        return f'  "{key}": [\n' + ',\n'.join('    ' + json.dumps(e) for e in entries) + '\n  ]'

    head = {'format': FORMAT_NAME, 'version': FORMAT_VERSION,
            'tile_width': props.tile_width, 'tile_height': props.tile_height}
    parts = [f'  {json.dumps(key)}: {json.dumps(value)}' for key, value in head.items()]
    parts.append(block('tiles', [{'tile': t, 'flags': f} for t, f in sorted(props.flags.items()) if f]))
    parts.append(block('animations', animations_to_json(props.animations)))
    return '{\n' + ',\n'.join(parts) + '\n}\n'


def write_tile_properties(props: TileProperties) -> None:
    """Write atomically. Raises OSError, or ValueError if the file can't be used (props.error)."""
    if props.error is not None:
        raise ValueError(props.error)
    tmp = props.path.with_name(props.path.name + '.tmp')
    tmp.write_text(tile_properties_text(props), encoding='utf-8')
    os.replace(tmp, props.path)
    props.exists = True


# --- sharing them between maps ----------------------------------------------------------------------

@dataclass
class Moved:
    """Animations that attach() moved out of a map into its tileset's file."""
    props: TileProperties
    tiles: list[int]       # added to the tileset
    dropped: list[int]     # the tileset already had a different animation for these, so the map's went

    def text(self, map_name: str) -> str:
        parts = []
        if self.tiles:
            n = len(self.tiles)
            parts.append(f'Moved {n} tile animation{"s" if n != 1 else ""} from {map_name} into '
                         f'{self.props.name}, so every map that uses {self.props.image_name} plays '
                         f'{"them" if n != 1 else "it"}.')
        if self.dropped:
            tiles = ', '.join(str(t) for t in self.dropped)
            parts.append(f'{map_name} had its own animation for tile{"s" if len(self.dropped) != 1 else ""} '
                         f'{tiles}; {self.props.name} has a different one, which is used.')
        return ' '.join(parts)


class TileLibrary:
    """Every tileset's TileProperties, read once and shared by all the maps that use the tileset,
    so a change made through one map shows on all of them."""

    def __init__(self) -> None:
        self._known: dict[tuple[Path, int, int], TileProperties] = {}

    def get(self, image: Path | None, tile_width: int, tile_height: int) -> TileProperties | None:
        """The properties of `image`'s tiles. None if there's no image (no tileset, or it wasn't found)."""
        if image is None:
            return None
        image = Path(image).resolve()
        if not image.is_file():
            return None
        path = properties_path(image)
        key = (path, tile_width, tile_height)
        props = self._known.get(key)
        if props is None:
            props = self._known[key] = read_tile_properties(path, tile_width, tile_height)
        return props

    def attach(self, doc) -> Moved | None:
        """Give `doc` (a MapDocument) its tileset's properties, in doc.tile_properties.

        If the map still has animations of its own, the ones the tileset doesn't have are added to
        the tileset and its file is written. Then they're taken out of the map (the caller saves
        it). If the file can't be written they stay in the map, so nothing is lost. Raises nothing."""
        props = self.get(doc.tileset, doc.tile_width, doc.tile_height)
        doc.tile_properties = props
        if props is None or not props.usable or not doc.animations:
            return None
        added = {tile: list(frames) for tile, frames in doc.animations.items() if tile not in props.animations}
        dropped = sorted(tile for tile, frames in doc.animations.items()
                         if tile in props.animations and props.animations[tile] != list(frames))
        if added or not props.exists:
            props.animations.update(added)
            try:
                write_tile_properties(props)
            except OSError:
                for tile in added:
                    del props.animations[tile]
                return None
        doc.animations = {}
        return Moved(props, sorted(added), dropped)


__all__ = ['FORMAT_NAME', 'FORMAT_VERSION', 'SUFFIX', 'Moved', 'TileLibrary', 'TileProperties', 'properties_path',
           'read_tile_properties', 'tile_properties_text', 'write_tile_properties']
