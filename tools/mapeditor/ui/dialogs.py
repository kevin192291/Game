"""Dialogs: new map, map properties, grid cell size, C++ export, keyboard shortcuts."""
from __future__ import annotations

import re
from pathlib import Path

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont, QGuiApplication, QIcon, QImageReader
from PyQt5.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                             QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                             QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..model.cpp import IDENTIFIER, level_snippet, parse_tile_names, used_pairs
from ..model.document import MAX_CELLS, MAX_TILE_SIZE
from ..model.flags import describe
from ..model.project import MAX_CELL
from .commands import MapProperties

IMAGE_FILTER = 'Images (*.png *.gif *.bmp *.jpg *.jpeg);;All files (*)'


class _TilesetField(QWidget):
    def __init__(self, path: Path | None, start_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self.start_dir = start_dir
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit(str(path) if path else '')
        self.edit.setPlaceholderText('Tileset image (.png, .gif)')
        browse = QPushButton('Browse...')
        browse.clicked.connect(self._browse)
        layout.addWidget(self.edit, 1)
        layout.addWidget(browse)

    def _browse(self) -> None:
        start = self.edit.text() or str(self.start_dir)
        path, _ = QFileDialog.getOpenFileName(self, 'Choose tileset image', start, IMAGE_FILTER)
        if path:
            self.edit.setText(path)

    def path(self) -> Path | None:
        text = self.edit.text().strip()
        return Path(text).resolve() if text else None


def _spin(lo: int, hi: int, value: int) -> QSpinBox:
    spin = QSpinBox()
    spin.setRange(lo, hi)
    spin.setValue(value)
    return spin


class MapSettingsDialog(QDialog):
    """Used for both File > New and Map > Map Properties."""

    def __init__(self, title: str, props: MapProperties, start_dir: Path, parent=None, creating: bool = False,
                 note: str = '', name: str | None = None, folder: Path | None = None) -> None:
        super().__init__(parent)
        self.creating = creating
        self.folder = folder
        self.setWindowTitle(title)
        self.original = props
        form = QFormLayout(self)
        self.name = None
        if name is not None:   # a new map in a project: it's saved in the project folder straight away
            self.name = QLineEdit(name)
            self.name.setToolTip('The map is saved as <name>.json in the project folder. The game loads it by this '
                                 'name.\nUse "folder/name" to put it in a subfolder.')
            form.addRow('Name', self.name)
        self.tileset = _TilesetField(props.tileset, start_dir)
        self.tile_w = _spin(1, MAX_TILE_SIZE, props.tile_width)
        self.tile_h = _spin(1, MAX_TILE_SIZE, props.tile_height)
        self.width = _spin(1, 2000, props.width)
        self.height = _spin(1, 2000, props.height)
        self.music = QLineEdit(props.music)
        self.music.setPlaceholderText('No music')
        self.music.setToolTip('The music file the game plays on this map, such as town.ogg.\n'
                              'Stored as text in the map; leave it empty for no music.')
        tile_row, map_row = QHBoxLayout(), QHBoxLayout()
        for row, a, b, unit in ((tile_row, self.tile_w, self.tile_h, 'px'), (map_row, self.width, self.height, 'tiles')):
            row.addWidget(a)
            row.addWidget(QLabel('x'))
            row.addWidget(b)
            row.addWidget(QLabel(unit))
            row.addStretch(1)
        form.addRow('Tileset', self.tileset)
        form.addRow('Tile size', tile_row)
        form.addRow('Map size', map_row)
        form.addRow('Music', self.music)
        if note:
            label = QLabel(note)
            label.setObjectName('hint')
            label.setWordWrap(True)
            form.addRow(label)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.resize(560, self.sizeHint().height())

    def result_properties(self) -> MapProperties:
        return MapProperties(self.width.value(), self.height.value(), self.tile_w.value(), self.tile_h.value(),
                             self.tileset.path(), self.music.text().strip())

    def map_name(self) -> str:
        return self.name.text().strip().strip('/').removesuffix('.json') if self.name is not None else ''

    def _accept(self) -> None:
        if self.name is not None:
            name = self.map_name()
            if not name or not re.fullmatch(r'[\w\- .]+(/[\w\- .]+)*', name) or '..' in name.split('/'):
                QMessageBox.warning(self, 'Name', 'Use letters, digits, spaces, "-", "_" and "." in the name '
                                                  '(and "/" for a subfolder).')
                return
            if self.folder is not None and (self.folder / f'{name}.json').exists():
                QMessageBox.warning(self, 'Name', f'There is already a map called {name}.')
                return
        props = self.result_properties()
        if props.width * props.height > MAX_CELLS:
            QMessageBox.warning(self, 'Map size', f'Maps are limited to {MAX_CELLS:,} cells.')
            return
        if props.tileset is not None:
            reader = QImageReader(str(props.tileset))
            if not props.tileset.is_file() or not reader.canRead():
                QMessageBox.warning(self, 'Tileset', f'Cannot read an image from:\n{props.tileset}')
                return
            size = reader.size()
            if size.width() < props.tile_width or size.height() < props.tile_height:
                QMessageBox.warning(self, 'Tileset', 'The tileset is smaller than one tile.')
                return
        old = self.original
        if (props.width < old.width or props.height < old.height) and not self.creating:
            if QMessageBox.question(self, 'Shrink map', 'Shrinking the map deletes the cells outside the new size. '
                                    'Objects keep their positions. Continue?') != QMessageBox.Yes:
                return
        if (props.tile_width, props.tile_height) != (old.tile_width, old.tile_height) and not self.creating:
            if QMessageBox.question(self, 'Tile size', 'Changing the tile size changes which image every tile id '
                                    'refers to. Continue?') != QMessageBox.Yes:
                return
        self.accept()


class CellSizeDialog(QDialog):
    """World > Grid Cell Size: how big one cell of the world grid is, in pixels (one screen of the game)."""

    def __init__(self, cell: tuple[int, int], map_sizes: dict[str, tuple[int, int]],
                 tile: tuple[int, int] = (16, 16), parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle('Grid Cell Size')
        self.tile = (max(1, tile[0]), max(1, tile[1]))
        form = QFormLayout(self)
        self.cell_w = _spin(1, MAX_CELL, cell[0])
        self.cell_h = _spin(1, MAX_CELL, cell[1])
        self.cell_w.setSingleStep(self.tile[0])
        self.cell_h.setSingleStep(self.tile[1])
        self.tiles = QLabel()
        self.tiles.setObjectName('hint')
        row = QHBoxLayout()
        for widget in (self.cell_w, QLabel('x'), self.cell_h, QLabel('px'), self.tiles):
            row.addWidget(widget)
        row.addStretch(1)
        form.addRow('Cell size', row)
        by_size: dict[tuple[int, int], list[str]] = {}
        for name, size in sorted(map_sizes.items(), key=lambda e: e[0].lower()):
            by_size.setdefault(size, []).append(name)
        if by_size:
            self.same_as = QComboBox()
            self.same_as.addItem('Pick a map size...', None)
            for size, names in sorted(by_size.items(), key=lambda e: -len(e[1])):
                shown = ', '.join(names[:3]) + (f' and {len(names) - 3} more' if len(names) > 3 else '')
                self.same_as.addItem(f'{size[0]} x {size[1]}  ({shown})', size)
            self.same_as.activated.connect(self._pick_size)
            form.addRow('Same as', self.same_as)
        note = QLabel('One cell is one screen of the game. Maps on the grid keep their column and row; '
                      'the game finds a map by its "col" and "row" in world.json.')
        note.setObjectName('hint')
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.cell_w.valueChanged.connect(self._show_tiles)
        self.cell_h.valueChanged.connect(self._show_tiles)
        self._show_tiles()
        self.resize(460, self.sizeHint().height())

    def _pick_size(self, index: int) -> None:
        size = self.same_as.itemData(index)
        if size:
            self.cell_w.setValue(size[0])
            self.cell_h.setValue(size[1])

    def _show_tiles(self) -> None:
        (tw, th), (w, h) = self.tile, self.cell()
        if w % tw or h % th:
            self.tiles.setText(f'not a whole number of {tw} x {th} px tiles')
        else:
            self.tiles.setText(f'= {w // tw} x {h // th} tiles')

    def cell(self) -> tuple[int, int]:
        return self.cell_w.value(), self.cell_h.value()


class CppExportDialog(QDialog):
    """Name each (tile, flags) pair used by Base + Collision, then generate the C++ level code."""

    def __init__(self, session, project_root: Path, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self.project_root = project_root
        self.setWindowTitle('Export C++ snippet')
        self.resize(980, 600)
        self.names = dict(session.doc.tile_names)
        self._loading = False
        self._auto_import()

        layout = QVBoxLayout(self)
        intro = QLabel('Exports the Base layer and Collision flags as a std::vector<Tile> built from the '
                       'constants in tile.hpp. The game loads the JSON map directly, so this export is optional.')
        intro.setObjectName('hint')
        intro.setWordWrap(True)
        layout.addWidget(intro)
        splitter = QSplitter()
        layout.addWidget(splitter, 1)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(['Tile', 'Flags', 'C++ name'])
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.itemChanged.connect(self._name_edited)
        lv.addWidget(self.table, 1)
        import_btn = QPushButton('Import names from tile.hpp...')
        import_btn.clicked.connect(self._import)
        lv.addWidget(import_btn, 0, Qt.AlignLeft)
        splitter.addWidget(left)

        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setFont(QFont('monospace', 9))
        self.output.setLineWrapMode(QPlainTextEdit.NoWrap)
        splitter.addWidget(self.output)
        splitter.setSizes([380, 600])

        buttons = QDialogButtonBox()
        self.copy_btn = buttons.addButton('Copy to clipboard', QDialogButtonBox.ActionRole)
        self.save_btn = buttons.addButton('Save snippet...', QDialogButtonBox.ActionRole)
        buttons.addButton(QDialogButtonBox.Close)
        self.copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.output.toPlainText()))
        self.save_btn.clicked.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._fill()

    def _auto_import(self) -> None:
        missing = [p for p in used_pairs(self.session.doc) if p not in self.names]
        header = self.project_root / 'src' / 'tile.hpp'
        if missing and header.is_file():
            found = parse_tile_names(header.read_text(encoding='utf-8'))
            self.names = {**found, **self.names}

    def _fill(self) -> None:
        self._loading = True
        pairs = used_pairs(self.session.doc)
        self.table.setRowCount(len(pairs))
        for row, (tile, flags) in enumerate(pairs):
            pm = self.session.tileset.scaled(tile, 24, 24)
            tile_item = QTableWidgetItem(QIcon(pm) if pm else QIcon(), str(tile))
            flags_item = QTableWidgetItem(describe(flags))
            for item in (tile_item, flags_item):
                item.setFlags(Qt.ItemIsEnabled)
            name_item = QTableWidgetItem(self.names.get((tile, flags), ''))
            name_item.setData(Qt.UserRole, (tile, flags))
            self.table.setItem(row, 0, tile_item)
            self.table.setItem(row, 1, flags_item)
            self.table.setItem(row, 2, name_item)
        self._loading = False
        self._generate()

    def _name_edited(self, item: QTableWidgetItem) -> None:
        if self._loading or item.column() != 2:
            return
        name = item.text().strip()
        key = item.data(Qt.UserRole)
        if name and not IDENTIFIER.fullmatch(name):
            QMessageBox.warning(self, 'C++ name', f'{name!r} is not a valid C++ identifier.')
            self._fill()
            return
        if name:
            self.names[key] = name
        else:
            self.names.pop(key, None)
        self._generate()

    def _import(self) -> None:
        start = str(self.project_root / 'src')
        path, _ = QFileDialog.getOpenFileName(self, 'Import tile names', start, 'C++ headers (*.hpp *.h);;All files (*)')
        if path:
            found = parse_tile_names(Path(path).read_text(encoding='utf-8'))
            if not found:
                QMessageBox.information(self, 'Import', 'No `Tile NAME{id, flags};` declarations found.')
                return
            self.names.update(found)
            self._fill()

    def _generate(self) -> None:
        missing = [p for p in used_pairs(self.session.doc) if p not in self.names]
        ok = not missing
        self.copy_btn.setEnabled(ok)
        self.save_btn.setEnabled(ok)
        if missing:
            lines = [f'// tile {t}, flags {describe(f)}' for t, f in missing[:30]]
            self.output.setPlainText('// Name every row on the left to generate the code.\n// Still missing:\n'
                                     + '\n'.join(lines) + ('\n// ...' if len(missing) > 30 else ''))
        else:
            name = self.session.tileset.path.name if self.session.tileset.path else 'tileset.gif'
            self.output.setPlainText(level_snippet(self.session.doc, self.names, name))

    def _save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, 'Save snippet', str(self.project_root), 'C++ (*.hpp *.txt);;All files (*)')
        if path:
            Path(path).write_text(self.output.toPlainText(), encoding='utf-8')

    def changed_names(self) -> dict | None:
        return self.names if self.names != self.session.doc.tile_names else None


SHORTCUTS = [
    ('Tools', [('S', 'Select / move objects'), ('B', 'Brush'), ('E', 'Eraser'), ('F', 'Bucket fill'),
               ('R', 'Rectangle (fill, or draw a zone on Objects)'), ('P', 'Point (Objects)'),
               ('K', 'Monster spawn: a 💀 point exactly where you click (Objects), or flag cells (Collision)'),
               ('D', 'Door: drag over a doorway, then click where its door back goes. Click a door to change it'),
               ('I', 'Picker'), ('Right-click', 'Pick the tile / flags under the cursor')]),
    ('View', [('Ctrl + wheel', 'Zoom at the cursor'), ('Ctrl + = / Ctrl + -', 'Zoom in / out'), ('Ctrl + 0', 'Zoom to fit'),
              ('Middle drag, Space + drag', 'Pan'), ('Shift + wheel', 'Scroll sideways'), ('G', 'Grid'),
              ('M', 'Animation markers'), ('H', 'Highlight the active layer'), ('L', 'Door links and entrances'),
              ('N', 'The edges of the maps next to this one in the World'),
              ('Click a neighbouring map', 'Pick the tile on top there and select its layer here'),
              ('Double-click a neighbouring map', 'Open it at that cell')]),
    ('Objects', [('Double-click', 'Door: change where it leads. Entrance marker: go to the door that leads here. '
                                  'Other objects: edit properties'),
                 ('Arrows', 'Nudge 1 px (Shift: a whole tile)'), ('Shift while dragging', 'Invert snapping'),
                 ('Delete', 'Delete the selected object (a door takes its door back with it)'),
                 ('Esc', 'Cancel a drag / deselect')]),
    ('Maps and tabs', [('Ctrl + N', 'New map in the project'), ('Ctrl + O', 'Open a map'),
                       ('Ctrl + S / Ctrl + Alt + S', 'Save / save every open map'), ('Ctrl + W', 'Close the tab'),
                       ('Ctrl + Tab / Ctrl + Shift + Tab', 'Next / previous tab'), ('Ctrl + Shift + W', 'World tab'),
                       ('Ctrl + Z / Ctrl + Shift + Z', 'Undo / redo (in the tab on screen)')]),
    ('Copying cells', [('S, then drag on a tile layer', 'Select cells'), ('Ctrl + A', 'Select every cell'),
                       ('Ctrl + C', 'Copy the selected cells of every visible tile layer and Collision'),
                       ('Ctrl + V, then click', 'Paste them, on this map or another one (each click pastes again)'),
                       ('Esc', 'Stop pasting / select no cells')]),
    ('Map', [('A', 'Edit the animation of the selected tile'), ('Ctrl + Shift + N', 'New tile layer'),
             ('Ctrl + 1 / 4 / 2 / 3', 'Select the Base / Detail / Objects / Collision layer')]),
    ('Tileset panel', [('Drag', 'Select several tiles (a stamp to paint with)'),
                       ('Right-click a tile', 'Its collision (Solid, Water, ...) and animation, for every map that uses '
                                              'the tileset. On a selected tile: every selected tile')]),
    ('World tab', [('Drag a map', 'Move it to another cell of the grid'),
                   ('Shift while dragging', 'Place it anywhere (snaps to tiles and to other maps\' edges)'),
                   ('Double-click a map', 'Open it'), ('Double-click an empty cell', 'New map in that cell'),
                   ('Delete', 'Delete the selected map (its file goes to the trash; Ctrl+Z brings it back)'),
                   ('Right-click', 'New map here, delete a map, grid cell size, snap all maps to the grid'),
                   ('Wheel', 'Scroll up / down (tilt the wheel: left / right)'),
                   ('Shift + wheel', 'Scroll sideways'), ('Ctrl + wheel', 'Zoom at the cursor'),
                   ('Drag empty space', 'Pan')]),
]


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle('Keyboard shortcuts')
        layout = QVBoxLayout(self)
        html = []
        for section, rows in SHORTCUTS:
            html.append(f'<h3 style="margin-bottom:2px">{section}</h3><table cellspacing="3">')
            html += [f'<tr><td style="padding-right:18px"><b>{k}</b></td><td>{v}</td></tr>' for k, v in rows]
            html.append('</table>')
        label = QLabel(''.join(html))
        label.setTextFormat(Qt.RichText)
        layout.addWidget(label)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
