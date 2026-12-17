"""The World tab: every map in the project, in a big grid of screen-sized cells (world.json).

* The grid's cells are one screen each (World > Grid Cell Size). Each empty cell shows its
  (col, row); a map's label shows the cell it's in. That (col, row) is what the game uses to find
  the map next door when the player walks off the edge of the screen.
* Drag a map to move it from cell to cell. Shift while dragging places it anywhere (snapped to
  tiles and to the edges of nearby maps), which takes it off the grid: it gets an orange border,
  and World > Snap All Maps to Grid puts it back. Every move is saved to world.json straight
  away (and undoable).
* Double-click an empty cell (or right-click it) to make a new map that fills it.
* Delete (or right-click a map) deletes the selected map: the window asks first, the file goes to
  the trash, and Ctrl+Z brings it back.
* Edges where two maps touch are highlighted: the player can walk across them.
* Door links are drawn between maps: green for a door with its door back, orange (arrow)
  for a door that's missing its door back, blue for a deliberate one-way door, red for a door
  whose map is gone.
* Double-click a map to open it. The wheel scrolls (tilt it to scroll sideways), Ctrl + wheel
  zooms, Shift + wheel scrolls sideways; drag empty space to pan.
"""
from __future__ import annotations

import math
from pathlib import Path

from PyQt5.QtCore import QLineF, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import QApplication, QGraphicsItem, QGraphicsObject, QGraphicsScene, QGraphicsView, QMenu

from ..model import MapDocument
from ..model.project import Placement, cell_of, occupied_cells, overlapping, seams, snap, snap_to_cell, span
from . import theme
from .dialogs import CellSizeDialog
from .icons import icon

MAX_IMAGE_SIDE = 2048       # map thumbnails are drawn at most this big (pixels)
SNAP_SCREEN_PX = 14         # how close (on screen) a map edge must be to pull on another
RENDER_DELAY_MS = 250
LINK_COLORS = {'paired': theme.ARRIVAL, 'no_back': '#ffa726', 'one_way': '#4fc3f7', 'broken': '#ff5252'}
OFF_GRID = '#ffa726'
GRID_LINE = QColor(255, 255, 255, 30)
GRID_AXIS = QColor(255, 255, 255, 80)      # col 0 and row 0
MIN_GRID_SCREEN_PX = 6      # cells smaller than this on screen: no grid lines
MIN_LABEL_SCREEN_PX = 52    # cells smaller than this on screen: no (col, row) labels


def render_map_image(doc: MapDocument, tileset, max_side: int = MAX_IMAGE_SIDE) -> QImage:
    """The map as the game draws it (tile layers and tile objects), scaled down if it's huge."""
    width, height = doc.width * doc.tile_width, doc.height * doc.tile_height
    scale = min(1.0, max_side / max(width, height, 1))
    image = QImage(max(1, round(width * scale)), max(1, round(height * scale)), QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor(theme.CHECKER_A))
    p = QPainter(image)
    p.scale(scale, scale)
    tw, th = doc.tile_width, doc.tile_height
    if tileset is not None and tileset.ok:
        for layer in doc.tile_layers():
            data = layer.data
            for i, tile in enumerate(data):
                if tile >= 0:
                    pm = tileset.pixmap(tile)
                    if pm is not None:
                        p.drawPixmap((i % doc.width) * tw, (i // doc.width) * th, pm)
        for obj in doc.objects.objects:
            if obj.tile is not None:
                pm = tileset.pixmap(obj.tile)
                if pm is not None:
                    p.drawPixmap(QRectF(obj.x, obj.y, obj.width or tw, obj.height or th), pm, QRectF(pm.rect()))
    p.end()
    return image


class MapItem(QGraphicsObject):
    """One map in the world. Dragging it moves it (snapped); releasing saves the new position."""

    def __init__(self, view: WorldView, name: str, path: Path, width: int, height: int) -> None:
        super().__init__()
        self.view, self.name, self.path = view, name, path
        self.width, self.height = width, height
        self.pixmap: QPixmap | None = None
        self.stale = True
        self.problem = False      # overlaps another map
        self._hover = False
        self._press_pos: QPointF | None = None
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable |
                      QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.OpenHandCursor)

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self.width, self.height)

    def paint(self, p: QPainter, option, widget=None) -> None:
        bounds = self.boundingRect()
        if self.stale or self.pixmap is None:
            self.view.render_item(self)
        if self.pixmap is not None:
            p.drawPixmap(bounds, self.pixmap, QRectF(self.pixmap.rect()))
        off_grid = self.view.cell_of(self) is None
        color = QColor('#ff5252') if self.problem else QColor(theme.ACCENT) if self.isSelected() \
            else QColor(OFF_GRID) if off_grid else QColor('#ffffff') if self._hover else QColor(255, 255, 255, 90)
        pen = QPen(color, 3 if self.isSelected() or self.problem else 2 if off_grid else 1.5)
        if off_grid and not (self.problem or self.isSelected()):
            pen.setStyle(Qt.DashLine)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRect(bounds)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.scene() is not None and self.view.snapping:
            return QPointF(*self.view.snapped(self, value.x(), value.y()))
        return super().itemChange(change, value)

    def mousePressEvent(self, ev) -> None:
        self._press_pos = self.pos()
        self.setCursor(Qt.ClosedHandCursor)
        self.view.snapping = True
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:
        super().mouseReleaseEvent(ev)
        self.view.snapping = False
        self.setCursor(Qt.OpenHandCursor)
        if self._press_pos is not None and self.pos() != self._press_pos:
            self.view.moved(self)
        self._press_pos = None

    def mouseDoubleClickEvent(self, ev) -> None:
        self.view.openRequested.emit(self.path)

    def hoverEnterEvent(self, ev) -> None:
        self._hover = True
        self.update()

    def hoverLeaveEvent(self, ev) -> None:
        self._hover = False
        self.update()


class WorldView(QGraphicsView):
    openRequested = pyqtSignal(object)        # Path of a map to open
    newMapRequested = pyqtSignal(int, int)    # (col, row) of an empty cell to make a map in
    deleteRequested = pyqtSignal(object)      # Path of a map to delete

    def __init__(self, session, workspace, parent=None) -> None:
        super().__init__(parent)
        self.session, self.workspace = session, workspace
        self.setScene(QGraphicsScene(self))
        self.items_by_name: dict[str, MapItem] = {}
        self.snapping = False
        self.hover_cell: tuple[int, int] | None = None   # the empty cell under the mouse
        self._fitted = False
        self.setRenderHint(QPainter.SmoothPixmapTransform, False)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setBackgroundBrush(QColor(theme.CANVAS_BG))
        self.setStyleSheet('QGraphicsView { border: none; }')
        self.setFocusPolicy(Qt.StrongFocus)   # for the Delete key
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(RENDER_DELAY_MS)
        self._render_timer.timeout.connect(self._rerender_stale)
        workspace.mapsChanged.connect(self.refresh)
        workspace.worldChanged.connect(self.refresh)
        workspace.linksChanged.connect(self.viewport().update)
        session.tabEdited.connect(self._map_edited)
        session.tabsChanged.connect(self.viewport().update)

    # --- contents -----------------------------------------------------------------------------
    def refresh(self) -> None:
        """Match the items to the project's maps and their positions."""
        placements = self.workspace.placements()
        paths = dict(self.workspace.maps())
        wanted = {p.name for p in placements}
        for name in [n for n in self.items_by_name if n not in wanted]:
            self.scene().removeItem(self.items_by_name.pop(name))
        bad = overlapping(placements)
        for p in placements:
            item = self.items_by_name.get(p.name)
            if item is None:
                item = self.items_by_name[p.name] = MapItem(self, p.name, paths[p.name], p.width, p.height)
                self.scene().addItem(item)
            elif (item.width, item.height) != (p.width, p.height):
                item.prepareGeometryChange()
                item.width, item.height, item.stale = p.width, p.height, True
            item.path = paths[p.name]
            if item.pos() != QPointF(p.x, p.y):
                item.setPos(p.x, p.y)
            item.problem = p.name in bad
            item.setToolTip(self._tooltip(p.name, item))
            item.update()
        self.scene().setSceneRect(self._world_rect())
        self.viewport().update()

    def _world_rect(self) -> QRectF:
        rect = self.scene().itemsBoundingRect()
        if rect.isEmpty():
            rect = QRectF(0, 0, 640, 480)
        pad = max(rect.width(), rect.height()) * 0.5 + 200
        return rect.adjusted(-pad, -pad, pad, pad)

    def _tooltip(self, name: str, item: MapItem) -> str:
        doc = self.workspace.doc(item.path)
        if doc is None:
            return f'<b>{name}</b><br>can\'t be read'
        links = self.workspace.links()
        out = sum(1 for l in links if l.source_doc is doc)
        into = sum(1 for l in links if l.target_doc is doc and l.source_doc is not doc)
        cell = self.cell_of(item)
        if cell is None:
            where = '<span style="color:#ffa726">Off the grid</span> (World &gt; Snap All Maps to Grid)'
        else:
            cols, rows = span(item.width, item.height, self.workspace.cell())
            where = f'Cell ({cell[0]}, {cell[1]})' + (f', {cols} x {rows} cells' if (cols, rows) != (1, 1) else '')
        return (f'<b>{name}</b><br>{where}<br>{doc.width} x {doc.height} tiles<br>'
                f'{out} door{"s" if out != 1 else ""} out, {into} in<br><i>Double-click to open. Drag to move.</i>')

    def render_item(self, item: MapItem) -> None:
        doc = self.workspace.doc(item.path)
        item.stale = False
        if doc is None:
            item.pixmap = None
            return
        item.pixmap = QPixmap.fromImage(render_map_image(doc, self.workspace.tileset_for(doc)))

    def _map_edited(self, tab) -> None:
        if tab.path is None:
            return
        for item in self.items_by_name.values():
            if item.path == tab.path:
                item.stale = True
        if self.isVisible():
            self._render_timer.start()

    def _rerender_stale(self) -> None:
        for item in self.items_by_name.values():
            if item.stale:
                item.update()
        self.refresh()

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        self.refresh()
        if not self._fitted:
            self._fitted = True
            QTimer.singleShot(0, self.fit)

    # --- moving maps ----------------------------------------------------------------------------
    def snapped(self, item: MapItem, x: float, y: float) -> tuple[int, int]:
        """Where a dragged map goes: the nearest cell corner, or with Shift, anywhere on the tile grid
        (pulled against nearby maps' edges)."""
        if not QApplication.keyboardModifiers() & Qt.ShiftModifier:
            return snap_to_cell(x, y, self.workspace.cell())
        others = [p for p in self.workspace.placements() if p.name != item.name]
        doc = self.workspace.doc(item.path)
        grid = (doc.tile_width, doc.tile_height) if doc is not None else (1, 1)
        threshold = SNAP_SCREEN_PX / max(self.transform().m11(), 1e-6)
        return snap(x, y, item.width, item.height, others, threshold, grid)

    def moved(self, item: MapItem) -> None:
        self.workspace.move_map(item.name, round(item.pos().x()), round(item.pos().y()))
        names = overlapping(self.workspace.placements())
        if item.name in names:
            self.session.message.emit(f'{item.name} overlaps another map. Maps should only touch at their edges.')
        elif self.cell_of(item) is None:
            self.session.message.emit(f'{item.name} is off the grid, so the game can\'t find it by col and row. '
                                      f'Drag it without Shift to put it in a cell.')

    def cell_of(self, item: MapItem) -> tuple[int, int] | None:
        """(col, row) of the cell the map is in, where it is on screen now (even mid-drag). None: off the grid."""
        return cell_of(self._placement(item), self.workspace.cell())

    @staticmethod
    def _placement(item: MapItem) -> Placement:
        return Placement(item.name, round(item.pos().x()), round(item.pos().y()), item.width, item.height)

    def _live_placements(self) -> list[Placement]:
        return [self._placement(item) for item in self.items_by_name.values()]

    # --- the grid -------------------------------------------------------------------------------
    def edit_cell_size(self) -> None:
        if self.workspace.project is None:
            return
        docs = (self.workspace.doc(path) for _, path in self.workspace.maps())
        tile = next(((d.tile_width, d.tile_height) for d in docs if d is not None), (16, 16))
        dialog = CellSizeDialog(self.workspace.cell(), self.workspace.sizes(), tile, self.window())
        if dialog.exec_():
            self.workspace.set_cell(dialog.cell())

    def snap_all(self) -> None:
        moved = self.workspace.align_to_grid()
        self.session.message.emit(f'Moved {moved} map{"s" if moved != 1 else ""} onto the grid (Ctrl+Z puts them back).'
                                  if moved else 'Every map is already on the grid.')

    def _empty_cell_at(self, view_pos) -> tuple[int, int] | None:
        """(col, row) of the cell under this point of the view, if no map covers any of it."""
        if self.workspace.project is None or isinstance(self.itemAt(view_pos), MapItem):
            return None
        scene = self.mapToScene(view_pos)
        cell = self.workspace.cell_at(scene.x(), scene.y())
        return None if cell in occupied_cells(self._live_placements(), self.workspace.cell()) else cell

    def mouseMoveEvent(self, ev) -> None:
        super().mouseMoveEvent(ev)
        cell = None if ev.buttons() else self._empty_cell_at(ev.pos())
        if cell != self.hover_cell:
            self.hover_cell = cell
            self.viewport().update()

    def leaveEvent(self, ev) -> None:
        super().leaveEvent(ev)
        if self.hover_cell is not None:
            self.hover_cell = None
            self.viewport().update()

    def mouseDoubleClickEvent(self, ev) -> None:
        cell = self._empty_cell_at(ev.pos()) if ev.button() == Qt.LeftButton else None
        if cell is None:
            super().mouseDoubleClickEvent(ev)
            return
        ev.accept()
        self.newMapRequested.emit(*cell)

    # --- zoom -----------------------------------------------------------------------------------
    def fit(self) -> None:
        rect = self.scene().itemsBoundingRect()
        if rect.isEmpty():
            return
        pad = max(rect.width(), rect.height()) * 0.06 + 16
        self.fitInView(rect.adjusted(-pad, -pad, pad, pad), Qt.KeepAspectRatio)

    def zoom_step(self, step: int, anchor=None) -> None:
        factor = 1.25 if step > 0 else 0.8
        scale = self.transform().m11() * factor
        if 0.02 <= scale <= 16:
            self.scale(factor, factor)
        self.viewport().update()

    def wheelEvent(self, ev) -> None:
        """Ctrl + wheel zooms at the cursor, Shift + wheel scrolls sideways (as in a map tab). The wheel alone
        scrolls: up/down moves the vertical scroll bar, a wheel tilted left/right the horizontal one."""
        dy = ev.angleDelta().y()
        if ev.modifiers() & Qt.ControlModifier:
            if dy:
                self.zoom_step(1 if dy > 0 else -1)
            ev.accept()
        elif ev.modifiers() & Qt.ShiftModifier and dy:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - dy)
            ev.accept()
        else:
            super().wheelEvent(ev)

    def contextMenuEvent(self, ev) -> None:
        item = self.itemAt(ev.pos())
        menu = QMenu(self)
        if isinstance(item, MapItem):
            menu.addAction(icon('open'), f'Open {item.name}', lambda: self.openRequested.emit(item.path))
            menu.addAction(icon('remove'), f'Delete {item.name}...', lambda: self.deleteRequested.emit(item.path))
            menu.addSeparator()
        else:
            cell = self._empty_cell_at(ev.pos())
            if cell is not None:
                menu.addAction(icon('new'), f'New Map Here ({cell[0]}, {cell[1]})...',
                               lambda: self.newMapRequested.emit(*cell))
                menu.addSeparator()
        if self.workspace.project is not None:
            menu.addAction(icon('grid'), 'Grid Cell Size...', self.edit_cell_size)
            snap_all = menu.addAction(icon('snap'), 'Snap All Maps to Grid', self.snap_all)
            snap_all.setEnabled(any(self.cell_of(i) is None for i in self.items_by_name.values()))
            menu.addSeparator()
        menu.addAction(icon('fit'), 'Zoom to Fit', self.fit)
        menu.exec_(ev.globalPos())

    # --- links, seams and names, drawn over the maps ------------------------------------------------
    def _origins(self) -> dict[int, QPointF]:
        """{id(document): world position of its top-left} for every map shown."""
        out = {}
        for item in self.items_by_name.values():
            doc = self.workspace.doc(item.path)
            if doc is not None:
                out[id(doc)] = item.pos()
        return out

    def drawBackground(self, p: QPainter, rect: QRectF) -> None:
        super().drawBackground(p, rect)
        if self.workspace.project is None:
            return
        cw, ch = self.workspace.cell()
        scale = self.transform().m11()
        if min(cw, ch) * scale < MIN_GRID_SCREEN_PX:
            return
        c0, c1 = math.floor(rect.left() / cw), math.ceil(rect.right() / cw)
        r0, r1 = math.floor(rect.top() / ch), math.ceil(rect.bottom() / ch)
        p.setPen(self._cosmetic(GRID_LINE, 1))
        p.drawLines([QLineF(c * cw, rect.top(), c * cw, rect.bottom()) for c in range(c0, c1 + 1) if c]
                    + [QLineF(rect.left(), r * ch, rect.right(), r * ch) for r in range(r0, r1 + 1) if r])
        p.setPen(self._cosmetic(GRID_AXIS, 1.5))
        if c0 <= 0 <= c1:
            p.drawLine(QLineF(0, rect.top(), 0, rect.bottom()))
        if r0 <= 0 <= r1:
            p.drawLine(QLineF(rect.left(), 0, rect.right(), 0))

    def drawForeground(self, p: QPainter, rect: QRectF) -> None:
        self._draw_cells(p, rect)
        if not self.items_by_name:
            p.save()
            p.resetTransform()
            p.setPen(QColor('#8d929a'))
            p.drawText(self.viewport().rect(), Qt.AlignCenter,
                       'This project has no maps yet.\nDouble-click a cell to make one there, or use File > New Map.'
                       if self.workspace.project is not None else 'No project is open.')
            p.restore()
            return
        p.setRenderHint(QPainter.Antialiasing)
        self._draw_seams(p)
        self._draw_links(p)
        self._draw_names(p)
        self._draw_off_grid_note(p)

    def _draw_cells(self, p: QPainter, rect: QRectF) -> None:
        """(col, row) in each empty cell on screen, and the hovered empty cell, which double-click fills."""
        if self.workspace.project is None:
            return
        cw, ch = self.workspace.cell()
        scale = self.transform().m11()
        if min(cw, ch) * scale < MIN_LABEL_SCREEN_PX:
            labels = []
        else:
            used = occupied_cells(self._live_placements(), (cw, ch))
            labels = [(c, r) for c in range(math.floor(rect.left() / cw), math.ceil(rect.right() / cw))
                      for r in range(math.floor(rect.top() / ch), math.ceil(rect.bottom() / ch)) if (c, r) not in used]
        p.save()
        if self.hover_cell is not None:
            hover = QColor(theme.ACCENT)
            hover.setAlpha(28)
            c, r = self.hover_cell
            p.fillRect(QRectF(c * cw, r * ch, cw, ch), hover)
        p.resetTransform()
        font = QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        p.setPen(QColor(255, 255, 255, 70))
        for c, r in labels:
            corner = self.mapFromScene(QPointF(c * cw, r * ch))
            p.drawText(QPointF(corner.x() + 5, corner.y() + 14), f'{c}, {r}')
        if self.hover_cell is not None and min(cw, ch) * scale >= MIN_LABEL_SCREEN_PX:
            c, r = self.hover_cell
            box = QRectF(QPointF(self.mapFromScene(QPointF(c * cw, r * ch))),
                         QPointF(self.mapFromScene(QPointF((c + 1) * cw, (r + 1) * ch))))
            centre, arm = box.center(), min(box.width(), box.height()) * 0.12
            p.setPen(QPen(QColor(theme.ACCENT), 2))
            p.drawLine(QLineF(centre.x() - arm, centre.y(), centre.x() + arm, centre.y()))
            p.drawLine(QLineF(centre.x(), centre.y() - arm, centre.x(), centre.y() + arm))
            hint = 'Double-click: new map here'
            if p.fontMetrics().horizontalAdvance(hint) + 12 <= box.width():
                p.drawText(QRectF(box.left(), centre.y() + arm + 4, box.width(), 16), Qt.AlignHCenter | Qt.AlignTop,
                           hint)
        p.restore()

    def _draw_off_grid_note(self, p: QPainter) -> None:
        cell = self.workspace.cell()
        count = sum(1 for pl in self._live_placements() if cell_of(pl, cell) is None)
        if not count:
            return
        text = (f'{count} map{"s are" if count != 1 else " is"} off the grid (orange). '
                f'World > Snap All Maps to Grid puts {"them" if count != 1 else "it"} in cells.')
        p.save()
        p.resetTransform()
        font = QFont(self.font())
        font.setPixelSize(12)
        p.setFont(font)
        room = QRectF(0, 0, max(60, self.viewport().width() - 36), 1000)
        size = p.fontMetrics().boundingRect(room.toRect(), Qt.TextWordWrap | Qt.AlignCenter, text).size()
        box = QRectF((self.viewport().width() - size.width()) / 2 - 10, 8, size.width() + 20, size.height() + 10)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor(OFF_GRID))
        p.setBrush(QColor(20, 21, 24, 225))
        p.drawRoundedRect(box, 5, 5)
        p.drawText(box.adjusted(10, 5, -10, -5), Qt.TextWordWrap | Qt.AlignCenter, text)
        p.restore()

    def _cosmetic(self, color, width: float, style=Qt.SolidLine) -> QPen:
        pen = QPen(QColor(color), width, style)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.RoundCap)
        return pen

    def _draw_seams(self, p: QPainter) -> None:
        placements = self._live_placements()
        seam_color = QColor(theme.ACCENT)
        seam_color.setAlpha(220)
        p.setPen(self._cosmetic(seam_color, 5))
        for _, _, x1, y1, x2, y2 in seams(placements):
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    def _draw_links(self, p: QPainter) -> None:
        drawn: set[int] = set()
        origins = self._origins()
        for link in self.workspace.links():
            start_origin = origins.get(id(link.source_doc))
            if start_origin is None or id(link.door) in drawn:
                continue
            doc, door = link.source_doc, link.door
            start = start_origin + QPointF(door.x + door.width / 2, door.y + door.height / 2)
            color = QColor(LINK_COLORS[link.status])
            p.setBrush(color)
            p.setPen(self._cosmetic('#000000', 1))
            radius = 4 / max(self.transform().m11(), 1e-6)
            if link.status == 'broken':
                p.drawEllipse(start, radius * 1.4, radius * 1.4)
                continue
            end_origin = origins.get(id(link.target_doc))
            if end_origin is None:
                continue
            target = link.target_doc
            end = end_origin + QPointF((link.link.x + 0.5) * target.tile_width, (link.link.y + 0.5) * target.tile_height)
            if link.partner is not None:
                drawn.add(id(link.partner))   # one line for the pair
                back = link.partner
                end = end_origin + QPointF(back.x + back.width / 2, back.y + back.height / 2)
            self._curve(p, start, end, color, arrow=link.partner is None, dashed=link.status == 'no_back')
            p.setBrush(color)
            p.setPen(self._cosmetic('#000000', 1))
            p.drawEllipse(start, radius, radius)
            if link.partner is not None:
                p.drawEllipse(end, radius, radius)
            drawn.add(id(door))

    def _curve(self, p: QPainter, start: QPointF, end: QPointF, color: QColor, arrow: bool, dashed: bool) -> None:
        dx, dy = end.x() - start.x(), end.y() - start.y()
        length = math.hypot(dx, dy)
        if length < 1e-6:
            return
        bend = min(length * 0.18, 400)
        control = QPointF((start.x() + end.x()) / 2 - dy / length * bend, (start.y() + end.y()) / 2 + dx / length * bend)
        path = QPainterPath(start)
        path.quadTo(control, end)
        p.setBrush(Qt.NoBrush)
        p.setPen(self._cosmetic(QColor(0, 0, 0, 160), 5))
        p.drawPath(path)
        p.setPen(self._cosmetic(color, 2.5, Qt.DashLine if dashed else Qt.SolidLine))
        p.drawPath(path)
        if arrow:
            scale = max(self.transform().m11(), 1e-6)
            tx, ty = end.x() - control.x(), end.y() - control.y()
            tl = math.hypot(tx, ty) or 1
            ux, uy = tx / tl, ty / tl
            size = 11 / scale
            back = QPointF(end.x() - ux * size, end.y() - uy * size)
            side = QPointF(-uy * size * 0.5, ux * size * 0.5)
            p.setPen(self._cosmetic('#000000', 1))
            p.setBrush(color)
            p.drawPolygon(QPolygonF([end, back + side, back - side]))

    def _draw_names(self, p: QPainter) -> None:
        """Each map's name and cell, in a tag inside its top-left corner (maps fill their cells, so
        there's no room outside)."""
        p.save()
        p.resetTransform()
        bold = QFont(self.font())
        bold.setPixelSize(12)
        bold.setBold(True)
        plain = QFont(bold)
        plain.setBold(False)
        open_tabs = {t.path: t for t in self.session.tabs if t.path is not None}
        for name, item in self.items_by_name.items():
            tab = open_tabs.get(item.path)
            text = name + (' *' if tab is not None and tab.dirty else '')
            cell = self.cell_of(item)
            where = f'{cell[0]}, {cell[1]}' if cell is not None else 'off grid'
            screen = QRectF(QPointF(self.mapFromScene(item.pos())),
                            QPointF(self.mapFromScene(item.pos() + QPointF(item.width, item.height))))
            p.setFont(plain)
            where_width = p.fontMetrics().horizontalAdvance(where)
            height = p.fontMetrics().height() + 4
            p.setFont(bold)
            # A map narrower on screen than its tag: shorten the name, not the cell (what the game needs).
            text = p.fontMetrics().elidedText(text, Qt.ElideRight, max(0, int(screen.width() - where_width - 26)))
            name_width = p.fontMetrics().horizontalAdvance(text)
            box = QRectF(screen.left() + 3, screen.top() + 3, name_width + where_width + 20, height)
            p.setClipRect(screen)
            p.fillRect(box, QColor(20, 21, 24, 215))
            p.setFont(bold)
            p.setPen(QColor('#ff8a80') if item.problem else QColor(theme.ACCENT) if tab is not None else QColor('#dcdfe4'))
            p.drawText(box.adjusted(5, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, text)
            p.setFont(plain)
            p.setPen(QColor(OFF_GRID) if cell is None else QColor('#8d929a'))
            p.drawText(box.adjusted(name_width + 13, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, where)
            p.setClipping(False)
        p.restore()

    def selected_name(self) -> str | None:
        items = [i for i in self.scene().selectedItems() if isinstance(i, MapItem)]
        return items[0].name if items else None

    def selected_path(self) -> Path | None:
        items = [i for i in self.scene().selectedItems() if isinstance(i, MapItem)]
        return items[0].path if items else None

    def keyPressEvent(self, ev) -> None:
        path = self.selected_path()
        if ev.key() in (Qt.Key_Delete, Qt.Key_Backspace) and path is not None:
            ev.accept()
            self.deleteRequested.emit(path)
            return
        super().keyPressEvent(ev)


__all__ = ['WorldView', 'MapItem', 'render_map_image']
