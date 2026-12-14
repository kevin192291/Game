"""Tile animation editor (non-modal), modelled on Tiled's.

It edits the animation of the tile selected in the Tileset panel. Right-click that tile on the
map (picker) or in the tileset to target it, and the header shows it large. Click tiles on the
right to append frames; Shift-click appends the run of tiles up to the clicked one. Every
change is an undo step, and the map preview plays the result straight away.

Animations belong to the tileset (its .tiles.json, model/tiles.py), so every map that uses it
plays them, and each change is saved to that file at once."""
from __future__ import annotations

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QScrollArea,
                             QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from ..model import MAX_FRAME_MS, Frame, frame_at
from .commands import TilePropertiesCommand
from .icons import icon
from .tileset_panel import TilesetView

PREVIEW = 96


class AnimationDialog(QDialog):
    def __init__(self, session, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self.setWindowTitle('Tile Animation Editor')
        self.resize(900, 560)
        self._loading = False
        self._preview_tile: int | None = None

        splitter = QSplitter()
        outer = QVBoxLayout(self)
        outer.addWidget(splitter)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 6, 0)
        head = QHBoxLayout()
        self.base_image = QLabel()
        self.base_image.setFixedSize(48, 48)
        self.base_image.setAlignment(Qt.AlignCenter)
        head.addWidget(self.base_image)
        titles = QVBoxLayout()
        self.base_title = QLabel()
        self.base_title.setObjectName('heading')
        titles.addWidget(self.base_title)
        self.hint = QLabel()
        self.hint.setObjectName('hint')
        self.hint.setWordWrap(True)
        titles.addWidget(self.hint)
        head.addLayout(titles, 1)
        self.preview = QLabel()
        self.preview.setFixedSize(PREVIEW, PREVIEW)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet('background: #1e1f22; border: 1px solid #3a3d43;')
        head.addWidget(self.preview)
        lv.addLayout(head)
        self.loop_info = QLabel()
        self.loop_info.setObjectName('hint')
        lv.addWidget(self.loop_info)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(['Frame', 'Tile', 'Duration (ms)'])
        self.table.verticalHeader().hide()
        self.table.setIconSize(QSize(32, 32))
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.itemChanged.connect(self._duration_edited)
        lv.addWidget(self.table, 1)

        row = QHBoxLayout()
        row.addWidget(QLabel('Duration'))
        self.duration = QSpinBox()
        self.duration.setRange(1, MAX_FRAME_MS)
        self.duration.setSingleStep(10)
        self.duration.setValue(150)
        self.duration.setSuffix(' ms')
        self.duration.setToolTip('Duration for new frames, and for the Apply buttons')
        row.addWidget(self.duration)
        apply_sel = QPushButton('Apply to selected')
        apply_all = QPushButton('Apply to all')
        row.addWidget(apply_sel)
        row.addWidget(apply_all)
        row.addStretch(1)
        lv.addLayout(row)

        row = QHBoxLayout()
        buttons = {}
        for key, icon_name, tip in (('up', 'up', 'Move the selected frames earlier'),
                                    ('down', 'down', 'Move the selected frames later'),
                                    ('remove', 'remove', 'Remove the selected frames (Delete)')):
            b = QToolButton()
            b.setIcon(icon(icon_name))
            b.setToolTip(tip)
            row.addWidget(b)
            buttons[key] = b
        clear = QPushButton('Remove animation')
        row.addStretch(1)
        row.addWidget(clear)
        lv.addLayout(row)
        splitter.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(6, 0, 0, 0)
        tip = QLabel('Click a tile to add it as a frame. Shift-click adds every tile from the last frame to it.')
        tip.setObjectName('hint')
        tip.setWordWrap(True)
        rv.addWidget(tip)
        self.picker = TilesetView(session, 'frames')
        scroll = QScrollArea()
        scroll.setWidget(self.picker)
        scroll.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        rv.addWidget(scroll, 1)
        splitter.addWidget(right)
        splitter.setSizes([430, 470])

        apply_sel.clicked.connect(lambda: self._apply_duration(False))
        apply_all.clicked.connect(lambda: self._apply_duration(True))
        buttons['up'].clicked.connect(lambda: self._move(-1))
        buttons['down'].clicked.connect(lambda: self._move(1))
        buttons['remove'].clicked.connect(self._remove)
        clear.clicked.connect(lambda: self._set([], 'Remove animation'))
        self.picker.tileClicked.connect(self._tile_clicked)

        for signal in (session.stampChanged, session.animationsChanged, session.tilesetChanged, session.documentReplaced,
                       session.tilesChanged):
            signal.connect(self.refresh)
        session.animationFrame.connect(self._update_preview)
        self.refresh()

    # --- data -----------------------------------------------------------------------------------
    @property
    def base(self) -> int:
        return self.session.current_tile

    def frames(self) -> list[Frame]:
        return list(self.session.doc.tile_animations.get(self.base, []))

    def _set(self, frames: list[Frame], text: str, select: list[int] | None = None) -> None:
        if frames == self.frames():
            return
        props = self.session.editable_tiles()
        if props is None:
            return
        self.session.push_tiles(TilePropertiesCommand(self.session, props, f'{text} (tile {self.base})',
                                                      animations={self.base: frames}))
        if select:
            self._select_rows(select)

    # --- view -----------------------------------------------------------------------------------
    def _tile_icon(self, tile: int, size: int) -> QIcon:
        pm = self.session.tileset.scaled(tile, size, size)
        return QIcon(pm) if pm is not None else QIcon()

    def refresh(self) -> None:
        ts, base, frames = self.session.tileset, self.base, self.frames()
        self.base_title.setText(f'Animating tile {base}')
        props = self.session.doc.tile_properties
        where = f'every map that uses {props.image_name}' if props is not None else 'this map'
        self.hint.setText(f'Every cell with this tile plays the animation, on {where}. '
                          'To animate another tile, select it in the Tileset panel or right-click it on the map.')
        pm = ts.scaled(base, 48, 48)
        self.base_image.setPixmap(pm if pm is not None else icon('star').pixmap(32))
        total = sum(f.duration for f in frames)
        self.loop_info.setText(f'{len(frames)} frames, {total} ms per loop' if frames
                               else 'No animation yet: click tiles on the right to add frames.')
        self._loading = True
        selected = self._selected_rows()
        self.table.setRowCount(len(frames))
        for n, frame in enumerate(frames):
            number = QTableWidgetItem(str(n + 1))
            number.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            number.setTextAlignment(Qt.AlignCenter)
            tile = QTableWidgetItem(self._tile_icon(frame.tile, 32), f'  {frame.tile}')
            tile.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            duration = QTableWidgetItem(str(frame.duration))
            duration.setTextAlignment(Qt.AlignCenter)
            duration.setToolTip('Double-click to edit')
            self.table.setItem(n, 0, number)
            self.table.setItem(n, 1, tile)
            self.table.setItem(n, 2, duration)
        self._loading = False
        self._select_rows([r for r in selected if r < len(frames)])
        self._preview_tile = None
        self._update_preview()
        self.picker.update()

    def _update_preview(self) -> None:
        frames = self.frames()
        tile = frame_at(frames, self.session.animation_ms()) if frames and self.session.play_animations else \
            (frames[0].tile if frames else self.base)
        if tile == self._preview_tile:
            return
        self._preview_tile = tile
        pm = self.session.tileset.scaled(tile, PREVIEW - 8, PREVIEW - 8)
        if pm is None:
            self.preview.clear()
        else:
            self.preview.setPixmap(pm)

    def _selected_rows(self) -> list[int]:
        return sorted({index.row() for index in self.table.selectedIndexes()})

    def _select_rows(self, rows: list[int]) -> None:
        self.table.clearSelection()
        mode = self.table.selectionMode()
        self.table.setSelectionMode(QAbstractItemView.MultiSelection)
        for r in rows:
            self.table.selectRow(r)
        self.table.setSelectionMode(mode)
        if rows:
            self.table.scrollToItem(self.table.item(rows[-1], 0))

    # --- editing --------------------------------------------------------------------------------
    def _tile_clicked(self, tile: int, modifiers: int) -> None:
        if not self.session.tileset.has(self.base):
            self.session.message.emit('Select the tile to animate in the Tileset panel first.')
            return
        frames, ms = self.frames(), self.duration.value()
        if modifiers & Qt.ShiftModifier:
            start = frames[-1].tile if frames else self.base
            step = 1 if tile >= start else -1
            first = start + step if frames else start
            new = [Frame(t, ms) for t in range(first, tile + step, step)] or [Frame(tile, ms)]
        else:
            new = [Frame(tile, ms)]
        frames += new
        self._set(frames, 'Add frame' if len(new) == 1 else f'Add {len(new)} frames', [len(frames) - 1])

    def _apply_duration(self, everything: bool) -> None:
        frames = self.frames()
        rows = list(range(len(frames))) if everything else self._selected_rows()
        if not rows:
            self.session.message.emit('Select frames first, or use Apply to all.')
            return
        ms = self.duration.value()
        self._set([Frame(f.tile, ms) if n in rows else f for n, f in enumerate(frames)], 'Change frame duration', rows)

    def _duration_edited(self, item: QTableWidgetItem) -> None:
        if self._loading or item.column() != 2:
            return
        frames = self.frames()
        try:
            ms = int(item.text())
            if not 1 <= ms <= MAX_FRAME_MS:
                raise ValueError
        except ValueError:
            self.session.message.emit(f'Frame durations are 1 to {MAX_FRAME_MS} ms.')
            self.refresh()
            return
        n = item.row()
        frames[n] = Frame(frames[n].tile, ms)
        self._set(frames, 'Change frame duration', [n])

    def _move(self, step: int) -> None:
        rows, frames = self._selected_rows(), self.frames()
        if not rows or rows[0] + step < 0 or rows[-1] + step >= len(frames):
            return
        for n in (rows if step < 0 else reversed(rows)):
            frames[n], frames[n + step] = frames[n + step], frames[n]
        self._set(frames, 'Reorder frames', [n + step for n in rows])

    def _remove(self) -> None:
        rows = set(self._selected_rows())
        if rows:
            self._set([f for n, f in enumerate(self.frames()) if n not in rows], 'Remove frames')

    def keyPressEvent(self, ev) -> None:
        if ev.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.table.hasFocus():
            self._remove()
        else:
            super().keyPressEvent(ev)
