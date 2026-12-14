"""The tileset: pick tiles to paint (drag for a multi-tile stamp). Animated tiles carry a
play badge, and tiles with collision are tinted in their flag's colour. Right-click a tile to
change its collision or animation: they belong to the tile, on every map that uses the tileset
(model/tiles.py). The same view, in 'frames' mode, is the frame picker of the animation editor."""
from __future__ import annotations

from PyQt5.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QMenu, QScrollArea, QToolButton, QToolTip,
                             QVBoxLayout, QWidget)

from ..model import Stamp
from ..model.edits import normalized
from ..model.flags import FLAGS, describe, flag_letters, primary_flag
from . import theme
from .commands import TilePropertiesCommand
from .icons import icon


class TilesetView(QWidget):
    """mode='stamp': click or drag a rectangle to choose what to paint.
    mode='frames': clicking emits tileClicked (the animation editor appends frames)."""
    tileClicked = pyqtSignal(int, int)              # tile, keyboard modifiers
    tileMenuRequested = pyqtSignal(int, QPoint)     # tile, global position

    def __init__(self, session, mode: str = 'stamp', parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self.mode = mode
        self.zoom = 2
        self._drag_from: tuple[int, int] | None = None
        self._drag_to: tuple[int, int] | None = None
        self._hover: int | None = None
        self.setMouseTracking(True)
        session.tilesetChanged.connect(self.refresh)
        session.documentReplaced.connect(self.refresh)
        session.stampChanged.connect(self.update)
        session.animationsChanged.connect(self.update)
        session.tilesChanged.connect(self.update)
        session.viewOptionsChanged.connect(self.update)
        self.refresh()

    @property
    def tile_size(self) -> QSize:
        ts = self.session.tileset
        return QSize(ts.tile_width * self.zoom, ts.tile_height * self.zoom)

    def set_zoom(self, zoom: int) -> None:
        self.zoom = zoom
        self.refresh()

    def refresh(self) -> None:
        ts = self.session.tileset
        size = self.tile_size
        self.setFixedSize(max(1, ts.columns * size.width()), max(1, ts.rows * size.height()))
        self.update()

    def tile_at(self, pos: QPoint) -> int | None:
        size = self.tile_size
        return self.session.tileset.tile_at(pos.x() // size.width(), pos.y() // size.height())

    def tile_rect(self, tile: int) -> QRect:
        col, row = self.session.tileset.cell_of(tile)
        size = self.tile_size
        return QRect(col * size.width(), row * size.height(), size.width(), size.height())

    # --- painting -----------------------------------------------------------------------------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.fillRect(event.rect(), QColor(theme.CHECKER_A))
        ts, session = self.session.tileset, self.session
        size = self.tile_size
        for tile in range(ts.count):
            rect = self.tile_rect(tile)
            if rect.intersects(event.rect()):
                p.drawPixmap(rect.topLeft(), ts.scaled(tile, size.width(), size.height()))
        p.setPen(QPen(QColor(0, 0, 0, 90), 1))
        for c in range(ts.columns + 1):
            p.drawLine(c * size.width(), 0, c * size.width(), self.height())
        for r in range(ts.rows + 1):
            p.drawLine(0, r * size.height(), self.width(), r * size.height())

        props = session.doc.tile_properties
        if self.mode == 'stamp' and session.show_tile_flags and props is not None and props.usable:
            self._paint_flags(p, props.flags, event.rect())
        for tile in session.doc.tile_animations:
            if ts.has(tile):
                self._badge(p, QRectF(self.tile_rect(tile)))

        if self.mode == 'stamp':
            rect = self._stamp_rect()
            if rect is not None:
                self._frame(p, rect, theme.TILE_SELECTION, 3)
        else:
            base = session.current_tile
            frames = session.doc.tile_animations.get(base, [])
            font = QFont(self.font())
            font.setPixelSize(10)
            font.setBold(True)
            p.setFont(font)
            for n, frame in enumerate(frames):
                if ts.has(frame.tile):
                    r = self.tile_rect(frame.tile)
                    self._frame(p, r, theme.ACCENT, 2)
                    p.fillRect(QRect(r.left() + 2, r.bottom() - 13, 14, 12), QColor(0, 0, 0, 180))
                    p.setPen(QColor(theme.ACCENT))
                    p.drawText(QRect(r.left() + 2, r.bottom() - 13, 14, 12), Qt.AlignCenter, str(n + 1))
            if ts.has(base):
                self._frame(p, self.tile_rect(base), theme.TILE_SELECTION, 3)
        if self._hover is not None:
            self._frame(p, self.tile_rect(self._hover), '#ffffff', 1)

    def _paint_flags(self, p: QPainter, flags: dict[int, int], clip: QRect) -> None:
        """Tiles with collision: tinted in their main flag's colour, with the flags' letters if there's room."""
        ts, size = self.session.tileset, self.tile_size
        letters = size.width() >= 24 and size.height() >= 20
        if letters:
            font = QFont(self.font())
            font.setPixelSize(10)
            font.setBold(True)
            p.setFont(font)
        p.setBrush(Qt.NoBrush)
        for tile, value in flags.items():
            rect = self.tile_rect(tile)
            if not value or not ts.has(tile) or not rect.intersects(clip):
                continue
            flag = primary_flag(value)
            color = QColor(flag.color if flag else '#ffffff')
            fill = QColor(color)
            fill.setAlpha(70)
            p.fillRect(rect, fill)
            p.setPen(QPen(color, 1))
            p.drawRect(rect.adjusted(1, 1, -2, -2))
            if letters:
                text = flag_letters(value)
                box = QRect(rect.left() + 2, rect.bottom() - 12, 7 * len(text) + 4, 11)
                p.fillRect(box, QColor(0, 0, 0, 170))
                p.setPen(QColor('white'))
                p.drawText(box, Qt.AlignCenter, text)

    def _stamp_rect(self) -> QRect | None:
        """The selected stamp, or the rectangle being dragged."""
        size = self.tile_size
        if self._drag_from is not None and self._drag_to is not None:
            left, top, right, bottom = normalized(*self._drag_from, *self._drag_to)
        else:
            stamp, ts = self.session.stamp, self.session.tileset
            if not ts.has(stamp.first):
                return None
            left, top = ts.cell_of(stamp.first)
            right, bottom = left + stamp.width - 1, top + stamp.height - 1
        return QRect(left * size.width(), top * size.height(),
                     (right - left + 1) * size.width(), (bottom - top + 1) * size.height())

    @staticmethod
    def _frame(p: QPainter, rect: QRect, color: str, width: int) -> None:
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(color), width))
        half = width // 2
        p.drawRect(rect.adjusted(half, half, -half - (width % 2 == 0), -half - (width % 2 == 0)))

    @staticmethod
    def _badge(p: QPainter, cell: QRectF) -> None:
        size = 11.0 if cell.width() >= 24 else 7.0
        box = QRectF(cell.right() - size - 1, cell.top() + 1, size, size)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 175))
        p.drawRoundedRect(box, 2, 2)
        m = size * 0.27
        p.setBrush(QColor(theme.ACCENT))
        p.drawPolygon(QPolygonF([QPointF(box.left() + m * 1.15, box.top() + m), QPointF(box.right() - m, box.center().y()),
                                 QPointF(box.left() + m * 1.15, box.bottom() - m)]))

    # --- input ----------------------------------------------------------------------------------
    def _cell(self, pos: QPoint) -> tuple[int, int]:
        ts, size = self.session.tileset, self.tile_size
        return (max(0, min(ts.columns - 1, pos.x() // size.width())),
                max(0, min(ts.rows - 1, pos.y() // size.height())))

    def mousePressEvent(self, ev) -> None:
        tile = self.tile_at(ev.pos())
        if ev.button() != Qt.LeftButton or tile is None:
            return
        if self.mode == 'frames':
            self.tileClicked.emit(tile, int(ev.modifiers()))
        else:
            self._drag_from = self._drag_to = self._cell(ev.pos())
            self.update()

    def mouseMoveEvent(self, ev) -> None:
        hover = self.tile_at(ev.pos())
        if hover != self._hover:
            self._hover = hover
            self.update()
        if self._drag_from is not None:
            cell = self._cell(ev.pos())
            if cell != self._drag_to:
                self._drag_to = cell
                self.update()

    def mouseReleaseEvent(self, ev) -> None:
        if self._drag_from is None or ev.button() != Qt.LeftButton:
            return
        ts = self.session.tileset
        left, top, right, bottom = normalized(*self._drag_from, *self._drag_to)
        self._drag_from = self._drag_to = None
        values = tuple(ts.tile_at(c, r) for r in range(top, bottom + 1) for c in range(left, right + 1))
        self.session.set_stamp(Stamp(right - left + 1, bottom - top + 1, values))
        self.update()

    def leaveEvent(self, ev) -> None:
        self._hover = None
        self.update()

    def contextMenuEvent(self, ev) -> None:
        tile = self.tile_at(ev.pos())
        if tile is not None:
            self.tileMenuRequested.emit(tile, ev.globalPos())

    def event(self, ev) -> bool:
        if ev.type() == ev.ToolTip:
            tile = self.tile_at(ev.pos())
            if tile is None:
                QToolTip.hideText()
            else:
                doc = self.session.doc
                frames = doc.tile_animations.get(tile)
                flags = doc.tile_flags(tile)
                text = f'Tile {tile}'
                if flags:
                    text += f'\nCollision: {describe(flags)}'
                if frames:
                    text += f'\nAnimated: {len(frames)} frames, {sum(f.duration for f in frames)} ms loop'
                if self.mode == 'stamp':
                    text += '\nRight-click to set its collision or animation (for every map).'
                QToolTip.showText(ev.globalPos(), text, self)
            return True
        return super().event(ev)


class TilesetPanel(QWidget):
    """Dock contents: header (tileset name, zoom, animation editor button), the tileset, and a footer."""

    def __init__(self, session, open_animation_editor, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        header = QHBoxLayout()
        self.name = QLabel()
        self.name.setObjectName('heading')
        header.addWidget(self.name, 1)
        self.zoom = QComboBox()
        self.zoom.addItems(['1x', '2x', '3x', '4x'])
        self.zoom.setCurrentIndex(1)
        self.zoom.setToolTip('Tileset zoom')
        header.addWidget(self.zoom)
        self.show_flags = QToolButton()
        self.show_flags.setIcon(icon('layer_collision'))
        self.show_flags.setCheckable(True)
        self.show_flags.setChecked(session.show_tile_flags)
        self.show_flags.setToolTip("Show the tiles' collision. Right-click a tile to change it.")
        self.show_flags.toggled.connect(lambda on: session.set_view_option('show_tile_flags', on))
        header.addWidget(self.show_flags)
        self.animate = QToolButton()
        self.animate.setIcon(icon('film'))
        self.animate.setToolTip('Edit the animation of the selected tile (A)')
        self.animate.clicked.connect(open_animation_editor)
        header.addWidget(self.animate)
        layout.addLayout(header)

        self.view = TilesetView(session, 'stamp')
        scroll = QScrollArea()
        scroll.setWidget(self.view)
        scroll.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        layout.addWidget(scroll, 1)

        self.footer = QLabel()
        self.footer.setObjectName('hint')
        self.footer.setWordWrap(True)
        layout.addWidget(self.footer)

        self.zoom.currentIndexChanged.connect(lambda i: self.view.set_zoom(i + 1))
        self.view.tileMenuRequested.connect(self._tile_menu)
        self._open_animation_editor = open_animation_editor
        for signal in (session.tilesetChanged, session.stampChanged, session.animationsChanged, session.documentReplaced,
                       session.tilesChanged):
            signal.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        ts, s = self.session.tileset, self.session
        if ts.ok:
            self.name.setText(f'{ts.path.name}')
            self.name.setToolTip(str(ts.path))
        else:
            self.name.setText(ts.error or 'No tileset')
            self.name.setToolTip('Choose a tileset in Map > Map Properties')
        stamp = s.stamp
        if not ts.ok:
            text = 'Map > Map Properties sets the tileset image.'
        elif stamp.width * stamp.height > 1:
            text = f'Stamp: {stamp.width} x {stamp.height} tiles from tile {stamp.first}'
        else:
            frames = s.doc.tile_animations.get(stamp.first)
            flags = s.doc.tile_flags(stamp.first)
            text = f'Tile {stamp.first}'
            if flags:
                text += f'  ·  {describe(flags)}'
            if frames:
                text += f'  ·  animated, {len(frames)} frames'
        self.footer.setText(text + f'   ({ts.count} tiles)' if ts.ok else text)

    # --- right-click menu ------------------------------------------------------------------------------
    def menu_tiles(self, tile: int) -> list[int]:
        """The tiles the right-click menu's collision items change: every selected tile if `tile` is
        one of several selected, otherwise just `tile`."""
        selected = sorted({t for t in self.session.stamp.values if t >= 0})
        return selected if tile in selected and len(selected) > 1 else [tile]

    def tile_menu(self, tile: int) -> QMenu:
        s = self.session
        tiles = self.menu_tiles(tile)
        props = s.doc.tile_properties
        menu = QMenu(self)
        what = f'tile {tile}' if len(tiles) == 1 else f'the {len(tiles)} selected tiles'
        where = f'every map that uses {props.image_name}' if props is not None else 'every map'
        title = menu.addAction(icon('layer_collision'), f'Collision of {what}:')
        title.setEnabled(False)
        title.setToolTip(f'Saved with the tileset, for {where}')
        for flag in FLAGS:
            action = menu.addAction(f'{flag.label}   ({flag.cpp_name})')   # no icon: Qt then shows a real checkbox
            action.setCheckable(True)
            action.setChecked(all(s.doc.tile_flags(t) & flag.mask for t in tiles))
            action.triggered.connect(lambda on, f=flag: self.set_flag(tiles, f.mask, on))
        clear = menu.addAction('No collision', lambda: self.set_flag(tiles, 0, False))
        clear.setEnabled(any(s.doc.tile_flags(t) for t in tiles))
        menu.addSeparator()
        animated = tile in s.doc.tile_animations
        menu.addAction(icon('film'), f'{"Edit" if animated else "Create"} animation of tile {tile}...',
                       lambda: self._animate(tile))
        return menu

    def _tile_menu(self, tile: int, pos: QPoint) -> None:
        self.tile_menu(tile).exec_(pos)

    def _animate(self, tile: int) -> None:
        self.session.select_tile(tile)
        self._open_animation_editor()

    def set_flag(self, tiles: list[int], mask: int, on: bool) -> None:
        """Turn the flag(s) in `mask` on or off for `tiles`, on every map that uses the tileset.
        mask=0 with on=False clears all of their flags."""
        s = self.session
        props = s.editable_tiles()
        if props is None:
            return
        changes = {}
        for tile in tiles:
            old = props.flags.get(tile, 0)
            new = (old | mask) if on else (old & ~mask if mask else 0)
            if new != old:
                changes[tile] = new
        if not changes:
            return
        what = f'tile {tiles[0]}' if len(tiles) == 1 else f'{len(changes)} tiles'
        if not mask:
            text = f'Clear collision of {what}'
        else:
            label = ' + '.join(f.label for f in FLAGS if f.mask & mask)
            text = f'{label} {"on" if on else "off"} for {what}'
        s.push_tiles(TilePropertiesCommand(s, props, text, flags=changes))
        s.message.emit(f'{text}, on every map that uses {props.image_name} (saved in {props.name}).')
