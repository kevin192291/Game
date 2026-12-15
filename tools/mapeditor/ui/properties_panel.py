"""Properties panel: edits the selected object (name, type, position, size, custom
properties). With nothing selected it summarises the map and the active layer.

Custom properties are typed (text, int, float, bool) and saved as real JSON types, so the
game can read them directly, e.g. a door's {"to_map": "overworld", "to_x": 12, "to_y": 9}."""
from __future__ import annotations

import html

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QAbstractItemView, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QPushButton, QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem,
                             QToolButton, QVBoxLayout, QWidget)

from ..model import LayerKind
from ..model.doors import describe as describe_link, is_door, link_of
from .commands import ChangeObjectCommand
from .icons import icon
from .theme import OBJECT_TYPE_SUGGESTIONS

PROPERTY_TYPES = ('string', 'int', 'float', 'bool')
SHAPE_NAMES = {'tile': 'Tile object', 'rect': 'Zone', 'point': 'Point'}


def _type_of(value) -> str:
    if isinstance(value, bool):
        return 'bool'
    if isinstance(value, int):
        return 'int'
    if isinstance(value, float):
        return 'float'
    return 'string'


def _parse(text: str, kind: str):
    """Text from the table to a typed value. Raises ValueError when it doesn't fit the type."""
    text = text.strip()
    if kind == 'int':
        return int(text or 0)
    if kind == 'float':
        return float(text or 0)
    if kind == 'bool':
        lowered = text.lower()
        if lowered in ('true', '1', 'yes', 'on'):
            return True
        if lowered in ('false', '0', 'no', 'off', ''):
            return False
        raise ValueError(f'{text!r} is not true or false')
    return text


def _show(value) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return str(value)


class PropertiesPanel(QWidget):
    def __init__(self, session, open_map_properties, edit_door=None, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self.edit_door = edit_door
        self._loading = False
        self.pages = QStackedWidget()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.addWidget(self.pages)

        # Page 0: map + layer summary.
        info = QWidget()
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(0, 0, 0, 0)
        self.map_info = QLabel()
        self.map_info.setWordWrap(True)
        self.map_info.setTextFormat(Qt.RichText)
        info_layout.addWidget(self.map_info)
        edit_map = QPushButton(icon('map'), 'Map properties...')
        edit_map.clicked.connect(open_map_properties)
        info_layout.addWidget(edit_map, 0, Qt.AlignLeft)
        self.layer_info = QLabel()
        self.layer_info.setObjectName('hint')
        self.layer_info.setWordWrap(True)
        info_layout.addWidget(self.layer_info)
        info_layout.addStretch(1)
        self.pages.addWidget(info)

        # Page 1: the selected object.
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel()
        self.title.setObjectName('heading')
        layout.addWidget(self.title)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.name = QLineEdit()
        self.name.setPlaceholderText('e.g. front_door')
        self.type = QComboBox()
        self.type.setEditable(True)
        self.type.addItems([''] + OBJECT_TYPE_SUGGESTIONS)
        self.type.lineEdit().setPlaceholderText('e.g. door, spawn, trigger')
        self.x, self.y, self.w, self.h = (self._spin(-100000, 100000) for _ in range(4))
        self.tile = self._spin(0, 100000)
        position = QHBoxLayout()
        position.addWidget(self.x)
        position.addWidget(self.y)
        size = QHBoxLayout()
        size.addWidget(self.w)
        size.addWidget(self.h)
        form.addRow('Name', self.name)
        form.addRow('Type', self.type)
        form.addRow('X, Y', position)
        self.size_label = QLabel('Size')
        form.addRow(self.size_label, size)
        self.tile_label = QLabel('Tile')
        form.addRow(self.tile_label, self.tile)
        layout.addLayout(form)

        self.door_box = QGroupBox('Door')
        door_layout = QVBoxLayout(self.door_box)
        self.door_label = QLabel()
        self.door_label.setWordWrap(True)
        self.door_label.setTextFormat(Qt.RichText)
        door_layout.addWidget(self.door_label)
        self.door_button = QPushButton(icon('door'), '')
        self.door_button.clicked.connect(self._edit_door)
        door_layout.addWidget(self.door_button, 0, Qt.AlignLeft)
        layout.addWidget(self.door_box)

        group = QGroupBox('Custom properties')
        group_layout = QVBoxLayout(group)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(['Name', 'Type', 'Value'])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 84)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        group_layout.addWidget(self.table)
        row = QHBoxLayout()
        add, remove = QToolButton(), QToolButton()
        add.setIcon(icon('add'))
        add.setToolTip('Add a property')
        remove.setIcon(icon('remove'))
        remove.setToolTip('Remove the selected property')
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        group_layout.addLayout(row)
        layout.addWidget(group, 1)
        self.pages.addWidget(page)

        self.name.editingFinished.connect(lambda: self._commit('name', self.name.text().strip(), 'Rename object'))
        self.type.lineEdit().editingFinished.connect(self._commit_type)
        self.type.activated.connect(lambda _: self._commit_type())
        for field, spin in (('x', self.x), ('y', self.y), ('width', self.w), ('height', self.h), ('tile', self.tile)):
            spin.valueChanged.connect(lambda value, f=field: self._commit(f, value, f'Change object {f}', merge=True))
        self.table.itemChanged.connect(lambda _: self._commit_properties())
        add.clicked.connect(self._add_property)
        remove.clicked.connect(self._remove_property)

        for signal in (session.selectionChanged, session.activeLayerChanged, session.documentReplaced,
                       session.mapChanged, session.tilesetChanged, session.layersChanged):
            signal.connect(self.refresh)
        session.objectChanged.connect(lambda obj: obj is session.selected and self.refresh())
        self.refresh()

    @staticmethod
    def _spin(lo: int, hi: int) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(lo, hi)
        spin.setKeyboardTracking(False)   # commit on Enter / arrows, not on every keystroke
        return spin

    # --- display -----------------------------------------------------------------------------
    def refresh(self) -> None:
        obj = self.session.selected
        if obj is None:
            self._show_info()
            return
        self.pages.setCurrentIndex(1)
        if self.name.hasFocus() or self.type.lineEdit().hasFocus():
            return   # don't clobber text being typed
        self._loading = True
        shape = obj.shape
        self.title.setText(f'{SHAPE_NAMES[shape]}  #{obj.id}')
        self.name.setText(obj.name)
        self.type.setEditText(obj.type)
        for spin, value in ((self.x, obj.x), (self.y, obj.y), (self.w, obj.width), (self.h, obj.height)):
            spin.setValue(value)
        resizable = shape == 'rect'
        self.w.setEnabled(resizable)
        self.h.setEnabled(resizable)
        self.size_label.setVisible(shape != 'point')
        self.w.setVisible(shape != 'point')
        self.h.setVisible(shape != 'point')
        self.tile_label.setVisible(shape == 'tile')
        self.tile.setVisible(shape == 'tile')
        if shape == 'tile':
            self.tile.setValue(obj.tile)
        self.door_box.setVisible(shape == 'rect' and self.edit_door is not None)
        if is_door(obj):
            link = link_of(obj)
            colour = '#dcdfe4' if link else '#ffb74d'
            text = f'Leads to <b style="color:{colour}">{describe_link(link)}</b>'
            workspace = getattr(self.session, 'workspace', None)
            found = workspace.link_for(self.session.tab, obj) if workspace is not None and link else None
            if found is not None:
                back = found.partner
                text += {
                    'paired': f'<br><span style="color:#66bb6a">⇄ Two-way: its door back is '
                              f'{"&#39;" + back.name + "&#39;" if back is not None and back.name else "there"}.</span>',
                    'no_back': '<br><span style="color:#ffb74d">No door back on that map yet.</span>',
                    'one_way': '<br><span style="color:#8d929a">One-way door (no door back).</span>',
                    'broken': '<br><span style="color:#ff5252">That map is missing.</span>',
                }[found.status]
            self.door_label.setText(text)
            self.door_button.setText('Change where it leads...')
        else:
            self.door_label.setText('Make this zone a door that takes the player to another map, or elsewhere on this one.')
            self.door_button.setText('Make it a door...')
        self._fill_table(obj.properties)
        self._loading = False

    def _fill_table(self, properties: dict) -> None:
        self.table.setRowCount(0)
        for name, value in properties.items():
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(name))
            kind = QComboBox()
            kind.addItems(PROPERTY_TYPES)
            kind.setCurrentText(_type_of(value))
            kind.currentIndexChanged.connect(lambda _: self._commit_properties())
            self.table.setCellWidget(row, 1, kind)
            self.table.setItem(row, 2, QTableWidgetItem(_show(value)))

    def _show_info(self) -> None:
        self.pages.setCurrentIndex(0)
        doc, ts, layer = self.session.doc, self.session.tileset, self.session.active_layer
        tileset = f'{ts.path.name} ({ts.count} tiles)' if ts.ok else f'<span style="color:#ff5252">{ts.error}</span>'
        counts = {'tile': 0, 'rect': 0, 'point': 0}
        for obj in doc.objects.objects:
            counts[obj.shape] += 1
        self.map_info.setText(
            f'<b>Map</b> {doc.width} x {doc.height} tiles, {doc.tile_width} x {doc.tile_height} px each<br>'
            f'<b>Tileset</b> {tileset}<br>'
            f'<b>Music</b> {html.escape(doc.music) if doc.music else "none"}<br>'
            f'<b>Layers</b> {len(doc.layers)}  ·  <b>Animated tiles</b> {len(doc.tile_animations)}<br>'
            f'<b>Objects</b> {counts["tile"]} tiles, {counts["rect"]} zones, {counts["point"]} points')
        if layer.kind is LayerKind.OBJECTS:
            text = (f"Active layer: {layer.name}. Select an object to edit its name, type and properties. "
                    "Door (D) makes doors, Rectangle (R) other zones such as triggers, Point (P) spawn points.")
        else:
            text = f"Active layer: {layer.name}. Select the Objects layer and an object to edit object properties."
        self.layer_info.setText(text)

    # --- editing -----------------------------------------------------------------------------
    def _edit_door(self) -> None:
        if self.session.selected is not None and self.edit_door is not None:
            self.edit_door(self.session.selected)

    def _commit(self, field: str, value, text: str, merge: bool = False) -> None:
        obj = self.session.selected
        if self._loading or obj is None or getattr(obj, field) == value:
            return
        if not self.session.editable(self.session.doc.objects):
            self.refresh()   # locked or hidden: put the stored value back
            return
        before = obj.state()
        after = {**before, field: value}
        key = f'{field}-{obj.id}' if merge else None
        self.session.push(ChangeObjectCommand(self.session, obj, before, after, text, merge_key=key))

    def _commit_type(self) -> None:
        self._commit('type', self.type.currentText().strip(), 'Change object type')

    def _table_properties(self) -> dict | None:
        out = {}
        for row in range(self.table.rowCount()):
            name_item, value_item = self.table.item(row, 0), self.table.item(row, 2)
            kind = self.table.cellWidget(row, 1)
            name = name_item.text().strip() if name_item else ''
            if not name:
                self.session.message.emit('Property names cannot be empty.')
                return None
            if name in out:
                self.session.message.emit(f"There are two properties called '{name}'.")
                return None
            try:
                out[name] = _parse(value_item.text() if value_item else '', kind.currentText())
            except ValueError:
                self.session.message.emit(f"'{name}': {value_item.text()!r} is not a valid {kind.currentText()}.")
                return None
        return out

    def _commit_properties(self) -> None:
        obj = self.session.selected
        if self._loading or obj is None:
            return
        if not self.session.editable(self.session.doc.objects):
            self.refresh()
            return
        properties = self._table_properties()
        if properties is None:
            self.refresh()   # put the last valid values back
            return
        if properties != obj.properties or [type(v) for v in properties.values()] != [type(v) for v in obj.properties.values()]:
            before = obj.state()
            self.session.push(ChangeObjectCommand(self.session, obj, before, {**before, 'properties': properties},
                                                  'Edit object properties'))

    def _add_property(self) -> None:
        obj = self.session.selected
        if obj is None or not self.session.editable(self.session.doc.objects):
            return
        n = 1
        while f'property{n}' in obj.properties:
            n += 1
        before = obj.state()
        properties = {**obj.properties, f'property{n}': ''}
        self.session.push(ChangeObjectCommand(self.session, obj, before, {**before, 'properties': properties},
                                              'Add object property'))
        self.table.editItem(self.table.item(self.table.rowCount() - 1, 0))

    def _remove_property(self) -> None:
        obj = self.session.selected
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        if obj is None or not rows or not self.session.editable(self.session.doc.objects):
            return
        names = [self.table.item(r, 0).text() for r in rows]
        before = obj.state()
        properties = {k: v for k, v in obj.properties.items() if k not in names}
        self.session.push(ChangeObjectCommand(self.session, obj, before, {**before, 'properties': properties},
                                              'Remove object property'))
