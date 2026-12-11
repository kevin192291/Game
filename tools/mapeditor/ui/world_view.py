"""The World tab: every map in the project, stitched together where world.json places it.

* Drag a map to move it. It snaps to the tile grid and pulls against the edges of nearby maps,
  so screens line up edge to edge. Every move is saved to world.json straight away (and undoable).
* Edges where two maps touch are highlighted: the player can walk across them.
* Door links are drawn between maps: green for a door with its door back, orange (arrow)
  for a door that's missing its door back, blue for a deliberate one-way door, red for a door
  whose map is gone.
* Double-click a map to open it. The wheel zooms; drag empty space to pan.
"""
from __future__ import annotations

import math
from pathlib import Path

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import QGraphicsItem, QGraphicsObject, QGraphicsScene, QGraphicsView, QMenu

from ..model import MapDocument
from ..model.project import overlapping, seams, snap
from . import theme
from .icons import icon

MAX_IMAGE_SIDE = 2048       # map thumbnails are drawn at most this big (pixels)
SNAP_SCREEN_PX = 14         # how close (on screen) a map edge must be to pull on another
RENDER_DELAY_MS = 250
LINK_COLORS = {'paired': theme.ARRIVAL, 'no_back': '#ffa726', 'one_way': '#4fc3f7', 'broken': '#ff5252'}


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
        color = QColor('#ff5252') if self.problem else QColor(theme.ACCENT) if self.isSelected() \
            else QColor('#ffffff') if self._hover else QColor(255, 255, 255, 90)
        pen = QPen(color, 3 if self.isSelected() or self.problem else 1.5)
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
    openRequested = pyqtSignal(object)    # Path of a map to open

    def __init__(self, session, workspace, parent=None) -> None:
        super().__init__(parent)
        self.session, self.workspace = session, workspace
        self.setScene(QGraphicsScene(self))
        self.items_by_name: dict[str, MapItem] = {}
        self.snapping = False
        self._fitted = False
        self.setRenderHint(QPainter.SmoothPixmapTransform, False)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setBackgroundBrush(QColor(theme.CANVAS_BG))
        self.setStyleSheet('QGraphicsView { border: none; }')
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
        return (f'<b>{name}</b><br>{doc.width} x {doc.height} tiles<br>{out} door{"s" if out != 1 else ""} out, '
                f'{into} in<br><i>Double-click to open. Drag to move.</i>')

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
        self.zoom_step(1 if ev.angleDelta().y() > 0 else -1)
        ev.accept()

    def contextMenuEvent(self, ev) -> None:
        item = self.itemAt(ev.pos())
        menu = QMenu(self)
        if isinstance(item, MapItem):
            menu.addAction(icon('open'), f'Open {item.name}', lambda: self.openRequested.emit(item.path))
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

    def drawForeground(self, p: QPainter, rect: QRectF) -> None:
        if not self.items_by_name:
            p.save()
            p.resetTransform()
            p.setPen(QColor('#8d929a'))
            p.drawText(self.viewport().rect(), Qt.AlignCenter,
                       'This project has no maps yet.\nFile > New Map makes one in the project folder.')
            p.restore()
            return
        p.setRenderHint(QPainter.Antialiasing)
        self._draw_seams(p)
        self._draw_links(p)
        self._draw_names(p)

    def _cosmetic(self, color, width: float, style=Qt.SolidLine) -> QPen:
        pen = QPen(QColor(color), width, style)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.RoundCap)
        return pen

    def _draw_seams(self, p: QPainter) -> None:
        placements = [pl._replace(x=round(self.items_by_name[pl.name].pos().x()),
                                  y=round(self.items_by_name[pl.name].pos().y()))
                      for pl in self.workspace.placements() if pl.name in self.items_by_name]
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
        p.save()
        p.resetTransform()
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setBold(True)
        p.setFont(font)
        metrics = p.fontMetrics()
        open_tabs = {t.path: t for t in self.session.tabs if t.path is not None}
        for name, item in self.items_by_name.items():
            tab = open_tabs.get(item.path)
            text = name + (' *' if tab is not None and tab.dirty else '')
            corner = self.mapFromScene(item.pos())
            box = QRectF(corner.x(), corner.y() - metrics.height() - 4, metrics.horizontalAdvance(text) + 10,
                         metrics.height() + 4)
            p.fillRect(box, QColor(20, 21, 24, 215))
            p.setPen(QColor('#ff8a80') if item.problem else QColor(theme.ACCENT) if tab is not None else QColor('#dcdfe4'))
            p.drawText(box, Qt.AlignCenter, text)
        p.restore()

    def selected_name(self) -> str | None:
        items = [i for i in self.scene().selectedItems() if isinstance(i, MapItem)]
        return items[0].name if items else None


__all__ = ['WorldView', 'MapItem', 'render_map_image']
