# Map JSON format

A map is one JSON file in the maps folder, `assets/<name>.json`. The map editor (`tools/mapeditor`) writes it, and
the game loads it by name with `MapLoader::load("<name>")`. This page describes format version 2, the one the
editor writes. Collision flags and animations that belong to a tile, not a map, are kept in a second file next to
the tileset image; it is described in [Tile properties file](#tile-properties-file-imagetilesjson).

The source of truth is the code: the editor reads and writes maps in `tools/mapeditor/model/fileio.py` and tile
properties in `tools/mapeditor/model/tiles.py`, and the game reads both in `src/MapLoader.hpp`.

## Notation

The shapes below are C++ structs, one per kind of JSON object, with the JSON keys as member names. They describe
the files; the game doesn't declare them (`MapLoader` reads the JSON into `MapData` directly). Two aliases are
used throughout:

```cpp
using TileId = int;           // a tile of the tileset, from 0; -1 means "no tile"
using Flags = std::uint8_t;   // collision flags, 0 to 255: TileFlags bits added together
```

How they map to JSON:

- `int` is a whole number: `3`, never `3.0`. `double` may have a decimal point.
- `std::optional<T>` is a key that may be left out. The comment gives the default.
- `std::vector<T>` is a JSON array, and `std::map<std::string, T>` a JSON object with any keys.
- `std::pair` and `std::tuple` are short JSON arrays: a `std::pair<TileId, Flags>` is written `[29, 2]`.
- `std::variant` is one of several types. The comment says how to tell which.
- A `static constexpr` member is a key with a fixed value: `kind = "base"` is `"kind": "base"` in the file.
- An `enum class` value is written as the lowercase string given in its comment: `Facing::Up` is `"up"`.

## The map file

```cpp
struct MapFile
{
    static constexpr std::string_view format = "classclass-map";
    std::optional<int> version;           // 2; left out means version 1 (see "Version 1 maps")
    std::optional<std::string> tileset;   // the tileset image, relative to the map file, with "/" separators;
                                          // null when the map has no tileset yet
    std::optional<std::string> music;     // default "": no music; the music file played on this map, such as
                                          // "town.ogg", kept as written (the game decides where to look for it)
    int width;                            // in cells, at least 1
    int height;                           // in cells, at least 1; width * height is at most 250,000
    int tile_width;                       // in pixels, 1 to 512
    int tile_height;                      // in pixels, 1 to 512
    std::vector<Layer> layers;            // bottom to top, in drawing order
    std::optional<std::vector<Animation>> animations;  // default empty; the editor now keeps animations
                                                       // in the tile properties file
    std::optional<int> next_object_id;    // default 1; the id the editor gives the next new object
    std::optional<std::vector<TileName>> tile_names;   // default empty; names for the C++ export
    std::vector<Cell> cells;              // Base tiles and Collision flags again, in the version 1 layout
};
```

The editor writes every field, in this order. It ignores keys it doesn't know, and they are gone after it saves
the map.

### Grids and tile ids

`tiles`, `flags` and `cells` are grids: `width * height` values, row by row from the top-left cell. The value for
cell (x, y) is at index `y * width + x`. The editor writes one map row per line with the numbers lined up, so a
grid reads like the map in a text editor and a change shows up as a small diff. Any JSON spacing loads the same.

Tile ids number the tileset image's `tile_width` x `tile_height` squares from the top-left, left to right and then
top to bottom. In an image 256 pixels wide with 16 pixel tiles there are 16 columns, so tile 17 is column 1 of
row 1 (counting from 0). Pixels left over at the right or bottom edge of the image are not tiles.

## Layers

```cpp
struct LayerCommon
{
    std::optional<std::string> name;  // default: the kind with a capital letter ("Base"); shown in the Layers panel
    std::optional<bool> visible;      // default true; editor only, the game draws hidden layers too
    std::optional<bool> locked;       // default false; editor only, a locked layer can't be edited
};

struct BaseLayer : LayerCommon
{
    static constexpr std::string_view kind = "base";
    std::vector<TileId> tiles;        // grid; the ground
};

struct DetailLayer : LayerCommon
{
    static constexpr std::string_view kind = "detail";
    std::vector<TileId> tiles;        // grid; drawn over Base, which shows through see-through pixels
};

struct TileLayer : LayerCommon
{
    static constexpr std::string_view kind = "tiles";
    std::vector<TileId> tiles;        // grid; any number of these layers
};

struct ObjectLayer : LayerCommon
{
    static constexpr std::string_view kind = "objects";
    std::vector<MapObject> objects;
};

struct CollisionLayer : LayerCommon
{
    static constexpr std::string_view kind = "collision";
    std::vector<Flags> flags;         // grid; collision painted on the map, added to the tiles' own
};

// Which one a layer is depends on its "kind".
using Layer = std::variant<BaseLayer, DetailLayer, TileLayer, ObjectLayer, CollisionLayer>;
```

A map has exactly one layer of each kind except `"tiles"`. The order is fixed at both ends:

| Position | Layer |
|---|---|
| first | `base` |
| second | `detail` |
| in between, in any order | `objects` and any number of `tiles` layers |
| last | `collision` |

A `tiles` layer above `objects` draws over the player, for roofs and tree tops. When the editor opens a file, it
adds an empty layer for each fixed kind that is missing and moves `base`, `detail` and `collision` to their
places. A second layer of a fixed kind, or a grid with the wrong number of values, stops the map from opening.

## Objects

```cpp
using PropertyValue = std::variant<std::string, int, double, bool>;

struct MapObject
{
    int id;                                 // 1 or more, unique in the map
    std::optional<std::string> name;        // default ""
    std::optional<std::string> type;        // default ""; free text, such as "door", "spawn", "monster_spawn"
    int x;                                  // pixels from the map's left edge to the object's left edge
    int y;                                  // pixels from the map's top edge to the object's top edge
    std::optional<int> width;               // default 0, in pixels
    std::optional<int> height;              // default 0, in pixels
    std::optional<TileId> tile;             // 0 or more; makes this a tile object
    std::optional<std::map<std::string, PropertyValue>> properties;  // default empty
};
```

The fields decide what an object is:

- **Tile object:** `tile` is set. The editor draws that tile at (x, y), animated if the tile has an animation.
- **Zone:** no `tile`, and a non-zero size. A rectangle, used for doors, warps and triggers.
- **Point:** no `tile`, and a size of 0 x 0. Used for spawn points. A point with `"type": "monster_spawn"` is a
  place where a monster appears; the editor's Monster spawn tool (💀) places these at the exact pixel clicked.

In `properties`, a number with a decimal point is a `double` and stays one when the editor saves it (`1.0` is
written as `1.0`); a number without one is an `int`. Property values can't be objects, arrays or `null`.

### Doors

A zone with `"type": "door"` sends the player to a cell on a map. These are the entries of its `properties`;
the editor's door tools read and write them, and **Map > Check Doors** checks them:

```cpp
enum class Facing { Keep, Up, Down, Left, Right };   // "keep", "up", "down", "left", "right"

struct DoorProperties
{
    std::string to_map;           // target map name: its path relative to the maps folder, without ".json";
                                  // "" means this map
    int to_x;                     // column of the cell the player arrives on
    int to_y;                     // row of that cell
    Facing facing;                // direction on arrival; Keep keeps the walking direction
    std::optional<bool> one_way;  // written only when true: the door has no door back on purpose
};
```

`to_map` is exactly the name `MapLoader::load()` takes. Doors come in pairs, one on each map; nothing in the file
links them. Two doors are partners when each one's arrival cell is on or next to the other door.

In the game (`src/Scene.hpp`), a door fires when the middle of the hero's body enters its zone. The screen fades
out, the hero is put in the middle of the arrival cell facing `facing`, and the screen fades back in. A door on
solid cells can't be reached, so it never fires; **Map > Check Doors** warns about those. A hero who arrives on a
door has to step off it before it does anything.

## Collision flags

```cpp
enum TileFlags : std::uint8_t
{
    TILE_NONE       = 0,
    TILE_SOLID      = 1 << 0,
    TILE_WATER      = 1 << 1,
    TILE_DAMAGE     = 1 << 2,
    TILE_INTERACTIVE = 1 << 3,
    TILE_SLOW       = 1 << 4,
    TILE_MONSTER_SPAWN = 1 << 5   // not collision: a cell where monsters can spawn
};
```

This is `src/TileFlags.hpp`. A `Flags` value is these bits added together: 3 is `TILE_SOLID | TILE_WATER`.
Flags are a `std::uint8_t` in the game too, so the largest value is 255; bits 6 and 7 have no meaning yet.

`TILE_MONSTER_SPAWN` doesn't block or slow anything. It marks whole cells where the game can spawn monsters, as
opposed to a `monster_spawn` point object, which marks one exact spot. The editor draws a 💀 in each such cell.

A cell's collision in the game is three values joined with bitwise OR:

1. the flags of its Base tile, from the tile properties file,
2. the flags of its Detail tile, from the tile properties file,
3. the flags painted on the Collision layer.

Tiles on `tiles` layers and tile objects add no collision. Painting only adds flags; a cell can't take away a flag
its tile has.

## Animations

```cpp
struct AnimationFrame
{
    TileId tile;                          // 0 or more; the tile shown during this frame
    int duration;                         // milliseconds, 1 to 60,000
};

struct Animation
{
    TileId tile;                          // 0 or more; every cell and tile object showing this tile plays it
    std::vector<AnimationFrame> frames;   // at least one, played in order and then from the start
};
```

The game's own `AnimationFrame` (`src/MapData.hpp`) holds the same data with the duration as an `sf::Time`.
The same shapes are used in the tile properties file. When the editor opens a map that still has animations, it
adds the ones the tileset's properties file doesn't have to that file and saves the map with `"animations": []`
(a version 1 map at its next save). They stay in the map only if the editor can't write the properties file.
When both files animate the same tile, the tile properties file wins, in the editor and in the game.

## tile_names

```cpp
using TileName = std::tuple<TileId, Flags, std::string>;   // [tile, flags, name], e.g. [28, 1, "WALL"]
```

Names for (tile, flags) pairs, such as `WALL` for tile 28 with Solid. **Export C++** uses them to write a level as
a `std::vector<Tile>` of the named constants in `src/tile.hpp`. The game doesn't read them. The editor skips
entries that don't have this shape.

## cells

```cpp
using Cell = std::pair<TileId, Flags>;   // [tile, flags], e.g. [29, 2]: Base tile 29, Water painted
```

`cells` holds the Base layer's tile and the Collision layer's flags for each cell, in grid order: the version 1
layout. The flags are only the painted ones. Nothing reads it any more: the game reads `layers`, and so does the
editor when a file has them. The editor still rebuilds `cells` from the Base and Collision layers on every save;
setting `WRITE_LEGACY_CELLS = False` in `tools/mapeditor/model/fileio.py` stops that.

## What the game reads

`MapLoader::load(name)` reads `<maps folder>/<name>.json` and uses:

| Field | Use |
|---|---|
| `width`, `height`, `tile_width`, `tile_height` | map and tile size; 0 fails the load |
| `tileset` | the image; must be a string, so a map with no tileset doesn't load |
| `music` | `MapData::music`, the text as written; empty when the key is missing. Nothing plays it yet |
| `layers`: `base`, `detail` and `tiles` | `MapData::ground` (Base, Detail and tile layers under Objects) and `MapData::overhead` (tile layers above Objects) |
| `layers`: `collision` | painted flags, the start of `MapData::collision` |
| `layers`: `objects` | `MapData::objects`; `Scene` uses the doors, nothing uses the other objects yet |
| `animations` | the map's own animations, if any |
| `<tileset>.tiles.json` | tiles' flags, added to `MapData::collision`, and animations (next section) |

`TileMap` draws `ground` before the hero and `overhead` after, so a roof layer covers the player. It skips layers
of other kinds, and ignores `visible`, `locked`, `next_object_id`, `tile_names` and `cells`. It finds the tileset
by the path as written; if that path is absolute or doesn't exist from the game's working directory, it uses
`assets/` plus the image's file name. A missing `width`, `height`, `tile_width`, `tile_height`, `tileset` or
`layers`, a map without a Base or Collision layer, a grid of the wrong size, flags above 255 or a tile id below
-1 stops the map from loading, with the reason on stderr.

## Tile properties file (`<image>.tiles.json`)

Collision flags and animations of a tileset's tiles. The file sits next to the image and is named after it:
`assets/tileset.png` has `assets/tileset.png.tiles.json`. Every map using that image shares it, so a tile's
collision goes with the tileset to other maps, projects and computers.

```cpp
struct TileEntry
{
    TileId tile;                    // 0 or more; listed at most once
    std::optional<Flags> flags;     // default 0
};

struct TilePropertiesFile
{
    static constexpr std::string_view format = "classclass-tiles";   // may be left out
    std::optional<int> version;     // default 1
    int tile_width;                 // 1 to 512; the tile size these properties are for
    int tile_height;                // 1 to 512
    std::optional<std::vector<TileEntry>> tiles;        // default empty
    std::optional<std::vector<Animation>> animations;   // default empty; same shape as in maps
};
```

The editor lists only tiles that have flags, sorted by tile, one tile or animation per line. With no file, tiles
have no flags or animations.

A map whose `tile_width` and `tile_height` differ from the file's doesn't use it: the game prints a warning, and
the editor says why in the status bar when you try to change a tile's collision. A file the game can't read (not
valid JSON, no `tile_width`, a tile below 0, flags above 255) stops every map using it from loading. The editor
checks the rules above; when a file breaks one, the editor neither uses nor overwrites it.

## Example

A 4 x 3 room as the editor writes it. The Base layer has walls (28, 22) around grass (29), the Detail layer puts
tile 89 on one cell, one cell has Water painted, and a `Roof` layer above Objects covers the top row.

```json
{
  "format": "classclass-map",
  "version": 2,
  "tileset": "tileset.png",
  "music": "house.ogg",
  "width": 4,
  "height": 3,
  "tile_width": 16,
  "tile_height": 16,
  "layers": [
    {
      "name": "Base",
      "kind": "base",
      "visible": true,
      "locked": false,
      "tiles": [
        28, 22, 22, 28,
        28, 29, 29, 28,
        28, 29, 29, 28
      ]
    },
    {
      "name": "Detail",
      "kind": "detail",
      "visible": true,
      "locked": false,
      "tiles": [
        -1, -1, -1, -1,
        -1, 89, -1, -1,
        -1, -1, -1, -1
      ]
    },
    {
      "name": "Objects",
      "kind": "objects",
      "visible": true,
      "locked": false,
      "objects": [
        {
          "id": 1,
          "name": "door_to_map2",
          "type": "door",
          "x": 16,
          "y": 32,
          "width": 16,
          "height": 16,
          "properties": {
            "to_map": "map2",
            "to_x": 15,
            "to_y": 5,
            "facing": "down"
          }
        },
        {
          "id": 2,
          "name": "start",
          "type": "spawn",
          "x": 40,
          "y": 24,
          "width": 0,
          "height": 0,
          "properties": {}
        },
        {
          "id": 3,
          "name": "",
          "type": "",
          "x": 32,
          "y": 16,
          "width": 16,
          "height": 16,
          "tile": 26,
          "properties": {}
        }
      ]
    },
    {
      "name": "Roof",
      "kind": "tiles",
      "visible": true,
      "locked": false,
      "tiles": [
         7,  7,  7,  7,
        -1, -1, -1, -1,
        -1, -1, -1, -1
      ]
    },
    {
      "name": "Collision",
      "kind": "collision",
      "visible": true,
      "locked": false,
      "flags": [
        0, 0, 0, 0,
        0, 0, 0, 0,
        0, 0, 2, 0
      ]
    }
  ],
  "animations": [],
  "next_object_id": 4,
  "tile_names": [
    [28, 1, "WALL"],
    [29, 0, "GRASS"]
  ],
  "cells": [
    [28, 0], [22, 0], [22, 0], [28, 0],
    [28, 0], [29, 0], [29, 0], [28, 0],
    [28, 0], [29, 0], [29, 2], [28, 0]
  ]
}
```

The editor writes each `tile_names` entry across five lines; it is shortened to one line here.

The tileset's `tileset.png.tiles.json` makes the walls and the Detail tile solid:

```json
{
  "format": "classclass-tiles",
  "version": 1,
  "tile_width": 16,
  "tile_height": 16,
  "tiles": [
    {"tile": 22, "flags": 1},
    {"tile": 28, "flags": 1},
    {"tile": 89, "flags": 1}
  ],
  "animations": [
    {"tile": 220, "frames": [{"tile": 220, "duration": 550}, {"tile": 221, "duration": 550}]}
  ]
}
```

In the game, cell (1, 1) is Solid from its Detail tile, cell (2, 2) is Water from the Collision layer, and every
wall cell is Solid from its Base tile.

## Version 1 maps

Maps from the old Tk editor have no `version` (or `"version": 1`) and no `layers`:

```cpp
struct MapFileV1
{
    std::optional<int> version;           // 1, or left out
    std::optional<std::string> tileset;
    int width;
    int height;
    int tile_width;
    int tile_height;
    std::vector<Cell> cells;
    std::optional<std::vector<Animation>> animations;
};
```

The editor opens them with `cells` split into a Base layer and a Collision layer, plus an empty Detail layer and
an empty Objects layer, and saves them as version 2. Files with a version above 2 don't open.

## Related files

`assets/world.json` places maps on the world grid. It is described in `tools/mapeditor/README.md`. The game reads
each map's `x`, `y`, `width` and `height` from it (`src/World.hpp`): maps whose edges touch are neighbours, and
the hero walks from one into the other while the screen scrolls across. A map that `world.json` doesn't list sits
at (0, 0) and has no neighbours.
