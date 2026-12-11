# ClassClass map editor

```
python3 tools/tilemap_editor.py [map.json]     # needs PyQt5: sudo apt install python3-pyqt5
```

It reopens the last project with the maps you had open. Press **F1** in the editor for keyboard shortcuts.

## Layers

| Layer | Grid? | Purpose |
|---|---|---|
| **Base** (fixed, always bottom) | yes | ground tiles |
| custom tile layers (any number) | yes | decoration, walls; put one above Objects to draw over the player (roofs, tree tops) |
| **Objects** (fixed) | no | free-positioned tile sprites, **zones** (rectangles: doors, triggers) and **points** (spawns), each with a name, a type and typed custom properties |
| **Collision** (fixed, always top) | yes | `TileFlags.hpp` bits per cell, shown as a coloured overlay, not drawn by the game |

## Projects, tabs and the World

A project is a maps folder (`assets/` here) plus `world.json` in that folder. Opening a map opens its folder as
the project; **File > Open Project Folder** switches to another one. The **Project** panel lists every map in the
folder (subfolders included); double-click one to open it. **File > New Map** (`Ctrl+N`) asks for a name and saves
the new map in the project folder straight away.

Each open map has its own tab and its own undo history. `Ctrl+Tab` / `Ctrl+Shift+Tab` switch tabs, `Ctrl+W` closes
one, and **File > Save All** (`Ctrl+Alt+S`) saves every map with unsaved changes (tabs show `*`).

The first tab, **World** (`Ctrl+Shift+W`), shows every map of the project at its place in `world.json`. Drag a map
to move it: it snaps to the tile grid and to the edges of maps near it. Edges where two maps touch are drawn in
blue; those maps are neighbours, and the game can scroll from one to the other. A map that overlaps another gets a
red border. Lines between maps are doors: green for a door and its door back, a dashed orange arrow for a door
with no door back, a blue arrow for a one-way door. A red dot marks a door whose map is missing. Moves are saved
to `world.json` at once and have their own undo history (Ctrl+Z while the World tab is showing). Double-click a
map to open it.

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

Tile animations belong to tile ids (like Tiled). Every cell or tile object using an animated tile plays it, the map preview animates live, and a ▶ badge marks animated cells (View > Animation Markers, `M`).

## Code layout

```
mapeditor/
  app.py              entry point (QApplication, theme, reopen the last project and its tabs)
  model/              pure Python, no Qt: unit-testable
    document.py       MapDocument, GridLayer, ObjectLayer, MapObject, Frame, frame_at()
    edits.py          Stamp + grid algorithms (brush, rectangle, flood fill, lines)
    doors.py          door links, map names, arrival checks, door pairs, Check Doors
    project.py        Project (world.json), map placement, seams, overlap, snapping
    fileio.py         JSON load/save, legacy conversion, validation
    flags.py          collision flags (must match src/TileFlags.hpp)
    cpp.py            optional C++ snippet export / tile.hpp name import
  ui/
    session.py        EditorSession (shared state + signals; the only way panels communicate) and MapTab
                      (one per open map: document, path, undo stack, selection)
    commands.py       QUndoCommands. Every edit is one, so everything is undoable. push_linked() for
                      edits on several maps that undo together
    workspace.py      the open project: map list, documents of maps that aren't open, door links between
                      maps, keeping door pairs in step, world.json positions
    world_view.py     the World tab
    project_panel.py  the Project panel
    tools.py          Select, Brush, Eraser, Fill, Rectangle, Point, Door, Picker
    map_canvas.py     drawing (layers, animation, markers, overlay) + mouse/zoom/pan
    main_window.py    menus, toolbars, docks, files, settings
    tileset_panel.py  layers_panel.py  properties_panel.py  collision_panel.py
    animation_dialog.py  door_dialog.py  dialogs.py  icons.py (drawn in code)  theme.py
  tests/              python3 -m unittest discover -s mapeditor/tests -t .   (run from tools/)
```

How data flows: a panel or tool builds an undo command → `session.push(cmd)` → the command changes the
`MapDocument` of the tab it was made for and calls that tab's `notify_*()` method → the session emits signals
(only for the tab on screen) → views repaint. Live drags (brush strokes, moving objects) change the document
directly, then push one command with `applied=True` when the mouse is released.

`session.push()` first asks `Workspace.follow_up()` for edits that go with the command (deleting a door's door
back, moving its arrival). Edits on other maps are pushed on their tabs' undo stacks and linked: undoing or redoing
one also undoes or redoes the others, as long as each is the latest edit on its own stack.

**To add a tool**, subclass `Tool` in `tools.py`, set `kinds` (the layer kinds it works on), and add it to `ALL_TOOLS`.
The toolbar, menu and shortcut follow automatically. **To add a collision flag**, add it to `FLAGS` in `model/flags.py`
and to `src/TileFlags.hpp`.

## File format (version 2)

See the docstring at the top of `model/fileio.py` for the full layout. Grids (`tiles`, `flags`) are
row-major, written one map row per line, with -1 for an empty tile. Object coordinates are pixels from the top-left.
The tileset path is relative to the map file.

The file also keeps **`cells`** (`[Base tile, Collision flags]` per cell, the version 1 layout), because that's what
the game's current `MapLoader` reads. Once the game reads `layers`, set `WRITE_LEGACY_CELLS = False` in
`model/fileio.py`. Old version 1 maps open fine and are converted when saved.

## world.json

```json
{"format": "classclass-world", "version": 1, "name": "assets",
  "maps": [
    {"map": "house1", "x": 0, "y": 0, "width": 320, "height": 240},
    {"map": "house1-room2", "x": 320, "y": 0, "width": 320, "height": 240}
  ]
}
```

`map` is the name `MapLoader::load` takes. `x`, `y` are the map's top-left corner in world pixels; `width` and
`height` are its size in pixels, written so the game doesn't have to open every map to lay out the world. The
editor writes this file when the project opens and whenever maps are added, removed, resized (on save) or moved.
New maps are placed in a row below the others until you move them.
