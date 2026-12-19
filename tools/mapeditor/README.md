# ClassClass map editor

```
python3 tools/tilemap_editor.py [map.json]     # needs PyQt5: sudo apt install python3-pyqt5
```

It reopens the last project with the maps you had open. Press **F1** in the editor for keyboard shortcuts.

## Layers

| Layer | Grid? | Purpose |
|---|---|---|
| **Base** (fixed, always bottom) | yes | ground tiles |
| **Detail** (fixed, always just above Base) | yes | things on the ground: flowers, rocks, signs, fences. Where a tile is see-through, the Base tile under it shows. Its tiles' collision counts, like Base's |
| custom tile layers (any number) | yes | decoration, walls; put one above Objects to draw over the player (roofs, tree tops) |
| **Objects** (fixed) | no | free-positioned tile sprites, **zones** (rectangles: doors, triggers) and **points** (spawns, 💀 monster spawns), each with a name, a type and typed custom properties |
| **Collision** (fixed, always top) | yes | `TileFlags.hpp` bits per cell, shown as a coloured overlay, not drawn by the game. Adds to the collision tiles have of their own (see [Tile collision and animations](#tile-collision-and-animations)) |

## Projects, tabs and the World

A project is a maps folder (`assets/` here) plus `world.json` in that folder. Opening a map opens its folder as
the project; **File > Open Project Folder** switches to another one. The **Project** panel lists every map in the
folder (subfolders included); double-click one to open it. **File > New Map** (`Ctrl+N`) asks for a name and saves
the new map in the project folder straight away.

Each open map has its own tab and its own undo history. `Ctrl+Tab` / `Ctrl+Shift+Tab` switch tabs, `Ctrl+W` closes
one, and **File > Save All** (`Ctrl+Alt+S`) saves every map with unsaved changes (tabs show `*`).

The first tab, **World** (`Ctrl+Shift+W`), shows every map of the project in one big grid. Each cell of the grid
is one screen of the game (320 x 240 px here, see **World > Grid Cell Size**), and each empty cell shows its
`col, row`. Each map's tag shows its name and the cell it's in. A map bigger than a cell covers the cells to its
right and below it.

- **Drag a map** to move it to another cell. Hold **Shift** while dragging to place it anywhere (snapped to tiles
  and to the edges of nearby maps); that takes it off the grid.
- **Double-click an empty cell** (or right-click it) to make a new map that fills it. It's saved in the project
  folder and placed in that cell.
- A map **off the grid** has an orange dashed border and an `off grid` tag, and has no `col`/`row` in
  `world.json`. **World > Snap All Maps to Grid** moves every such map to the nearest free cell. Maps from a
  `world.json` written before the grid existed start off the grid; nothing moves until you snap them.
- **World > Grid Cell Size** changes the size of a cell. Maps on the grid keep their `col, row`.
- **Delete a map** by selecting it and pressing **Delete**, or by right-clicking it. See
  [Deleting a map](#deleting-a-map).

Edges where two maps touch are drawn in blue; those maps are neighbours, and the game can scroll from one to the
other. A map that overlaps another gets a red border. Lines between maps are doors: green for a door and its door
back, a dashed orange arrow for a door with no door back, a blue arrow for a one-way door. A red dot marks a door
whose map is missing. Moves are saved to `world.json` at once and have their own undo history (Ctrl+Z while the
World tab is showing). Double-click a map to open it. The wheel scrolls the World (tilt it, or hold Shift, to
scroll sideways); Ctrl + wheel zooms at the cursor.

[Laying out the world](#laying-out-the-world) below covers where to put the overworld, houses and dungeons.

### Seeing the maps next to this one

When you edit a map that has other maps next to it in the World (left, right, above, below, or on a corner), the
map tab shows the 6 tiles of each one nearest the shared edge, greyed out, past the map's own edges. A thin white
line marks where this map ends. A road, river or wall can be carried on across the seam without counting cells.
Tiles are drawn from the neighbour's tile layers as they are now, unsaved edits in its tab included, and animated
tiles move with this map's when both use the same tileset.

**Click a tile on a neighbour to pick it**, then paint with it here: the brush, eraser, rectangle and fill tools
all pick there instead of painting (right-click picks with any tool, as on the map). It picks the tile you see on
top in that cell, and selects the same layer on this map: a flower on the neighbour's Detail layer selects Detail
here, its grass selects Base, a tile on its "Roof" layer selects this map's "Roof" layer. If this map has no layer
with that name, the tile is still picked, the active layer stays, and the status bar says so. The cell is outlined
in yellow before you click, and the status bar says which tile and layer you'd get. Nothing is picked from a map
with another tileset or tile size, since its tile numbers would show other pictures here. To bring over a whole block, copy and paste it (see
[Copying cells between maps](#copying-cells-between-maps)).

The neighbours themselves never change: painting, filling and pasting change this map's cells only. Hovering a
neighbour shows its name and the cell under the cursor; double-click it to open that map with that cell in view. **View > Neighbouring Maps** (`N`) turns it off and on.
**Zoom to Fit** (`Ctrl+0`) fits the margins too. The margin size is `NEIGHBOUR_MARGIN` in `ui/map_canvas.py`.

### Deleting a map

Select a map in the World tab and press **Delete**, or right-click it there or in the Project panel. **World >
Delete Map** deletes the map selected in the World, or the map on screen when a map tab is showing.

The editor asks first, and lists every door on another map that leads to the one you're deleting. When you
confirm:

- the map's tab closes, and any unsaved changes in it are lost;
- its file goes to the system trash, where your file manager can restore it;
- it leaves the World and `world.json`.

**Ctrl+Z** in the World tab writes the file back and returns the map to its cell. Its tab stays closed;
double-click the map to open it again.

Doors on other maps that led to the deleted map stay as they are. Each one shows a red dot in the World, and
**Map > Check Doors** on its map lists it as broken. From there, **Change where it leads** points it at another map;
to remove the door instead, select it on its map and press **Delete**. Undoing the delete makes those doors work
again, because a door finds its map by name.

If the system has no trash, the editor asks before deleting the file for good. Ctrl+Z still brings it back until
you close the editor.

## Doors

Press **D** (Door tool) from any layer, drag over a doorway (or click one tile), and a dialog asks where it leads:

1. **Pick the map** on the left: every map in the project, *This map* (stairs, teleporters), or Browse.
2. **Click where the door back goes** on that map, in the preview on the right. The player arrives on the cell in
   front of it, and the door back brings them to the cell in front of this door. Click an existing door that leads
   here (or leads nowhere yet) to use it as the door back. Arrow keys move the door back; right-click picks the
   arrival cell yourself; *Facing* sets the direction the player faces.

OK adds both doors. If the other map isn't open, it opens in a background tab so its door back can be undone and
saved with it (Save All). One undo, in either tab, removes both doors. The pair stays in step afterwards: deleting
a door deletes its door back, and moving or resizing a door moves the arrival of its door back.

Untick **Two-way** for a door with no way back (a hole you fall through). A click then picks the arrival cell, and
the door gets `one_way: true` so Check Doors doesn't flag it.

On the target map, each place where a door from another map brings the player is marked with a green arrow and
"from *map*" (View > Door Links, `L`, shows or hides these). The marker is orange when that door has no door back
here. Hover it for details; double-click it to go to the door that leads here. Door labels show `⇄ map` for a
door with its door back and `→ map` otherwise.

Two doors count as a pair when each leads to the other's map and each one's arrival is on or next to the other
door. Nothing else links them, so pairs made by hand or by older versions of the editor are recognised too.

Click a door with the Door tool, or double-click it, to change where it goes. **Map > Check Doors** lists every
door on the map and every door from another map that leads here without a door back. Its buttons change a door,
go to a door on another map, or add the missing door back (on the arrival cell, with the arrival moved in front of
it). Saving warns you if any door has a problem.

A door is a zone of type `door` with properties `to_map` (map name relative to the maps folder, without `.json`,
which is what `MapLoader::load` takes; `""` = this map), `to_x`, `to_y` (arrival cell), `facing`
(`keep`, `up`, `down`, `left`, `right`) and, only for one-way doors, `one_way: true`.

The dialog won't save a door with one of these errors:

- the arrival cell is off the target map (for example, after that map was made smaller)
- on the same map, the arrival is inside the door itself, which would send the player straight back
- the door back overlaps this door, or overlaps another door (click that door to use it instead)
- the target map is missing (renamed or deleted) or unreadable
- it's a two-way door on a map that has never been saved (the door back needs this map's name)

It warns about these and lets you save anyway:

- the player arrives on a solid, water or damage cell, on another door, or on the door back
- the door back covers only solid cells
- the target map is outside the maps folder
- the new door overlaps another door

Zones drawn partly off the map are trimmed to it. Cancelling leaves nothing behind.

Renaming a map file is not handled: doors that lead to it by its old name show up as broken in Check Doors, where
you can point them at the new name.

## Monster spawns

The **Monster spawn** tool (💀 on the toolbar, `K`) marks where monsters appear, in two ways:

- **On the Objects layer**, a click places a monster spawn point exactly where you click. It is never snapped to
  the grid, whatever **Snap Objects to Grid** says. It's drawn as a 💀; move it with the Select tool, and give it a
  name in the Properties panel if the game needs one (for example, which monster). Picking the tool from a tile
  layer switches to Objects. In the file it's a point object with `"type": "monster_spawn"`.
- **On the Collision layer**, a click or a drag flags whole cells as monster spawns (`TILE_MONSTER_SPAWN`, bit
  5). Each flagged cell shows a 💀. A stroke that starts on a flagged cell unflags cells instead. The flag sits next
  to the collision flags and doesn't block anything; the Collision panel's **Monster spawn** box lets the Brush,
  Fill and Rectangle tools paint it too, and the Eraser clears it with the cell's other flags.

## Copying cells between maps

1. Pick the **Select** tool (`S`) with a tile layer, Base, Detail or Collision active, and drag over the cells to
   copy. `Ctrl+A` selects the whole map.
2. **Edit > Copy Cells** (`Ctrl+C`) copies those cells from every visible tile layer and the Collision layer. Hide
   a layer in the Layers panel first to leave it out, for example to copy only the ground.
3. Switch to the map they go to (or stay on this one), **Edit > Paste Cells** (`Ctrl+V`), and click where the
   top-left cell goes. The cells follow the cursor until you click, and each click pastes them again. `Esc` stops.

Each copied layer is pasted into the same layer: Base into Base, Detail into Detail, Collision into Collision, and
a tile layer into the tile layer with the same name. A map without that tile layer gets nothing from it (the status
bar says which), and hidden or locked layers aren't changed. The pasted cells match the copied ones exactly, empty
cells included. Objects such as doors and tile objects aren't copied. A paste is one undo step.

Tile numbers only show the same pictures on a map with the same tileset image and tile size. Pasting onto a map
with another tileset works, but the status bar warns that the tiles will look different.

## Tile collision and animations

Collision and animations belong to the tile, not to one map. Set them once and every map that uses the tileset
gets them, including maps you make later.

**Right-click a tile in the Tileset panel** for its menu:

- **Solid, Water, Damage, Interactive, Slow, Monster spawn** turn that flag on or off for the tile. **No collision**
  clears them.
- **Create animation of tile N...** (or **Edit**) opens the animation editor for it.

To change many tiles at once, drag over them in the tileset to select them, then right-click one of the selected
tiles: the collision items change every selected tile. Right-clicking a tile outside the selection changes only
that tile.

In the Tileset panel, tiles with collision are tinted in their flag's colour and show the flags' letters (`S`
Solid, `W` Water, `D` Damage, `I` Interactive, `L` Slow, `💀` Monster spawn). The collision button next to the
zoom box hides or shows that. Hovering a tile shows its collision and animation.

On the map, a cell's collision is the collision of its **Base and Detail tiles** plus whatever is painted on the
Collision layer. A rock on the Detail layer whose tile is Solid blocks the player, whatever grass is under it.
The overlay outlines cells whose collision comes only from their tiles with a dashed line; painted cells have a
solid outline. Painting the Collision layer only adds flags, and erasing it can't remove a tile's own flags (the
status bar says so): change the tile instead. Use the Collision layer for one-off spots, such as an invisible wall
or a single walkable rock.

Only the Base and Detail layers count, in the editor and in the game. A tile on a custom tile layer or placed
as a tile object adds no collision.

Every cell or tile object showing an animated tile plays its animation, on every tile layer. The map preview
animates live, and a ▶ badge marks animated cells (View > Animation Markers, `M`).

### Where they are saved

In a file next to the tileset image, named after it: `tileset.png` keeps its tiles' collision and animations in
`tileset.png.tiles.json`. Copy or commit that file with the image and every map that uses the image, on any
computer, has them. Without it, the image's tiles have no collision and no animations.

Each change is saved to that file at once (there is nothing to save in the map) and is one step of the undo
history of the map you made it on: `Ctrl+Z` there undoes it and saves the file again. A map with no other changes
stays saved; no `*` appears on its tab.

The file is for one tile size (16 x 16 here). A map that cuts the same image into another tile size doesn't use
it; changing a tile's collision on such a map says why in the status bar.

### Animations made before this

Maps used to keep their own animations. When the editor reads a map that still has some (opening the project
reads every map), it moves the animations its tileset's file doesn't have yet into that file, then saves the map
without them. The status bar says what moved. If the file already has a different animation for the same tile,
the file's animation is kept.

## Laying out the world

One grid holds every map: the overworld, houses, shops, dungeons, caves. To the game, a map's place on the grid
decides one thing only: which other maps it touches.

- Maps whose edges touch are **neighbours**. The World tab draws the shared edge in blue, and the player can walk
  from one map into the other.
- A map with empty cells on all four sides has no neighbours. The player can only get in or out through a door.
- Maps that meet only at a corner are not neighbours.

Apart from that, a map can go anywhere. Negative columns and rows work the same as positive ones: a house in cell
(40, -30) plays exactly like a house in cell (3, -4).

### The overworld

Start it at cell (0, 0) and add screens to the right and below, each one touching the next. An empty cell inside
the overworld is a hole in the world, and every edge that faces it is a wall.

### Houses, shops and other interiors

Give each interior its own cell, with at least one empty cell between it and every other map. A house that touches
an overworld screen becomes that screen's neighbour, and the player could walk out through the house's wall into
the field.

Rooms of the same house that are joined by doors (stairs, a doorway to a back room) need the gap too, the way
`house1` and `house1-room2` are laid out. Put two rooms side by side only if the player should walk from one into
the other without a door.

A room smaller than a screen sits in the top-left corner of its cell, and the rest of the cell stays empty. Two
small rooms in neighbouring cells therefore don't touch, and the player can't walk between them.

### Dungeons

A dungeon whose rooms lead into each other without doors is laid out like a small overworld, with the rooms side by
side. Leave an empty cell between one dungeon and the next. Floors joined by stairs are separate groups of rooms
with a gap between them, connected by a door and its door back.

### Where to put each area

Give each area a part of the grid where it can grow in a direction that no other area uses. One layout that works:

```
              col 0     col 1     col 2     col 3     col 4     col 5
row -9        dun1-d
row -8        dun1-a    dun1-b    dun1-c              dun2-a    dun2-b
rows -7..-5   (empty)
row -4        house1              house1-room2        shop
rows -3..-1   (empty)
row 0         field-a   field-b   field-c   field-d   field-e   field-f
rows 1..      more overworld
```

- The overworld grows down and to the right.
- Houses grow to the right along row -4, with an empty cell between each pair.
- Dungeons grow upward from row -8. `dun1` is four rooms the player walks between; `dun2` is two. The empty
  column 3 keeps the two dungeons apart.

### Making and moving maps

- To add an interior, double-click an empty cell in its area. **File > New Map** puts the new map in a row below
  every other map, where the overworld grows, so you'd have to drag it up afterwards.
- **World > Snap All Maps to Grid** moves each map to the nearest free cell, and the nearest cell can be next to
  the overworld. Check the blue edges afterwards and drag away any house that touches a map it shouldn't.
- Moving a map in the World tab never breaks a door. Doors name the map they lead to, not its cell.

### Names and folders

A map's name can include a folder. Typing `houses/shop` in the New Map dialog saves `assets/houses/shop.json`, and
the game loads it with `MapLoader::load("houses/shop")`. The Project panel lists maps in subfolders as well.

Decide on folders before you add many doors. Renaming or moving a map file afterwards does two things:

- Every door that leads to the map breaks. The World tab marks each one with a red dot, and **Map > Check Doors**
  on that door's map lets you point it at the new name.
- The map loses its place in the world, because `world.json` stores positions by map name. It comes back as a new
  map in a free cell below the others.

## Code layout

```
mapeditor/
  app.py              entry point (QApplication, theme, reopen the last project and its tabs)
  model/              pure Python, no Qt: unit-testable
    document.py       MapDocument, GridLayer, ObjectLayer, MapObject, Frame, frame_at()
    edits.py          Stamp + grid algorithms (brush, rectangle, flood fill, lines)
    clip.py           copying a rectangle of cells and pasting it, on the same map or another one
    doors.py          door links, map names, arrival checks, door pairs, Check Doors
    project.py        Project (world.json), the world grid (cells, snapping, free cells), seams, overlap
    fileio.py         JSON load/save, legacy conversion, validation
    tiles.py          tile properties (collision, animations) in <image>.tiles.json, shared by maps (TileLibrary)
    flags.py          collision flags (must match src/TileFlags.hpp)
    cpp.py            optional C++ snippet export / tile.hpp name import
  ui/
    session.py        EditorSession (shared state + signals; the only way panels communicate) and MapTab
                      (one per open map: document, path, undo stack, selection)
    commands.py       QUndoCommands. Every edit is one, so everything is undoable. push_linked() for
                      edits on several maps that undo together
    workspace.py      the open project: map list, documents of maps that aren't open, door links between
                      maps, keeping door pairs in step, world.json positions, deleting maps
    world_view.py     the World tab (the grid, moving maps between cells, new map in a cell)
    project_panel.py  the Project panel
    tools.py          Select, Brush, Eraser, Fill, Rectangle, Point, Monster spawn, Door, Picker, Paste
    map_canvas.py     drawing (layers, animation, markers, overlay) + mouse/zoom/pan
    main_window.py    menus, toolbars, docks, files, settings
    tileset_panel.py  layers_panel.py  properties_panel.py  collision_panel.py
    animation_dialog.py  door_dialog.py  dialogs.py  icons.py (drawn in code, or emoji: 🪣 💀)  theme.py
  tests/              python3 -m unittest discover -s mapeditor/tests -t .   (run from tools/)
```

How data flows: a panel or tool builds an undo command → `session.push(cmd)` → the command changes the
`MapDocument` of the tab it was made for and calls that tab's `notify_*()` method → the session emits signals
(only for the tab on screen) → views repaint. Live drags (brush strokes, moving objects) change the document
directly, then push one command with `applied=True` when the mouse is released.

Tile properties are shared: `session.library` gives every map that uses a tileset the same `TileProperties`
(`doc.tile_properties`). `TilePropertiesCommand`, pushed with `session.push_tiles()`, changes it, writes the
`.tiles.json` on redo and undo, and `session.notify_tiles()` repaints every map using it. Code that needs a cell's
collision calls `doc.flags_at(x, y)` (Base and Detail tiles plus painted flags), not the Collision layer, and animations come
from `doc.tile_animations`.

`session.push()` first asks `Workspace.follow_up()` for edits that go with the command (deleting a door's door
back, moving its arrival). Edits on other maps are pushed on their tabs' undo stacks and linked: undoing or redoing
one also undoes or redoes the others, as long as each is the latest edit on its own stack.

**To add a tool**, subclass `Tool` in `tools.py`, set `kinds` (the layer kinds it works on), and add it to `ALL_TOOLS`.
The toolbar, menu and shortcut follow automatically. **To add a collision flag**, add it to `FLAGS` in `model/flags.py`
and to `src/TileFlags.hpp`.

## File format (version 2)

The full layout, with every field, is in [`docs/map-format.md`](../../docs/map-format.md). Grids (`tiles`, `flags`) are
row-major, written one map row per line, with -1 for an empty tile. Object coordinates are pixels from the top-left.
The tileset path is relative to the map file.

Layers are listed bottom to top; Base is always first and the Detail layer (`"kind": "detail"`) second. Maps saved
before the Detail layer existed get an empty one when the editor opens them, and keep it when saved.

The file also keeps **`cells`** (`[Base tile, Collision flags]` per cell, the version 1 layout). The game used
to read it; it reads `layers` now, so `WRITE_LEGACY_CELLS = False` in `model/fileio.py` would stop the editor
writing it. Old version 1 maps open fine and are converted when saved. The flags in `cells` are only the
painted ones; tiles' own flags are in the tileset's file. A map's `animations` list is empty unless its tileset
file couldn't be written.

## Tile properties file (`<image>.tiles.json`)

```json
{
  "format": "classclass-tiles",
  "version": 1,
  "tile_width": 16,
  "tile_height": 16,
  "tiles": [
    {"tile": 1441, "flags": 1},
    {"tile": 1503, "flags": 2}
  ],
  "animations": [
    {"tile": 220, "frames": [{"tile": 220, "duration": 550}, {"tile": 221, "duration": 550}]}
  ]
}
```

`flags` are the `TileFlags.hpp` bits, as in the Collision layer: 1 Solid, 2 Water, 4 Damage, 8 Interactive, 16 Slow,
32 Monster spawn, added together. Only tiles with flags are listed, one per line. `animations` uses the same layout as a map's.

The game's `MapLoader::load()` reads it after the map: it looks for the map's tileset path plus `.tiles.json`
(`assets/tileset.png.tiles.json`), adds each tile's flags to every cell whose Base or Detail tile it is, and uses the file's
animation for a tile over one the map has. A missing file adds nothing. A broken file stops the map from loading,
with the reason on stderr. A file for another tile size is ignored, with a warning.

## world.json

```json
{"format": "classclass-world", "version": 1, "name": "assets", "cell_width": 320, "cell_height": 240,
  "maps": [
    {"map": "field-a", "x": 0, "y": 0, "width": 320, "height": 240, "col": 0, "row": 0},
    {"map": "field-b", "x": 320, "y": 0, "width": 320, "height": 240, "col": 1, "row": 0},
    {"map": "house1", "x": 0, "y": -480, "width": 320, "height": 240, "col": 0, "row": -2}
  ]
}
```

`cell_width` and `cell_height` are the size of one grid cell in pixels. When a project has none yet, the editor
uses the most common map size. Cell `(col, row)` has its top-left corner at `(col * cell_width, row * cell_height)`,
and `col` and `row` can be negative.

`map` is the name `MapLoader::load` takes. `x`, `y` are the map's top-left corner in world pixels; `width` and
`height` are its size in pixels, written so the game doesn't have to open every map to lay out the world. `col` and
`row` are the cell the map's top-left corner is in; a map off the grid has neither. A map covers
`ceil(width / cell_width)` columns and `ceil(height / cell_height)` rows from there.

The editor writes this file when the project opens and whenever maps are added, removed, resized (on save) or
moved. New maps go in free cells in a row below the others, with an empty cell between them, so they aren't
anyone's neighbour until you move them.

### Loading the world in the game

1. Read `world.json` once at startup. For each map that has `col`/`row`, record it in every cell it covers:
   `cells[{col + i, row + j}] = {map, x, y}` for `i` below its column count and `j` below its row count.
2. Start on any map with `MapLoader::load(name)`, and remember its `x`, `y`.
3. When the player walks off an edge, work out where they are in the world: `world = map.x + player.x` (and the
   same for y). The cell is `floor(world / cell_width)`, `floor(world / cell_height)`. If `cells` has another map
   there, load it and put the player at `world - newMap.x` (and y). If not, that edge is a wall.
4. Doors don't use the grid: a `door` zone's `to_map`, `to_x`, `to_y` say which map to load and which cell of it
   the player arrives on (see Doors above).

Maps that touch no other map (house interiors) need no special case: no neighbouring cell has a map, so the
player can only leave them through a door.
