"""Collision panel: which flags the brush paints on the Collision layer, plus a colour legend.
Tiles' own collision is set from the Tileset panel (right-click a tile)."""
from __future__ import annotations

from PyQt5.QtGui import QColor, QIcon, QPixmap
from PyQt5.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..model.flags import FLAGS, MONSTER_SPAWN, describe
from .icons import SKULL, emoji_pixmap


def _swatch(color: str) -> QIcon:
    pm = QPixmap(14, 14)
    pm.fill(QColor(color))
    return QIcon(pm)


class CollisionPanel(QWidget):
    def __init__(self, session, select_collision_layer, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self.boxes = []
        for flag in FLAGS:
            box = QCheckBox(f'{flag.label}   ({flag.cpp_name})')
            box.setIcon(QIcon(emoji_pixmap(SKULL, 16)) if flag.mask == MONSTER_SPAWN else _swatch(flag.color))
            box.toggled.connect(self._changed)
            layout.addWidget(box)
            self.boxes.append(box)
        row = QHBoxLayout()
        go = QPushButton('Edit collision')
        go.setToolTip('Make the Collision layer active')
        go.clicked.connect(select_collision_layer)
        row.addWidget(go)
        row.addStretch(1)
        layout.addLayout(row)
        self.summary = QLabel()
        self.summary.setObjectName('hint')
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        layout.addStretch(1)
        session.brushFlagsChanged.connect(self.refresh)
        session.activeLayerChanged.connect(self.refresh)
        self.refresh()
        self.setMinimumHeight(self.sizeHint().height())

    def refresh(self) -> None:
        value = self.session.brush_flags
        for box, flag in zip(self.boxes, FLAGS):
            box.blockSignals(True)
            box.setChecked(bool(value & flag.mask))
            box.blockSignals(False)
        active = self.session.active_layer is self.session.doc.collision
        where = 'Right-click a cell to pick its flags.' if active else 'Select the Collision layer (Ctrl+3) to paint.'
        self.summary.setText(f'Paints: <b>{describe(value)}</b><br>{where}<br>'
                             'Dashed cells get it from their Base or Detail tile: right-click the tile in the Tileset panel.')

    def _changed(self) -> None:
        value = sum(flag.mask for box, flag in zip(self.boxes, FLAGS) if box.isChecked())
        self.session.set_brush_flags(value)
