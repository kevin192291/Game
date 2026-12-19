"""Map editing tools.

A tool gets mouse events in map coordinates from the canvas and changes the map through undo
commands. Which layer kinds a tool works on is in `kinds`.

Hovering shows a mockup of what a click would do: preview_cells() / preview_objects() say what
would change, and the canvas draws that in place of the real cells, inside the normal layer
order (so layers above still cover it). A tool that changes several layers at once (Paste) says
so in preview_layers() instead. paint() only adds the outline on top.
The toolbar disables tools that don't apply to the active layer.

    tool          tile layers / Base     Collision          Objects
    Select (S)    select cells           select cells       select, move, resize
    Brush (B)     paint the stamp        paint flags        place tile objects
    Eraser (E)    clear cells            clear flags        delete objects
    Fill (F)      bucket fill            bucket fill        -
    Rect (R)      fill a rectangle       fill a rectangle   draw a zone (doors, triggers)
    Point (P)     -                      -                  place a point (spawns)
    Monster (K)   (switches to Objects)  flag monster-spawn cells   place a 💀 monster spawn point, never snapped
    Door (D)    (switches to Objects)  (switches)         draw a door zone, then pick where it leads
    Picker (I)    pick a tile            pick flags         pick a tile object's tile
    Paste         put copied cells down, on every layer they were copied from (Edit > Paste, Ctrl+V)
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QPainter, QPen

from ..model import EMPTY_TILE, LayerKind, MapObject
from ..model.clip import clamp_rect, matching_layer, missing_layers, paste_changes
from ..model.doors import clamp_zone
from ..model.edits import flood_changes, line, normalized, rect_changes, stamp_changes
from ..model.flags import FLAGS, MONSTER_SPAWN, describe
from . import theme
from .commands import AddObjectsCommand, ChangeObjectCommand, EditCellsCommand, GroupCommand, RemoveObjectsCommand
from .icons import SKULL, emoji_pixmap

GRID_KINDS = frozenset({LayerKind.BASE, LayerKind.DETAIL, LayerKind.TILES, LayerKind.COLLISION})
OBJECT_KINDS = frozenset({LayerKind.OBJECTS})


@dataclass
class MapEvent:
    """A mouse position in map pixels (px, py) and the cell it falls in (cx, cy)."""
    px: float
    py: float
    cx: int
    cy: int
    modifiers: int = 0

    @property
    def shift(self) -> bool:
        return bool(self.modifiers & Qt.ShiftModifier)


class Tool:
    key = ''
    label = ''
    shortcut = ''
    icon = ''
    kinds: frozenset = frozenset()
    hints: dict = {}   # LayerKind -> status bar hint
    switches_to: LayerKind | None = None   # picking the tool on another layer switches to this layer kind

    def __init__(self, session, canvas) -> None:
        self.session = session
        self.canvas = canvas
        self._cache: tuple | None = None   # (key, value) of the last computed preview
        session.mapChanged.connect(self._forget_preview)
        session.documentReplaced.connect(self._forget_preview)

    @property
    def doc(self):
        return self.session.doc

    @property
    def layer(self):
        return self.session.active_layer

    def applies_to(self, layer) -> bool:
        return layer.kind in self.kinds

    def hint(self) -> str:
        kind = self.layer.kind
        return self.hints.get(kind) or self.hints.get('grid' if kind in GRID_KINDS else 'objects', '')

    def tooltip(self) -> str:
        return f'{self.label} ({self.shortcut})'

    def cursor(self) -> Qt.CursorShape:
        return Qt.CrossCursor

    # Mouse events. press/drag/release are for the left button.
    def press(self, e: MapEvent) -> None: ...
    def drag(self, e: MapEvent) -> None: ...
    def release(self, e: MapEvent) -> None: ...
    def hover(self, e: MapEvent) -> None: ...
    def cancel(self) -> None: ...

    def paint(self, p: QPainter) -> None:
        """Draw the tool's outline/cursor. The painter is in canvas (device) pixels."""

    def preview_cells(self) -> dict[int, int] | None:
        """For a grid layer: {cell index: value} a click (or the current drag) would put down."""
        return None

    def preview_objects(self) -> list[MapObject]:
        """For the Objects layer: tile objects a click would place."""
        return []

    def preview_layers(self) -> dict | None:
        """For a tool that changes several layers: {layer: {cell index: value}}. None: see preview_cells()."""
        return None

    def escape(self) -> bool:
        """Esc was pressed while not dragging. True if the tool used it (the canvas then does nothing else)."""
        return False

    def _forget_preview(self) -> None:
        self._cache = None

    def _cached(self, key, compute):
        """compute() once per key. The canvas repaints often (animations), and a fill preview isn't free."""
        if self._cache is None or self._cache[0] != key:
            self._cache = (key, compute())
        return self._cache[1]

    # --- shared helpers ---------------------------------------------------------------------
    def _object_origin(self, e: MapEvent) -> tuple[int, int]:
        """Top-left of a tile-sized object centred on the cursor (or snapped to its cell)."""
        tw, th = self.doc.tile_width, self.doc.tile_height
        if self.session.snap_objects:
            return e.cx * tw, e.cy * th
        return round(e.px - tw / 2), round(e.py - th / 2)

    def _stamp_outline(self, p: QPainter, x: int, y: int, w: int, h: int) -> None:
        """Outline around the cells a stamp or rectangle covers (the mockup itself is drawn by the canvas)."""
        _outline(p, self.canvas.cell_rect(x, y, w, h), theme.TILE_SELECTION)


def _outline(p: QPainter, rect, color: str, dashed: bool = False) -> None:
    pen = QPen(QColor(color), 2)
    if dashed:
        pen.setStyle(Qt.DashLine)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(rect).adjusted(1, 1, -1, -1))


class _Stroke:
    """Collects a drag's cell changes, applied live, then pushed as one undo command."""

    def __init__(self, session, layer) -> None:
        self.session, self.layer = session, layer
        self.old: dict[int, int] = {}

    def set(self, changes: dict[int, int]) -> None:
        data, changed = self.layer.data, False
        for i, value in changes.items():
            if data[i] != value:
                self.old.setdefault(i, data[i])
                data[i] = value
                changed = True
        if changed:
            self.session.notify_cells()

    def commit(self, text: str) -> None:
        changes = {i: (old, self.layer.data[i]) for i, old in self.old.items() if old != self.layer.data[i]}
        if changes:
            self.session.push(EditCellsCommand(self.session, self.layer, changes, text, applied=True))


def _push_cells(session, layer, changes: dict[int, int], text: str) -> None:
    diff = {i: (layer.data[i], v) for i, v in changes.items() if layer.data[i] != v}
    if diff:
        session.push(EditCellsCommand(session, layer, diff, text))


# --- tools ----------------------------------------------------------------------------------

class SelectTool(Tool):
    key, label, shortcut, icon = 'select', 'Select', 'S', 'select'
    kinds = GRID_KINDS | OBJECT_KINDS
    hints = {'objects': 'Click an object to select it. Drag to move it, or drag a rectangle\'s corner '
                        'handle to resize it. Arrow keys nudge (Shift: a whole tile).',
             'grid': 'Drag to select cells. Ctrl+C copies them from every visible layer; Ctrl+V pastes them, '
                     'on this map or another one. Esc: select nothing.'}

    def __init__(self, session, canvas) -> None:
        super().__init__(session, canvas)
        self.mode = None
        self.before: dict | None = None
        self.grab = (0.0, 0.0)
        self.anchor: tuple[int, int] | None = None   # where a cell selection drag started
        self.previous: tuple | None = None           # the cell selection before it, for Esc

    def cursor(self) -> Qt.CursorShape:
        return Qt.CrossCursor if self.layer.is_grid else Qt.ArrowCursor

    def escape(self) -> bool:
        if self.session.cell_selection is None:
            return False
        self.session.set_cell_selection(None)
        return True

    # --- cells (tile layers and Collision) ---------------------------------------------------
    def _select_cells(self, e: MapEvent) -> None:
        x0, y0 = self.anchor
        self.session.set_cell_selection(clamp_rect(self.doc, normalized(x0, y0, e.cx, e.cy)))

    def press(self, e: MapEvent) -> None:
        if self.layer.is_grid:
            self.previous = self.session.cell_selection
            if self.doc.in_bounds(e.cx, e.cy):
                self.anchor = (e.cx, e.cy)
                self._select_cells(e)
            else:
                self.anchor = None
                self.session.set_cell_selection(None)   # a click off the map selects nothing
            return
        if not self.layer.visible:
            self.session.editable(self.layer)   # posts the 'layer is hidden' hint
            return
        selected = self.session.selected
        if selected is not None and self.canvas.on_resize_handle(selected, e):
            target, self.mode = selected, 'resize'
        else:
            target = self.canvas.object_at(e.px, e.py)
            self.session.select(target)
            self.mode = 'move' if target else None
        if self.mode and not self.session.editable(self.layer):
            self.mode = None
        if self.mode:
            self.before = target.state()
            self.grab = (e.px - target.x, e.py - target.y)

    def drag(self, e: MapEvent) -> None:
        if self.anchor is not None:
            self._select_cells(e)
            return
        obj = self.session.selected
        if not self.mode or obj is None:
            return
        tw, th = self.doc.tile_width, self.doc.tile_height
        snap = self.session.snap_objects != e.shift   # Shift inverts snapping while dragging
        if self.mode == 'move':
            x, y = e.px - self.grab[0], e.py - self.grab[1]
            x, y = (round(x / tw) * tw, round(y / th) * th) if snap else (round(x), round(y))
            changed = (x, y) != (obj.x, obj.y)
            obj.x, obj.y = x, y
        else:
            w, h = e.px - obj.x, e.py - obj.y
            w, h = (max(tw, round(w / tw) * tw), max(th, round(h / th) * th)) if snap else (max(1, round(w)), max(1, round(h)))
            changed = (w, h) != (obj.width, obj.height)
            obj.width, obj.height = w, h
        if changed:
            self.session.notify_object(obj)

    def release(self, e: MapEvent) -> None:
        if self.anchor is not None:
            self.anchor = None
            rect = self.session.cell_selection
            if rect is not None:
                w, h = rect[2] - rect[0] + 1, rect[3] - rect[1] + 1
                self.session.message.emit(f'Selected {w} x {h} cells. Ctrl+C copies them from every visible layer.')
            return
        obj = self.session.selected
        if self.mode and obj is not None and obj.state() != self.before:
            text = 'Move object' if self.mode == 'move' else 'Resize object'
            self.session.push(ChangeObjectCommand(self.session, obj, self.before, obj.state(), text, applied=True))
        self.mode, self.before = None, None

    def cancel(self) -> None:
        if self.anchor is not None:
            self.anchor = None
            self.session.set_cell_selection(self.previous)
            return
        obj = self.session.selected
        if self.mode and obj is not None and self.before:
            obj.apply(self.before)
            self.session.notify_object(obj)
        self.mode, self.before = None, None

    def hover(self, e: MapEvent) -> None:
        if self.layer.is_grid:
            self.canvas.setCursor(Qt.CrossCursor)
            return
        selected = self.session.selected
        if selected is not None and self.canvas.on_resize_handle(selected, e):
            self.canvas.setCursor(Qt.SizeFDiagCursor)
        elif self.canvas.object_at(e.px, e.py) is not None:
            self.canvas.setCursor(Qt.SizeAllCursor)
        else:
            self.canvas.setCursor(Qt.ArrowCursor)


class BrushTool(Tool):
    key, label, shortcut, icon = 'brush', 'Brush', 'B', 'brush'
    kinds = GRID_KINDS | OBJECT_KINDS
    hints = {
        'grid': 'Click or drag to paint the tiles selected in the Tileset panel. Right-click a cell to pick its tile.',
        LayerKind.COLLISION: 'Click or drag to paint the flags ticked in the Collision panel. Right-click to pick a cell\'s flags.',
        'objects': 'Click to place the selected tile as a free-positioned object (Snap off: centred on the cursor).',
    }

    def __init__(self, session, canvas) -> None:
        super().__init__(session, canvas)
        self.stroke: _Stroke | None = None
        self.last = (0, 0)

    def press(self, e: MapEvent) -> None:
        if not self.session.editable(self.layer):
            return
        if self.layer.is_grid:
            self.stroke = _Stroke(self.session, self.layer)
            self.last = (e.cx, e.cy)
            self._paint(e.cx, e.cy)
        else:
            self._place_objects(e)

    def drag(self, e: MapEvent) -> None:
        if self.stroke is None:
            return
        for x, y in line(*self.last, e.cx, e.cy)[1:]:
            self._paint(x, y)
        self.last = (e.cx, e.cy)

    def release(self, e: MapEvent) -> None:
        if self.stroke is not None:
            self.stroke.commit('Paint flags' if self.layer.kind is LayerKind.COLLISION else 'Paint tiles')
            self.stroke = None

    def cancel(self) -> None:
        self.release(None)

    def _paint(self, x: int, y: int) -> None:
        stamp = self.session.paint_stamp(self.layer)
        self.stroke.set(stamp_changes(self.doc.width, self.doc.height, x, y, stamp))

    def _stamp_objects(self, e: MapEvent, take_id) -> list[MapObject]:
        stamp, doc = self.session.stamp, self.doc
        x0, y0 = self._object_origin(e)
        return [MapObject(id=take_id(), x=x0 + dx * doc.tile_width, y=y0 + dy * doc.tile_height,
                          width=doc.tile_width, height=doc.tile_height, tile=stamp.at(dx, dy))
                for dy in range(stamp.height) for dx in range(stamp.width) if stamp.at(dx, dy) != EMPTY_TILE]

    def _place_objects(self, e: MapEvent) -> None:
        if not self.session.tileset.has(self.session.stamp.first):
            self.session.message.emit('Pick a tile in the Tileset panel first.')
            return
        objects = self._stamp_objects(e, self.doc.take_object_id)
        text = 'Place tile object' if len(objects) == 1 else f'Place {len(objects)} tile objects'
        self.session.push(AddObjectsCommand(self.session, self.layer, objects, text))

    def preview_cells(self) -> dict[int, int] | None:
        e = self.canvas.hover
        if e is None:
            return None
        return stamp_changes(self.doc.width, self.doc.height, e.cx, e.cy, self.session.paint_stamp(self.layer))

    def preview_objects(self) -> list[MapObject]:
        e = self.canvas.hover
        if e is None or not self.session.tileset.has(self.session.stamp.first):
            return []
        return self._stamp_objects(e, lambda: 0)

    def paint(self, p: QPainter) -> None:
        e = self.canvas.hover
        if e is None:
            return
        if self.layer.is_grid:
            stamp = self.session.paint_stamp(self.layer)
            self._stamp_outline(p, e.cx, e.cy, stamp.width, stamp.height)
        else:
            x0, y0 = self._object_origin(e)
            stamp, doc = self.session.stamp, self.doc
            _outline(p, self.canvas.map_rect(x0, y0, stamp.width * doc.tile_width, stamp.height * doc.tile_height),
                     theme.TILE_SELECTION, dashed=True)


class EraserTool(Tool):
    key, label, shortcut, icon = 'eraser', 'Eraser', 'E', 'eraser'
    kinds = GRID_KINDS | OBJECT_KINDS
    hints = {'grid': 'Click or drag to clear cells.', LayerKind.COLLISION: 'Click or drag to clear collision flags.',
             'objects': 'Click or drag over objects to delete them.'}

    def __init__(self, session, canvas) -> None:
        super().__init__(session, canvas)
        self.stroke: _Stroke | None = None
        self.erasing_objects = False
        self.macro_open = False
        self.last = (0, 0)
        self.kept_tile: int | None = None   # erased collision over a tile that has collision of its own

    def press(self, e: MapEvent) -> None:
        if not self.session.editable(self.layer):
            return
        self.kept_tile = None
        if self.layer.is_grid:
            self.stroke = _Stroke(self.session, self.layer)
            self.last = (e.cx, e.cy)
            self._erase(e.cx, e.cy)
        else:
            self.erasing_objects = True
            self._erase_object(e)

    def drag(self, e: MapEvent) -> None:
        if self.stroke is not None:
            for x, y in line(*self.last, e.cx, e.cy)[1:]:
                self._erase(x, y)
            self.last = (e.cx, e.cy)
        elif self.erasing_objects:
            self._erase_object(e)

    def release(self, e: MapEvent) -> None:
        if self.stroke is not None:
            self.stroke.commit('Erase')
            self.stroke = None
            if self.kept_tile is not None:
                tile = self.kept_tile
                self.session.message.emit(
                    f'Tile {tile} has collision of its own ({describe(self.doc.tile_flags(tile))}), so its cells keep it. '
                    'Right-click the tile in the Tileset panel to change it.')
                self.kept_tile = None
        if self.macro_open:
            self.session.undo.endMacro()
        self.erasing_objects = self.macro_open = False

    def cancel(self) -> None:
        self.release(None)

    def preview_cells(self) -> dict[int, int] | None:
        e = self.canvas.hover
        if e is None or not self.doc.in_bounds(e.cx, e.cy):
            return None
        return {self.doc.index(e.cx, e.cy): self.layer.empty}

    def _erase(self, x: int, y: int) -> None:
        doc = self.doc
        if doc.in_bounds(x, y):
            i = doc.index(x, y)
            self.stroke.set({i: self.layer.empty})
            if self.layer.kind is LayerKind.COLLISION:
                self.kept_tile = next((t for t in doc.colliding_tiles(i) if doc.tile_flags(t)), self.kept_tile)

    def _erase_object(self, e: MapEvent) -> None:
        obj = self.canvas.object_at(e.px, e.py)
        if obj is None:
            return
        if not self.macro_open:   # opened lazily so a miss doesn't leave an empty undo step
            self.session.undo.beginMacro('Delete objects')
            self.macro_open = True
        self.session.push(RemoveObjectsCommand(self.session, self.layer, [obj]))

    def paint(self, p: QPainter) -> None:
        e = self.canvas.hover
        if e is None:
            return
        if self.layer.is_grid:
            _outline(p, self.canvas.cell_rect(e.cx, e.cy), theme.ERASE)
        else:
            obj = self.canvas.object_at(e.px, e.py)
            if obj is not None:
                _outline(p, self.canvas.object_rect(obj, pad=3), theme.ERASE)


class FillTool(Tool):
    key, label, shortcut, icon = 'fill', 'Bucket fill', 'F', 'fill'
    kinds = GRID_KINDS
    hints = {'grid': 'Click to fill the connected area of matching cells with the selected tiles.',
             LayerKind.COLLISION: 'Click to fill the connected area of matching flags with the ticked flags.'}

    def press(self, e: MapEvent) -> None:
        if not self.session.editable(self.layer):
            return
        doc = self.doc
        changes = flood_changes(self.layer.data, doc.width, doc.height, e.cx, e.cy, self.session.paint_stamp(self.layer))
        _push_cells(self.session, self.layer, changes, 'Bucket fill')

    def preview_cells(self) -> dict[int, int] | None:
        e, layer, doc = self.canvas.hover, self.layer, self.doc
        if e is None:
            return None
        stamp = self.session.paint_stamp(layer)
        return self._cached(('fill', id(layer), e.cx, e.cy, stamp),
                            lambda: flood_changes(layer.data, doc.width, doc.height, e.cx, e.cy, stamp))

    def paint(self, p: QPainter) -> None:
        e = self.canvas.hover
        if e is not None:
            _outline(p, self.canvas.cell_rect(e.cx, e.cy), theme.TILE_SELECTION)


class RectTool(Tool):
    key, label, shortcut, icon = 'rect', 'Rectangle', 'R', 'rect'
    kinds = GRID_KINDS | OBJECT_KINDS
    hints = {'grid': 'Drag to fill a rectangle with the selected tiles (the pattern repeats).',
             LayerKind.COLLISION: 'Drag to fill a rectangle with the ticked flags.',
             'objects': 'Drag to draw a zone, for example a trigger. Click for a one-tile zone. Set its type and '
                        'properties in the Properties panel. (For doors, the Door tool (D) does it all.)'}

    def __init__(self, session, canvas) -> None:
        super().__init__(session, canvas)
        self.start: MapEvent | None = None
        self.end: MapEvent | None = None

    def press(self, e: MapEvent) -> None:
        if self.session.editable(self.layer):
            self.start = self.end = e

    def drag(self, e: MapEvent) -> None:
        if self.start is not None:
            self.end = e
            self.canvas.update()

    def release(self, e: MapEvent) -> None:
        if self.start is None:
            return
        start, self.start, self.end = self.start, None, None
        doc = self.doc
        if self.layer.is_grid:
            changes = rect_changes(doc.width, doc.height, start.cx, start.cy, e.cx, e.cy, self.session.paint_stamp(self.layer))
            _push_cells(self.session, self.layer, changes, 'Fill rectangle')
        else:
            x, y, w, h = self._zone(start, e)
            obj = MapObject(id=doc.take_object_id(), x=x, y=y, width=w, height=h)
            self.session.push(AddObjectsCommand(self.session, self.layer, [obj], 'Add zone'))

    def cancel(self) -> None:
        self.start = self.end = None

    def preview_cells(self) -> dict[int, int] | None:
        a, b = (self.start, self.end) if self.start is not None else (self.canvas.hover, self.canvas.hover)
        if a is None or b is None:
            return None
        layer, doc, stamp = self.layer, self.doc, self.session.paint_stamp(self.layer)
        return self._cached(('rect', id(layer), a.cx, a.cy, b.cx, b.cy, stamp),
                            lambda: rect_changes(doc.width, doc.height, a.cx, a.cy, b.cx, b.cy, stamp))

    def _zone(self, a: MapEvent, b: MapEvent) -> tuple[int, int, int, int]:
        tw, th = self.doc.tile_width, self.doc.tile_height
        if self.session.snap_objects or (abs(a.px - b.px) < 3 and abs(a.py - b.py) < 3):
            left, top, right, bottom = normalized(a.cx, a.cy, b.cx, b.cy)
            return left * tw, top * th, (right - left + 1) * tw, (bottom - top + 1) * th
        left, top = round(min(a.px, b.px)), round(min(a.py, b.py))
        return left, top, max(1, round(max(a.px, b.px)) - left), max(1, round(max(a.py, b.py)) - top)

    def paint(self, p: QPainter) -> None:
        canvas = self.canvas
        if self.start is None:
            e = canvas.hover
            if e is not None:
                _outline(p, canvas.cell_rect(e.cx, e.cy), theme.TILE_SELECTION, dashed=True)
            return
        a, b = self.start, self.end
        if self.layer.is_grid:
            left, top, right, bottom = normalized(a.cx, a.cy, b.cx, b.cy)
            self._stamp_outline(p, left, top, right - left + 1, bottom - top + 1)
        else:
            x, y, w, h = self._zone(a, b)
            rect = canvas.map_rect(x, y, w, h)
            color = QColor(theme.ACCENT)
            fill = QColor(color)
            fill.setAlpha(50)
            p.fillRect(rect, fill)
            _outline(p, rect, theme.ACCENT, dashed=True)


class PointTool(Tool):
    key, label, shortcut, icon = 'point', 'Point', 'P', 'point'
    kinds = OBJECT_KINDS
    hints = {'objects': 'Click to place a point, for example a spawn point that a door sends the player to.'}

    def _position(self, e: MapEvent) -> tuple[int, int]:
        if self.session.snap_objects:
            return e.cx * self.doc.tile_width + self.doc.tile_width // 2, e.cy * self.doc.tile_height + self.doc.tile_height // 2
        return round(e.px), round(e.py)

    def release(self, e: MapEvent) -> None:
        if not self.session.editable(self.layer):
            return
        x, y = self._position(e)
        obj = MapObject(id=self.doc.take_object_id(), x=x, y=y)
        self.session.push(AddObjectsCommand(self.session, self.layer, [obj], 'Add point'))

    def paint(self, p: QPainter) -> None:
        e = self.canvas.hover
        if e is None:
            return
        c = self.canvas.map_point(*self._position(e))
        p.setPen(QPen(QColor(theme.ACCENT), 1.5, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(c, 7, 7)


MONSTER_SPAWN_TYPE = 'monster_spawn'


def is_monster_spawn(obj: MapObject) -> bool:
    return obj.shape == 'point' and obj.type == MONSTER_SPAWN_TYPE


class MonsterSpawnTool(Tool):
    """💀 On Objects: a monster spawn point exactly where you click, never snapped to the grid.
    On Collision: flags whole cells as monster spawns (TILE_MONSTER_SPAWN), one click or a drag."""
    key, label, shortcut, icon = 'monster', 'Monster spawn', 'K', 'skull'
    kinds = OBJECT_KINDS | {LayerKind.COLLISION}
    switches_to = LayerKind.OBJECTS
    hints = {'objects': 'Click to place a monster spawn exactly where you click (never snapped to the grid). '
                        'On the Collision layer, this tool flags whole cells instead.',
             LayerKind.COLLISION: 'Click or drag to flag cells as monster spawns. Start on a flagged cell to unflag '
                                  'cells instead. On the Objects layer, this tool places a spawn point anywhere.'}

    def __init__(self, session, canvas) -> None:
        super().__init__(session, canvas)
        self.stroke: _Stroke | None = None
        self.adding = True   # the stroke flags cells (True) or unflags them (False)
        self.last = (0, 0)

    def _flagged(self, x: int, y: int) -> bool:
        doc = self.doc
        return doc.in_bounds(x, y) and bool(self.layer.data[doc.index(x, y)] & MONSTER_SPAWN)

    def _cell_value(self, x: int, y: int, adding: bool) -> dict[int, int]:
        doc = self.doc
        if not doc.in_bounds(x, y):
            return {}
        i = doc.index(x, y)
        value = self.layer.data[i]
        return {i: value | MONSTER_SPAWN if adding else value & ~MONSTER_SPAWN}

    # --- Collision: flag cells ------------------------------------------------------------------
    def press(self, e: MapEvent) -> None:
        if not self.layer.is_grid or not self.session.editable(self.layer):
            return
        self.adding = not self._flagged(e.cx, e.cy)
        self.stroke = _Stroke(self.session, self.layer)
        self.last = (e.cx, e.cy)
        self.stroke.set(self._cell_value(e.cx, e.cy, self.adding))

    def drag(self, e: MapEvent) -> None:
        if self.stroke is None:
            return
        for x, y in line(*self.last, e.cx, e.cy)[1:]:
            self.stroke.set(self._cell_value(x, y, self.adding))
        self.last = (e.cx, e.cy)

    def release(self, e: MapEvent) -> None:
        if self.stroke is not None:
            self.stroke.commit('Flag monster spawns' if self.adding else 'Unflag monster spawns')
            self.stroke = None
        elif e is not None and not self.layer.is_grid:
            self._place(e)

    def cancel(self) -> None:
        if self.stroke is not None:
            self.stroke.commit('Flag monster spawns' if self.adding else 'Unflag monster spawns')
            self.stroke = None

    def preview_cells(self) -> dict[int, int] | None:
        e = self.canvas.hover
        if e is None:
            return None
        adding = self.adding if self.stroke is not None else not self._flagged(e.cx, e.cy)
        return self._cell_value(e.cx, e.cy, adding) or None

    # --- Objects: a free spawn point ------------------------------------------------------------
    def _place(self, e: MapEvent) -> None:
        if not self.session.editable(self.layer):
            return
        obj = MapObject(id=self.doc.take_object_id(), x=round(e.px), y=round(e.py), type=MONSTER_SPAWN_TYPE)
        self.session.push(AddObjectsCommand(self.session, self.layer, [obj], 'Add monster spawn'))

    def paint(self, p: QPainter) -> None:
        e = self.canvas.hover
        if e is None:
            return
        if self.layer.is_grid:
            if self.doc.in_bounds(e.cx, e.cy):
                _outline(p, self.canvas.cell_rect(e.cx, e.cy), FLAGS[5].color)
            return
        size = self.canvas.monster_marker_size()
        c = self.canvas.map_point(round(e.px), round(e.py))
        p.setOpacity(0.6)
        p.drawPixmap(round(c.x() - size / 2), round(c.y() - size / 2), emoji_pixmap(SKULL, size))
        p.setOpacity(1.0)


@dataclass(frozen=True)
class NeighbourPick:
    """What a click on a greyed-out neighbouring map picks (PickerTool.neighbour_pick)."""
    neighbour: object                 # workspace.Neighbour
    cell: tuple[int, int]             # on the neighbour
    tile: int | None = None           # None: nothing to pick there, and note says why
    source: object = None             # the neighbour's layer the tile is on
    target: object = None             # this map's matching layer, which becomes active (None: it has none)
    note: str = ''


class PickerTool(Tool):
    key, label, shortcut, icon = 'picker', 'Picker', 'I', 'picker'
    kinds = GRID_KINDS | OBJECT_KINDS
    hints = {'grid': 'Click a cell to pick its tile (right-click does the same with any tool). On a greyed-out '
                     'neighbouring map it picks the tile on top and selects that layer here.',
             LayerKind.COLLISION: 'Click a cell to pick its flags.',
             'objects': 'Click a tile object to pick its tile.'}

    def press(self, e: MapEvent) -> None:
        self.pick(e)

    def neighbour_pick(self, e: MapEvent) -> NeighbourPick | None:
        """What picking at `e`, over a greyed-out neighbouring map, gets: the tile on top there (as it's
        drawn: the topmost visible tile layer with a tile in that cell), and the layer it's on. None if `e`
        isn't over a neighbour."""
        found = self.canvas.neighbour_at(e.px, e.py)
        if found is None:
            return None
        n, cell = found
        doc, other = self.doc, n.doc
        i = other.index(*cell)
        source = next((l for l in reversed(other.layers) if l.is_tiles and l.visible and l.data[i] != EMPTY_TILE), None)
        if source is None:
            return NeighbourPick(n, cell, note=f'Nothing to pick: that cell of {n.name} has no tiles.')
        if (other.tileset, other.tile_width, other.tile_height) != (doc.tileset, doc.tile_width, doc.tile_height):
            return NeighbourPick(n, cell, source=source,
                                 note=f'{n.name} uses another tileset or tile size, so its tile numbers would show '
                                      'other pictures here.')
        return NeighbourPick(n, cell, source.data[i], source, matching_layer(doc, source.kind, source.name))

    def pick(self, e: MapEvent) -> None:
        session, layer, doc = self.session, self.layer, self.doc
        if not doc.in_bounds(e.cx, e.cy) and self.canvas.neighbour_at(e.px, e.py) is not None:
            self._pick_from_neighbour(e)
            return
        if layer.is_grid:
            if not doc.in_bounds(e.cx, e.cy):
                return
            value = layer.data[doc.index(e.cx, e.cy)]
            if layer.kind is LayerKind.COLLISION:
                session.set_brush_flags(value)
                i = doc.index(e.cx, e.cy)
                from_tile = doc.tile_flags_at(i)
                tiles = ' and '.join(str(t) for t in doc.colliding_tiles(i) if doc.tile_flags(t))
                extra = (f' (the cell also has {describe(from_tile)} from tile {tiles}, set in the Tileset panel)'
                         if from_tile & ~value else '')
                session.message.emit(f'Picked flags: {describe(value)}{extra}')
            elif value == EMPTY_TILE:
                session.message.emit(f"That cell is empty on '{layer.name}'.")
            else:
                session.select_tile(value)
                session.message.emit(f'Picked tile {value}')
        else:
            obj = self.canvas.object_at(e.px, e.py)
            if obj is not None and obj.tile is not None:
                session.select_tile(obj.tile)
                session.message.emit(f'Picked tile {obj.tile}')

    def _pick_from_neighbour(self, e: MapEvent) -> None:
        """Take the tile on top there, and make the same layer of this map the active one, to carry on
        painting it where it was."""
        found = self.neighbour_pick(e)
        if found is None:
            return
        session = self.session
        if found.tile is None:
            session.message.emit(found.note)
            return
        session.select_tile(found.tile)
        x, y = found.cell
        text = f"Picked tile {found.tile} from {found.neighbour.name}'s {found.source.name} layer (cell {x}, {y})"
        if found.target is None:
            text += (f". This map has no layer called '{found.source.name}' (add one in the Layers panel), so "
                     f"'{session.active_layer.name}' stays active.")
        else:
            session.set_active_layer(found.target)   # its status bar hint comes first; this message replaces it
            text += f", and selected {found.target.name} here."
        session.message.emit(text)


class DoorTool(Tool):
    """Draw a door's zone, then the door dialog asks where it leads. Click a zone to edit its destination."""
    key, label, shortcut, icon = 'door', 'Door', 'D', 'door'
    kinds = OBJECT_KINDS
    switches_to = LayerKind.OBJECTS
    hints = {'objects': 'Drag over a doorway (or click one tile) to make a door, then choose where it leads. '
                        'Click an existing door to change where it goes.'}

    def __init__(self, session, canvas) -> None:
        super().__init__(session, canvas)
        self.start: MapEvent | None = None
        self.end: MapEvent | None = None
        self.pending: tuple[int, int, int, int] | None = None   # zone shown while the dialog is open

    def press(self, e: MapEvent) -> None:
        if self.session.editable(self.layer):
            self.start = self.end = e

    def drag(self, e: MapEvent) -> None:
        if self.start is not None:
            self.end = e
            self.canvas.update()

    def release(self, e: MapEvent) -> None:
        start, self.start, self.end = self.start, None, None
        if start is None or e is None:
            return
        if (start.cx, start.cy) == (e.cx, e.cy):
            obj = self.canvas.object_at(e.px, e.py)
            if obj is not None and obj.shape == 'rect':
                self.session.editDoorRequested.emit(obj, None)
                return
        zone = clamp_zone(self.doc, *normalized(start.cx, start.cy, e.cx, e.cy))
        if zone is None:
            self.session.message.emit('Draw the door on the map.')
            return
        self.pending = zone
        self.canvas.update()
        try:
            self.session.editDoorRequested.emit(None, zone)
        finally:
            self.pending = None
            self.canvas.update()

    def cancel(self) -> None:
        self.start = self.end = None

    def hover(self, e: MapEvent) -> None:
        obj = self.canvas.object_at(e.px, e.py)
        self.canvas.setCursor(Qt.PointingHandCursor if obj is not None and obj.shape == 'rect' else Qt.CrossCursor)

    def _paint_zone(self, p: QPainter, zone) -> None:
        rect = self.canvas.map_rect(*zone)
        fill = QColor(theme.ACCENT)
        fill.setAlpha(70)
        p.fillRect(rect, fill)
        _outline(p, rect, theme.ACCENT, dashed=True)

    def paint(self, p: QPainter) -> None:
        canvas = self.canvas
        if self.pending is not None:
            self._paint_zone(p, self.pending)
            return
        if self.start is not None and self.end is not None:
            zone = clamp_zone(self.doc, *normalized(self.start.cx, self.start.cy, self.end.cx, self.end.cy))
            if zone is not None:
                self._paint_zone(p, zone)
            return
        e = canvas.hover
        if e is None:
            return
        obj = canvas.object_at(e.px, e.py)
        if obj is not None and obj.shape == 'rect':
            _outline(p, canvas.object_rect(obj, pad=3), theme.ACCENT)
        elif self.doc.in_bounds(e.cx, e.cy):
            _outline(p, canvas.cell_rect(e.cx, e.cy), theme.ACCENT, dashed=True)


class PasteTool(Tool):
    """Puts down the copied cells (session.clipboard), top-left corner on the cell under the cursor.
    Each click pastes once more; Esc ends it. Not on the toolbar: Edit > Paste (Ctrl+V) starts it."""
    key, label, shortcut, icon = 'paste', 'Paste', 'Ctrl+V', 'select'
    kinds = GRID_KINDS | OBJECT_KINDS   # it pastes into the copied layers, whichever layer is active
    hints = {'grid': 'Click to paste the copied cells (top-left corner at the cursor). Esc to stop.',
             'objects': 'Click to paste the copied cells (top-left corner at the cursor). Esc to stop.'}

    def __init__(self, session, canvas) -> None:
        super().__init__(session, canvas)
        self.on_done = None   # called when Esc ends pasting

    def escape(self) -> bool:
        if self.on_done is not None:
            self.on_done()
        return True

    def _changes(self, e: MapEvent) -> dict:
        """{layer: {cell: value}} for the layers the paste can change: visible and not locked."""
        clip = self.session.clipboard
        if clip is None:
            return {}
        return {layer: cells for layer, cells in paste_changes(self.doc, clip, e.cx, e.cy).items()
                if layer.visible and not layer.locked}

    def press(self, e: MapEvent) -> None:
        clip, doc = self.session.clipboard, self.doc
        if clip is None:
            return
        skipped = [l.name for l in paste_changes(doc, clip, e.cx, e.cy) if not l.visible or l.locked]
        commands = []
        for layer, cells in self._changes(e).items():
            diff = {i: (layer.data[i], v) for i, v in cells.items() if layer.data[i] != v}
            if diff:
                commands.append(EditCellsCommand(self.session, layer, diff, 'Paste cells'))
        if commands:
            self.session.push(GroupCommand(self.session, f'Paste {clip.width} x {clip.height} cells', commands))
        notes = []
        if skipped:
            notes.append(f'Not pasted into hidden or locked layers: {", ".join(skipped)}.')
        missing = missing_layers(doc, clip)
        if missing:
            notes.append(f'This map has no layer called {", ".join(missing)}, so nothing was pasted from it.')
        if notes:
            self.session.message.emit(' '.join(notes))

    def preview_layers(self) -> dict | None:
        e = self.canvas.hover
        return {} if e is None else self._changes(e)

    def paint(self, p: QPainter) -> None:
        e, clip = self.canvas.hover, self.session.clipboard
        if e is not None and clip is not None:
            self._stamp_outline(p, e.cx, e.cy, clip.width, clip.height)


ALL_TOOLS = (SelectTool, BrushTool, EraserTool, FillTool, RectTool, PointTool, MonsterSpawnTool, DoorTool, PickerTool)


def floor_div(value: float, size: int) -> int:
    return math.floor(value / size)


__all__ = ['MapEvent', 'Tool', 'ALL_TOOLS', 'MONSTER_SPAWN_TYPE', 'NeighbourPick', 'PasteTool', 'PickerTool',
           'floor_div', 'is_monster_spawn']
