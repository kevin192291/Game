"""The map view: draws every layer (with live tile animations), and turns mouse input into
tool events. MapView wraps the canvas in a scroll area and handles zooming and panning."""
from __future__ import annotations

import math

from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import QScrollArea, QToolTip, QWidget

from ..model import LayerKind, MapObject
from ..model.doors import is_door, link_of
from ..model.flags import flag_letters, primary_flag
from . import theme
from .tools import MapEvent, PickerTool, Tool

ZOOM_LEVELS = (0.25, 0.5, 1, 1.5, 2, 3, 4, 5, 6, 8)
DOOR_STATUS_COLORS = {'paired': None, 'one_way': None, 'no_back': '#ffa726', 'broken': '#ff5252'}
HANDLE = 9          # resize handle size, screen pixels
POINT_RADIUS = 6    # point objects, screen pixels


def draw_arrival(p: QPainter, cell: QRectF, facing: str) -> None:
    """Where a door puts the player: a green disc with an arrow for the facing (a dot for 'keep')."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor('white'), 2))
    p.setBrush(Qt.NoBrush)
    p.drawRect(cell.adjusted(1, 1, -1, -1))
    c = cell.center()
    r = max(3.0, min(cell.width(), cell.height()) * 0.36)
    p.setPen(QPen(QColor(0, 0, 0, 170), 1.5))
    p.setBrush(QColor(theme.ARRIVAL))
    p.drawEllipse(c, r, r)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor('white'))
    direction = {'up': (0, -1), 'down': (0, 1), 'left': (-1, 0), 'right': (1, 0)}.get(facing)
    if direction is None:
        p.drawEllipse(c, r * 0.3, r * 0.3)
    else:
        dx, dy = direction
        tip = QPointF(c.x() + dx * r * 0.7, c.y() + dy * r * 0.7)
        back = QPointF(c.x() - dx * r * 0.4, c.y() - dy * r * 0.4)
        side = QPointF(-dy * r * 0.55, dx * r * 0.55)
        p.drawPolygon(QPolygonF([tip, back + side, back - side]))
    p.restore()


def _checker_brush() -> QBrush:
    pm = QPixmap(16, 16)
    pm.fill(QColor(theme.CHECKER_A))
    p = QPainter(pm)
    p.fillRect(0, 0, 8, 8, QColor(theme.CHECKER_B))
    p.fillRect(8, 8, 8, 8, QColor(theme.CHECKER_B))
    p.end()
    return QBrush(pm)


class MapCanvas(QWidget):
    hoverChanged = pyqtSignal(object)            # MapEvent, or None when the cursor leaves
    zoomChanged = pyqtSignal(float)
    objectMenuRequested = pyqtSignal(object, QPoint)  # object (or None) under a right-click, global pos
    objectActivated = pyqtSignal(object)         # an object was double-clicked

    def __init__(self, session, view: MapView) -> None:
        super().__init__(view)
        self.session = session
        self.view = view
        self.zoom = 3.0
        self.tool: Tool | None = None
        self.picker = PickerTool(session, self)
        self.hover: MapEvent | None = None
        self._dragging = False
        self._pan_from: QPoint | None = None
        self._space = False
        self._checker = _checker_brush()
        self._flag_colors: dict[int, tuple[QColor, QColor]] = {}
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent)

        s = session
        s.mapChanged.connect(self._on_map_changed)
        s.documentReplaced.connect(self.refresh_geometry)
        for signal in (s.animationFrame, s.tilesetChanged, s.viewOptionsChanged, s.activeLayerChanged,
                       s.selectionChanged, s.layersChanged, s.stampChanged, s.brushFlagsChanged):
            signal.connect(self.update)
        self.refresh_geometry()

    # --- geometry ---------------------------------------------------------------------------
    @property
    def cw(self) -> int:
        """Width of one cell on screen."""
        return max(1, round(self.session.doc.tile_width * self.zoom))

    @property
    def ch(self) -> int:
        return max(1, round(self.session.doc.tile_height * self.zoom))

    @property
    def sx(self) -> float:
        """Screen pixels per map pixel, horizontally (cells are a whole number of pixels)."""
        return self.cw / self.session.doc.tile_width

    @property
    def sy(self) -> float:
        return self.ch / self.session.doc.tile_height

    def refresh_geometry(self) -> None:
        doc = self.session.doc
        size = QSize(doc.width * self.cw, doc.height * self.ch)
        if size != self.size():
            self.setFixedSize(size)
        self.update()

    def _on_map_changed(self) -> None:
        self.refresh_geometry()
        self.update()

    def cell_rect(self, x: int, y: int, w: int = 1, h: int = 1) -> QRect:
        return QRect(x * self.cw, y * self.ch, w * self.cw, h * self.ch)

    def map_rect(self, x: float, y: float, w: float, h: float) -> QRectF:
        """Map pixels to screen pixels."""
        return QRectF(x * self.sx, y * self.sy, w * self.sx, h * self.sy)

    def map_point(self, x: float, y: float) -> QPointF:
        return QPointF(x * self.sx, y * self.sy)

    def object_rect(self, obj: MapObject, pad: float = 0) -> QRectF:
        if obj.shape == 'point':
            c = self.map_point(obj.x, obj.y)
            r = POINT_RADIUS + pad
            return QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
        return self.map_rect(obj.x, obj.y, obj.width, obj.height).adjusted(-pad, -pad, pad, pad)

    def object_at(self, px: float, py: float) -> MapObject | None:
        """Topmost object under a map position (points get a few screen pixels of slack)."""
        layer = self.session.doc.objects
        tolerance = (POINT_RADIUS + 2) / self.sx
        for obj in reversed(layer.objects):
            if obj.shape == 'point':
                if math.hypot(px - obj.x, py - obj.y) <= tolerance:
                    return obj
            elif obj.x <= px < obj.x + obj.width and obj.y <= py < obj.y + obj.height:
                return obj
        return None

    def resize_handle(self, obj: MapObject) -> QRectF | None:
        if obj.shape != 'rect':
            return None
        r = self.object_rect(obj)
        return QRectF(r.right() - HANDLE / 2, r.bottom() - HANDLE / 2, HANDLE, HANDLE)

    def on_resize_handle(self, obj: MapObject, e: MapEvent) -> bool:
        handle = self.resize_handle(obj)
        return handle is not None and handle.adjusted(-2, -2, 2, 2).contains(self.map_point(e.px, e.py))

    # --- drawing helpers used by tools --------------------------------------------------------
    def draw_tile(self, p: QPainter, tile: int, target: QRect) -> None:
        pm = self.session.tileset.scaled(self.session.shown_tile(tile), target.width(), target.height())
        if pm is not None:
            p.drawPixmap(target.topLeft(), pm)
        elif tile >= 0:
            self._paint_missing(p, target)

    def _paint_missing(self, p: QPainter, rect: QRect) -> None:
        """A tile id that the tileset doesn't have (smaller tileset, or none loaded)."""
        p.fillRect(rect, QColor(120, 20, 40, 160))
        p.setPen(QPen(QColor('#ff5252'), 1))
        p.drawLine(rect.topLeft(), rect.bottomRight())
        p.drawLine(rect.topRight(), rect.bottomLeft())

    # --- painting -----------------------------------------------------------------------------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        clip = event.rect()
        p.fillRect(clip, self._checker)
        doc, s = self.session.doc, self.session
        cw, ch = self.cw, self.ch
        cells = (max(0, clip.left() // cw), max(0, clip.top() // ch),
                 min(doc.width - 1, clip.right() // cw), min(doc.height - 1, clip.bottom() // ch))

        mock_cells, mock_objects = self._mockup()
        # Door labels keep clear of entrance markers and their "from ..." tags (drawn below the cell).
        self._label_avoid = [QRectF(self.cell_rect(l.link.x, l.link.y)).adjusted(0, 0, 0, 16)
                             for l in self.entrances()] if s.show_links else []
        for layer in doc.layers:
            if not layer.visible:
                continue
            override = mock_cells if layer is s.active_layer else None
            p.setOpacity(0.3 if s.highlight_active and layer is not s.active_layer else 1.0)
            if layer.kind is LayerKind.COLLISION:
                if s.active_layer is not layer and not s.highlight_active:
                    p.setOpacity(0.55)   # still visible, but the art underneath reads clearly
                self._paint_collision(p, layer, cells, override)
            elif layer.is_grid:
                self._paint_tiles(p, layer, cells, override)
            else:
                self._paint_objects(p, layer, QRectF(clip), mock_objects if layer is s.active_layer else ())
        p.setOpacity(1.0)

        if s.show_grid and min(cw, ch) >= 6:
            self._paint_grid(p, cells)
        if s.show_links:
            self._paint_entrances(p)
        if s.show_markers and doc.animations:
            self._paint_markers(p, cells)
        if s.selected is not None and doc.objects.visible:
            self._paint_selection(p, s.selected)
        tool = self.tool
        pending = getattr(tool, 'pending', None) is not None   # e.g. a door zone while its dialog is open
        if tool is not None and tool.applies_to(s.active_layer) and (self.hover is not None or self._dragging or pending):
            tool.paint(p)

    def _mockup(self) -> tuple[dict[int, int] | None, list[MapObject]]:
        """What the active tool would change right now, drawn in place as a mockup of the result.

        Nothing while panning, or when the layer can't be edited (so the mockup never shows a
        change that a click wouldn't make)."""
        s, tool = self.session, self.tool
        layer = s.active_layer
        if (tool is None or not tool.applies_to(layer) or layer.locked or not layer.visible
                or self._space or self._pan_from is not None or (self.hover is None and not self._dragging)):
            return None, []
        if layer.is_grid:
            return tool.preview_cells() or None, []
        return None, tool.preview_objects()

    def _paint_tiles(self, p: QPainter, layer, cells, override: dict[int, int] | None = None) -> None:
        x0, y0, x1, y1 = cells
        doc, ts, shown = self.session.doc, self.session.tileset, self.session.shown_tile
        cw, ch, data, width = self.cw, self.ch, layer.data, doc.width
        for y in range(y0, y1 + 1):
            row, top = y * width, y * ch
            for x in range(x0, x1 + 1):
                i = row + x
                tile = data[i] if override is None or i not in override else override[i]
                if tile < 0:
                    continue
                pm = ts.scaled(shown(tile), cw, ch)
                if pm is not None:
                    p.drawPixmap(x * cw, top, pm)
                else:
                    self._paint_missing(p, QRect(x * cw, top, cw, ch))

    def _flag_style(self, value: int) -> tuple[QColor, QColor]:
        style = self._flag_colors.get(value)
        if style is None:
            flag = primary_flag(value)
            border = QColor(flag.color if flag else '#ffffff')
            fill = QColor(border)
            fill.setAlpha(105)
            style = self._flag_colors[value] = (fill, border)
        return style

    def _paint_collision(self, p: QPainter, layer, cells, override: dict[int, int] | None = None) -> None:
        x0, y0, x1, y1 = cells
        cw, ch, data, width = self.cw, self.ch, layer.data, self.session.doc.width
        letters = cw >= 22 and ch >= 16
        p.setBrush(Qt.NoBrush)   # drawRect below must only outline (objects may have left a brush set)
        if letters:
            font = QFont(self.font())
            font.setPixelSize(max(9, min(13, ch // 3)))
            font.setBold(True)
            p.setFont(font)
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                i = y * width + x
                value = data[i] if override is None or i not in override else override[i]
                if not value:
                    continue
                fill, border = self._flag_style(value)
                rect = QRect(x * cw, y * ch, cw, ch)
                p.fillRect(rect, fill)
                p.setPen(QPen(border, 1))
                p.drawRect(rect.adjusted(1, 1, -2, -2))
                if letters:
                    p.setPen(QColor('white'))
                    p.drawText(rect.adjusted(3, 1, 0, 0), Qt.AlignLeft | Qt.AlignTop, flag_letters(value))

    def _paint_objects(self, p: QPainter, layer, clip: QRectF, mockup=()) -> None:
        font = QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        for obj in layer.objects:
            rect = self.object_rect(obj)
            if not rect.adjusted(-60, -20, 60, 20).intersects(clip):
                continue
            shape = obj.shape
            if shape == 'tile':
                self.draw_tile(p, obj.tile, rect.toRect())
                continue
            color = theme.object_color(obj.type)
            if shape == 'rect':
                fill = QColor(color)
                fill.setAlpha(60)
                p.fillRect(rect, fill)
                p.setPen(QPen(color, 1.5))
                p.setBrush(Qt.NoBrush)
                p.drawRect(rect.adjusted(0.75, 0.75, -0.75, -0.75))
                if is_door(obj) and self.session.show_links:
                    text, warn = self._door_label(obj)
                    self._label(p, text, rect.topLeft() + QPointF(3, 2), QColor(warn) if warn else color,
                                max(rect.width(), 190), around=rect)
                else:
                    self._label(p, obj.name or obj.type, rect.topLeft() + QPointF(3, 2), color, rect.width())
            else:
                p.setPen(QPen(QColor('white'), 1.5))
                p.setBrush(color)
                p.drawEllipse(rect.center(), POINT_RADIUS - 1, POINT_RADIUS - 1)
                self._label(p, obj.name or obj.type, QPointF(rect.right() + 3, rect.top() - 1), color, 1e9)
        for obj in mockup:   # tile objects the brush would place, drawn above the existing ones
            self.draw_tile(p, obj.tile, self.object_rect(obj).toRect())

    def _link(self, obj: MapObject):
        """The workspace's view of a door (where it leads, its door back), or None without a project."""
        workspace = getattr(self.session, 'workspace', None)
        return workspace.link_for(self.session.tab, obj) if workspace is not None else None

    def _door_label(self, obj: MapObject) -> tuple[str, str | None]:
        """Label for a door and a warning colour (or None): '⇄ map' for a door with its door back."""
        link = link_of(obj)
        found = self._link(obj) if link is not None else None
        status = found.status if found is not None else ('broken' if link is None else 'one_way')
        target = '? (no destination)' if link is None else ('here' if link.same_map else link.map)
        arrow = '⇄' if status == 'paired' else '→'
        note = {'no_back': ' · no door back', 'broken': ' · missing' if link is not None else ''}.get(status, '')
        # The destination matters most on the map; a name is shown only when it's not the automatic one.
        custom = obj.name and not obj.name.startswith('door_to_')
        text = f'{obj.name} {arrow} {target}{note}' if custom else f'{arrow} {target}{note}'
        return text, DOOR_STATUS_COLORS.get(status)

    def _label(self, p: QPainter, text: str, at: QPointF, color: QColor, room: float,
               around: QRectF | None = None) -> None:
        """A small tag. Kept on the map; with `around` (a door) it goes above or below that rectangle,
        wherever it doesn't cover an entrance marker."""
        if not text or room < 28:
            return
        metrics = p.fontMetrics()
        text = metrics.elidedText(text, Qt.ElideRight, int(min(room - 6, 220)))
        w, h = metrics.horizontalAdvance(text) + 6, metrics.height() + 2
        spots = [at]
        if around is not None:
            spots = [QPointF(around.left(), around.top() - h - 1), QPointF(around.left(), around.bottom() + 1), at]
        bounds = QRectF(self.rect())
        boxes = []
        for spot in spots:
            box = QRectF(spot.x(), spot.y(), w, h)
            box.moveLeft(max(bounds.left(), min(box.left(), bounds.right() - w)))
            box.moveTop(max(bounds.top(), min(box.top(), bounds.bottom() - h)))
            boxes.append(box)
        avoid = getattr(self, '_label_avoid', ())
        box = next((b for b in boxes if not any(b.intersects(a) for a in avoid)), boxes[-1])
        p.fillRect(box, QColor(20, 21, 24, 200))
        p.setPen(color.lighter(130))
        p.drawText(box, Qt.AlignCenter, text)

    def entrances(self) -> list:
        """Doors (on any map) that bring the player into this map, as workspace links."""
        workspace = getattr(self.session, 'workspace', None)
        if workspace is None:
            return []
        doc = self.session.doc
        return [l for l in workspace.incoming(self.session.tab) if doc.in_bounds(l.link.x, l.link.y)]

    def entrance_at(self, cx: int, cy: int):
        return next((l for l in self.entrances() if (l.link.x, l.link.y) == (cx, cy)), None)

    @staticmethod
    def _entrance_text(link) -> str:
        source = 'this map' if link.source_doc is link.target_doc else (link.source_name or 'an untitled map')
        return f'from {source}' + (' · no door back' if link.status == 'no_back' else '')

    def _paint_entrances(self, p: QPainter) -> None:
        """Where doors from other maps (and warps on this one) put the player: a green marker and
        'from <map>'. Orange when that door has no door back here."""
        font = QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        for link in self.entrances():
            cell = QRectF(self.cell_rect(link.link.x, link.link.y))
            if link.status == 'no_back':
                p.setPen(QPen(QColor(DOOR_STATUS_COLORS['no_back']), 2.5))
                p.setBrush(Qt.NoBrush)
                p.drawRect(cell.adjusted(-2, -2, 2, 2))
            draw_arrival(p, cell, link.link.facing)
            color = QColor(DOOR_STATUS_COLORS['no_back'] if link.status == 'no_back' else theme.ARRIVAL)
            self._label(p, self._entrance_text(link), QPointF(cell.left(), cell.bottom() + 2), color, 220)

    def _paint_grid(self, p: QPainter, cells) -> None:
        x0, y0, x1, y1 = cells
        cw, ch = self.cw, self.ch
        p.setPen(QPen(theme.GRID, 1))
        top, bottom = y0 * ch, (y1 + 1) * ch
        left, right = x0 * cw, (x1 + 1) * cw
        for x in range(x0, x1 + 2):
            p.drawLine(x * cw, top, x * cw, bottom)
        for y in range(y0, y1 + 2):
            p.drawLine(left, y * ch, right, y * ch)

    def _paint_markers(self, p: QPainter, cells) -> None:
        """A small play badge on every visible cell or tile object whose tile is animated."""
        x0, y0, x1, y1 = cells
        doc = self.session.doc
        animated = doc.animations
        spots: set[tuple[int, int]] = set()
        for layer in doc.tile_layers():
            if not layer.visible:
                continue
            data = layer.data
            for y in range(y0, y1 + 1):
                row = y * doc.width
                for x in range(x0, x1 + 1):
                    if data[row + x] in animated:
                        spots.add((x, y))
        for x, y in spots:
            r = self.cell_rect(x, y)
            self._play_badge(p, QRectF(r))
        if doc.objects.visible:
            for obj in doc.objects.objects:
                if obj.tile in animated:
                    self._play_badge(p, self.object_rect(obj))

    def _play_badge(self, p: QPainter, cell: QRectF) -> None:
        size = 13.0 if min(cell.width(), cell.height()) >= 26 else max(5.0, min(cell.width(), cell.height()) * 0.5)
        box = QRectF(cell.right() - size - 1, cell.top() + 1, size, size)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 175))
        p.drawRoundedRect(box, 2.5, 2.5)
        m = size * 0.27
        p.setBrush(QColor(theme.ACCENT))
        p.drawPolygon(QPolygonF([QPointF(box.left() + m * 1.15, box.top() + m), QPointF(box.right() - m, box.center().y()),
                                 QPointF(box.left() + m * 1.15, box.bottom() - m)]))

    def _paint_selection(self, p: QPainter, obj: MapObject) -> None:
        rect = self.object_rect(obj, pad=2)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 200), 3))
        p.drawRect(rect)
        p.setPen(QPen(QColor('white'), 1.5, Qt.DashLine))
        p.drawRect(rect)
        link = link_of(obj) if is_door(obj) else None
        doc = self.session.doc
        found = self._link(obj) if link is not None else None
        if found is not None and found.partner is not None and found.target_doc is doc:
            # Its door back is on this map too: connect the two.
            other = self.object_rect(found.partner, pad=2)
            p.setPen(QPen(QColor(theme.ARRIVAL), 1.5, Qt.DashLine))
            p.drawLine(rect.center(), other.center())
            p.drawRect(other)
        if link is not None and link.same_map and doc.in_bounds(link.x, link.y):
            # A warp within this map: show where it lands.
            target = QRectF(self.cell_rect(link.x, link.y))
            p.setPen(QPen(QColor(theme.ARRIVAL), 1.5, Qt.DashLine))
            p.drawLine(rect.center(), target.center())
            draw_arrival(p, target, link.facing)
        handle = self.resize_handle(obj)
        if handle is not None and self.session.active_layer is self.session.doc.objects:
            p.setPen(QPen(QColor('black'), 1))
            p.setBrush(QColor('white'))
            p.drawRect(handle)

    # --- input --------------------------------------------------------------------------------
    def set_tool(self, tool: Tool) -> None:
        if self.tool is not None and self.tool is not tool:
            self.tool.cancel()
            self._dragging = False
        self.tool = tool
        self.setCursor(tool.cursor())
        self.update()

    def _event(self, pos: QPoint, modifiers) -> MapEvent:
        doc = self.session.doc
        px, py = pos.x() / self.sx, pos.y() / self.sy
        return MapEvent(px, py, math.floor(px / doc.tile_width), math.floor(py / doc.tile_height), int(modifiers))

    def mousePressEvent(self, ev) -> None:
        self.setFocus()
        if ev.button() == Qt.MiddleButton or (ev.button() == Qt.LeftButton and self._space):
            self._pan_from = ev.globalPos()
            self.setCursor(Qt.ClosedHandCursor)
            return
        e = self._event(ev.pos(), ev.modifiers())
        if ev.button() == Qt.RightButton:
            if self._dragging and self.tool is not None:
                self.tool.cancel()   # right-click during a drag cancels it
                self._dragging = False
            elif self.session.active_layer.is_grid:
                self.picker.pick(e)
            else:
                obj = self.object_at(e.px, e.py)
                self.session.select(obj)
                self.objectMenuRequested.emit(obj, ev.globalPos())
            self.update()
            return
        if ev.button() == Qt.LeftButton and self.tool is not None and self.tool.applies_to(self.session.active_layer):
            self._dragging = True
            self.tool.press(e)
            self.update()

    def mouseDoubleClickEvent(self, ev) -> None:
        if ev.button() != Qt.LeftButton:
            super().mouseDoubleClickEvent(ev)
            return
        e = self._event(ev.pos(), ev.modifiers())
        on_objects = self.session.active_layer is self.session.doc.objects
        obj = self.object_at(e.px, e.py) if on_objects else None
        if obj is not None:
            self.session.select(obj)
            self.objectActivated.emit(obj)
            return
        entrance = self.entrance_at(e.cx, e.cy) if self.session.show_links else None
        if entrance is not None:   # go to the door that leads here
            self.session.goToDoorRequested.emit(entrance.source, entrance.door.id)
            return
        super().mouseDoubleClickEvent(ev)

    def event(self, ev) -> bool:
        if ev.type() == QEvent.ToolTip and self.session.show_links:
            e = self._event(ev.pos(), Qt.NoModifier)   # a QHelpEvent has no modifiers(), and tooltips don't need them
            entrance = self.entrance_at(e.cx, e.cy)
            if entrance is not None:
                name = f" '{entrance.door.name}'" if entrance.door.name else ''
                where = 'a warp on this map' if entrance.source_doc is entrance.target_doc else \
                    f'door{name} on {entrance.source_name}'
                tip = f'Entrance: {where} brings the player here.'
                if entrance.status == 'no_back':
                    tip += '\nThere is no door back to it here. Check Doors (Map menu) can add one.'
                QToolTip.showText(ev.globalPos(), tip + '\nDouble-click to go to that door.', self)
                return True
            QToolTip.hideText()
        return super().event(ev)

    def mouseMoveEvent(self, ev) -> None:
        if self._pan_from is not None:
            delta = ev.globalPos() - self._pan_from
            self._pan_from = ev.globalPos()
            self.view.pan(delta)
            return
        e = self._event(ev.pos(), ev.modifiers())
        changed_cell = self.hover is None or (self.hover.cx, self.hover.cy) != (e.cx, e.cy)
        self.hover = e
        if changed_cell:
            self.hoverChanged.emit(e)
        if self.tool is not None and self.tool.applies_to(self.session.active_layer):
            if self._dragging:
                self.tool.drag(e)
            else:
                self.tool.hover(e)
        self.update()

    def mouseReleaseEvent(self, ev) -> None:
        if self._pan_from is not None and ev.button() in (Qt.MiddleButton, Qt.LeftButton):
            self._pan_from = None
            self.setCursor(Qt.OpenHandCursor if self._space else (self.tool.cursor() if self.tool else Qt.ArrowCursor))
            return
        if ev.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            if self.tool is not None:
                self.tool.release(self._event(ev.pos(), ev.modifiers()))
            self.update()

    def leaveEvent(self, ev) -> None:
        self.hover = None
        self.hoverChanged.emit(None)
        self.update()

    def wheelEvent(self, ev) -> None:
        if ev.modifiers() & Qt.ControlModifier:
            step = 1 if ev.angleDelta().y() > 0 else -1
            self.view.zoom_step(step, self.mapTo(self.view.viewport(), ev.pos()))
            ev.accept()
        elif ev.modifiers() & Qt.ShiftModifier:
            bar = self.view.horizontalScrollBar()
            bar.setValue(bar.value() - ev.angleDelta().y())
            ev.accept()
        else:
            ev.ignore()   # the scroll area scrolls

    def keyPressEvent(self, ev) -> None:
        key = ev.key()
        if key == Qt.Key_Space and not ev.isAutoRepeat():
            self._space = True
            self.setCursor(Qt.OpenHandCursor)
        elif key == Qt.Key_Escape:
            if self._dragging and self.tool is not None:
                self.tool.cancel()
                self._dragging = False
            else:
                self.session.select(None)
            self.update()
        elif key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down) and self._nudge(key, ev.modifiers()):
            pass
        else:
            super().keyPressEvent(ev)

    def keyReleaseEvent(self, ev) -> None:
        if ev.key() == Qt.Key_Space and not ev.isAutoRepeat():
            self._space = False
            self.setCursor(self.tool.cursor() if self.tool else Qt.ArrowCursor)
        else:
            super().keyReleaseEvent(ev)

    def _nudge(self, key, modifiers) -> bool:
        from .commands import ChangeObjectCommand
        s = self.session
        obj = s.selected
        if obj is None or s.active_layer is not s.doc.objects or not s.editable(s.active_layer):
            return False
        big = bool(modifiers & Qt.ShiftModifier)
        dx = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(key, 0) * (s.doc.tile_width if big else 1)
        dy = {Qt.Key_Up: -1, Qt.Key_Down: 1}.get(key, 0) * (s.doc.tile_height if big else 1)
        before = obj.state()
        after = {**before, 'x': obj.x + dx, 'y': obj.y + dy}
        s.push(ChangeObjectCommand(s, obj, before, after, 'Nudge object', merge_key=f'nudge-{obj.id}'))
        return True


class MapView(QScrollArea):
    def __init__(self, session, parent=None) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setWidgetResizable(False)
        self.setStyleSheet(f'QScrollArea {{ background: {theme.CANVAS_BG}; }}')
        self.viewport().setStyleSheet(f'background: {theme.CANVAS_BG};')
        self.canvas = MapCanvas(session, self)
        self.setWidget(self.canvas)

    def pan(self, delta: QPoint) -> None:
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())

    def set_zoom(self, zoom: float, anchor: QPoint | None = None) -> None:
        """Zoom so the map point under `anchor` (viewport coords; default: centre) stays put."""
        canvas = self.canvas
        zoom = max(ZOOM_LEVELS[0], min(ZOOM_LEVELS[-1], zoom))
        if anchor is None:
            anchor = self.viewport().rect().center()
        at = canvas.mapFrom(self.viewport(), anchor)
        mx, my = at.x() / canvas.sx, at.y() / canvas.sy
        canvas.zoom = zoom
        canvas.refresh_geometry()
        self.horizontalScrollBar().setValue(round(mx * canvas.sx - anchor.x()))
        self.verticalScrollBar().setValue(round(my * canvas.sy - anchor.y()))
        canvas.zoomChanged.emit(zoom)

    def zoom_step(self, step: int, anchor: QPoint | None = None) -> None:
        current = self.canvas.zoom
        if step > 0:
            bigger = [z for z in ZOOM_LEVELS if z > current + 1e-6]
            target = bigger[0] if bigger else ZOOM_LEVELS[-1]
        else:
            smaller = [z for z in ZOOM_LEVELS if z < current - 1e-6]
            target = smaller[-1] if smaller else ZOOM_LEVELS[0]
        self.set_zoom(target, anchor)

    def fit(self) -> None:
        """Largest zoom level at which the whole map fits in the window."""
        doc = self.canvas.session.doc
        room = self.viewport().size()
        best = ZOOM_LEVELS[0]
        for z in ZOOM_LEVELS:
            if doc.width * round(doc.tile_width * z) <= room.width() and doc.height * round(doc.tile_height * z) <= room.height():
                best = z
        self.set_zoom(best)
