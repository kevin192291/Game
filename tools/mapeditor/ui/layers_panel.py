"""Layers panel. The top of the list is drawn last (on top), like most editors.

Base, Objects and Collision are fixed: they can't be removed or renamed. Base stays at the
bottom and Collision at the top. Custom tile layers can be added anywhere in between, so a
layer above Objects draws over the player (roofs, tree tops)."""
from __future__ import annotations

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QToolButton, QTreeWidget,
                             QTreeWidgetItem, QVBoxLayout, QWidget)

from ..model import EMPTY_TILE, GridLayer, LayerKind
from .commands import AddLayerCommand, MoveLayerCommand, RemoveLayerCommand, SetLayerAttributeCommand
from .icons import icon

KIND_ICON = {LayerKind.BASE: 'layer_base', LayerKind.DETAIL: 'layer_detail', LayerKind.TILES: 'layer_tiles',
             LayerKind.OBJECTS: 'layer_objects', LayerKind.COLLISION: 'layer_collision'}
KIND_HELP = {
    LayerKind.BASE: 'Base: ground tiles. Always the bottom layer.',
    LayerKind.DETAIL: 'Detail: flowers, rocks, signs on the ground; see-through pixels show Base. Always just '
                      'above Base. Its tiles\' collision counts.',
    LayerKind.TILES: 'Custom tile layer: sticks to the grid. Put it above Objects to draw over the player.',
    LayerKind.OBJECTS: 'Objects: free-positioned tiles, zones (doors, triggers) and points (spawns).',
    LayerKind.COLLISION: 'Collision: flags per cell (solid, water, ...). Not drawn by the game.',
}
NAME, EYE, LOCK = 0, 1, 2


class LayersPanel(QWidget):
    def __init__(self, session, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self._rows: list = []   # tree row -> layer
        self._rebuilding = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setIconSize(QSize(18, 18))
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(NAME, QHeaderView.Stretch)
        for column in (EYE, LOCK):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
            header.resizeSection(column, 28)
        layout.addWidget(self.tree, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(2)
        self.add_btn = self._button(buttons, 'add', 'Add a tile layer above the selected layer (Ctrl+Shift+N)', self.add_layer)
        self.dup_btn = self._button(buttons, 'duplicate', 'Duplicate the selected tile layer', self.duplicate_layer)
        self.remove_btn = self._button(buttons, 'remove', 'Remove the selected tile layer', self.remove_layer)
        buttons.addStretch(1)
        self.up_btn = self._button(buttons, 'up', 'Move the layer up (drawn later)', lambda: self.move_layer(+1))
        self.down_btn = self._button(buttons, 'down', 'Move the layer down (drawn earlier)', lambda: self.move_layer(-1))
        layout.addLayout(buttons)
        self.help = QLabel()
        self.help.setObjectName('hint')
        self.help.setWordWrap(True)
        layout.addWidget(self.help)

        self.tree.currentItemChanged.connect(self._current_changed)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemChanged.connect(self._renamed)
        session.layersChanged.connect(self.rebuild)
        session.documentReplaced.connect(self.rebuild)
        session.activeLayerChanged.connect(self._sync_current)
        self.rebuild()

    @staticmethod
    def _button(layout, icon_name: str, tip: str, slot) -> QToolButton:
        button = QToolButton()
        button.setIcon(icon(icon_name))
        button.setToolTip(tip)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    # --- view ---------------------------------------------------------------------------------
    def rebuild(self) -> None:
        self._rebuilding = True
        self.tree.clear()
        self._rows = list(reversed(self.session.doc.layers))
        for layer in self._rows:
            item = QTreeWidgetItem()
            item.setText(NAME, layer.name)
            item.setIcon(NAME, icon(KIND_ICON[layer.kind]))
            item.setToolTip(NAME, KIND_HELP[layer.kind])
            item.setIcon(EYE, icon('eye' if layer.visible else 'eye_off'))
            item.setToolTip(EYE, 'Hide layer' if layer.visible else 'Show layer')
            item.setIcon(LOCK, icon('lock' if layer.locked else 'unlock'))
            item.setToolTip(LOCK, 'Unlock layer' if layer.locked else 'Lock layer')
            flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
            if layer.kind is LayerKind.TILES:
                flags |= Qt.ItemIsEditable
            else:
                font = item.font(NAME)
                font.setBold(True)
                item.setFont(NAME, font)
            item.setFlags(flags)
            if not layer.visible:
                item.setForeground(NAME, self.palette().mid())
            self.tree.addTopLevelItem(item)
        # Room for the four fixed layers and one more without scrolling, whatever size the dock is.
        row = self.tree.sizeHintForRow(0)
        if row > 0:
            self.tree.setMinimumHeight(5 * row + 2 * self.tree.frameWidth())
        self._rebuilding = False
        self._sync_current()

    def _sync_current(self) -> None:
        layer = self.session.active_layer
        if layer in self._rows:
            self._rebuilding = True
            self.tree.setCurrentItem(self.tree.topLevelItem(self._rows.index(layer)))
            self._rebuilding = False
        self._update_buttons()

    def _update_buttons(self) -> None:
        doc, layer = self.session.doc, self.session.active_layer
        index = doc.layers.index(layer)
        self.remove_btn.setEnabled(layer.removable)
        self.dup_btn.setEnabled(layer.removable)
        self.up_btn.setEnabled(doc.can_move(layer, index + 1))
        self.down_btn.setEnabled(doc.can_move(layer, index - 1))
        self.help.setText(KIND_HELP[layer.kind])

    # --- events -------------------------------------------------------------------------------
    def _layer(self, item: QTreeWidgetItem):
        return self._rows[self.tree.indexOfTopLevelItem(item)]

    def _current_changed(self, current, _previous) -> None:
        if current is not None and not self._rebuilding:
            self.session.set_active_layer(self._layer(current))

    def _clicked(self, item: QTreeWidgetItem, column: int) -> None:
        layer = self._layer(item)
        if column == EYE:
            self.session.push(SetLayerAttributeCommand(self.session, layer, 'visible', not layer.visible,
                                                       f"{'Hide' if layer.visible else 'Show'} '{layer.name}'"))
        elif column == LOCK:
            self.session.push(SetLayerAttributeCommand(self.session, layer, 'locked', not layer.locked,
                                                       f"{'Unlock' if layer.locked else 'Lock'} '{layer.name}'"))

    def _renamed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._rebuilding or column != NAME:
            return
        layer = self._layer(item)
        name = item.text(NAME).strip()
        taken = {l.name for l in self.session.doc.layers if l is not layer}
        if not name or name in taken or name == layer.name:
            if name in taken:
                self.session.message.emit(f"There is already a layer called '{name}'.")
            self.rebuild()
            return
        self.session.push(SetLayerAttributeCommand(self.session, layer, 'name', name, f"Rename layer to '{name}'"))

    # --- actions (also used by the Layer menu) --------------------------------------------------
    def add_layer(self) -> None:
        doc = self.session.doc
        layer = GridLayer(doc.unique_layer_name(), LayerKind.TILES, [EMPTY_TILE] * doc.cell_count)
        self.session.push(AddLayerCommand(self.session, layer, doc.insert_index_above(self.session.active_layer)))

    def duplicate_layer(self) -> None:
        layer, doc = self.session.active_layer, self.session.doc
        if layer.removable:
            copy = layer.copy(doc.unique_layer_name(f'{layer.name} copy'))
            self.session.push(AddLayerCommand(self.session, copy, doc.layers.index(layer) + 1, 'Duplicate layer'))

    def remove_layer(self) -> None:
        layer = self.session.active_layer
        if layer.removable:
            self.session.push(RemoveLayerCommand(self.session, layer))

    def move_layer(self, step: int) -> None:
        layer, doc = self.session.active_layer, self.session.doc
        target = doc.layers.index(layer) + step
        if doc.can_move(layer, target):
            self.session.push(MoveLayerCommand(self.session, layer, target))
