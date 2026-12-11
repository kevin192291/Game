"""Door dialog: choose the map a door leads to, then click where its door back goes.

Left: the map list (every map in the project, this map, or Browse), facing, door name, and any
problems. Right: a preview of the chosen map.

Two-way doors (the default): click where the door back goes on the other map. The door back
is added there (same size as this door), leading back here, and each door puts the player just
in front of the other. Clicking an existing door that leads back here uses that door as the door
back. Right-click a cell to choose the arrival cell yourself. Arrow keys move the door back.

One-way doors: click where the player appears. The door gets "one_way": true, so Check Doors
doesn't ask for a door back.

If the chosen map already has a door leading back here that isn't paired yet, it is used as
the door back: for the usual two-way doorway you only drag the door and click OK.

DoorCheckDialog lists the problems of every door in the map (Map > Check Doors).
"""
from __future__ import annotations

import math
from pathlib import Path

from dataclasses import dataclass

from PyQt5.QtCore import QRect, QRectF, QSettings, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                             QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QScrollArea,
                             QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..model import MapDocument, MapFormatError, MapObject
from ..model.doors import (FACINGS, THIS_MAP, DoorLink, Issue, arrival_issues, back_zone_issues, cell_in_zone,
                           describe, doors, facing_away_from_door, fit_zone, is_door, link_of, map_name, map_path,
                           outside_maps_dir, pair_links, partner_of, return_doors, unique_door_name, zone_cells,
                           zone_size)
from ..model.flags import primary_flag
from . import theme
from .icons import icon
from .map_canvas import ZOOM_LEVELS, _checker_brush, draw_arrival
from .tileset_image import TilesetImage

FACING_LABELS = {'keep': 'Keep walking direction', 'up': '↑  Up', 'down': '↓  Down', 'left': '←  Left',
                 'right': '→  Right'}
RATING_COLORS = {'ok': '#ffffff', 'warning': '#ffb74d', 'error': '#ff5252'}
MAX_RETURN_SCAN = 60     # maps read when looking for a door that leads back here
MAX_PREVIEW_ZOOM = 4


@dataclass
class DoorBack:
    """What the dialog decided about the door back (two-way doors)."""
    zone: tuple[int, int, int, int]   # pixels, on the target map
    link: DoorLink                    # where it leads (back here)
    existing: MapObject | None        # a door on the target map that becomes the door back, or None to add one
    name: str


def rating(issues: list[Issue]) -> str:
    if any(i.is_error for i in issues):
        return 'error'
    return 'warning' if issues else 'ok'


def issues_html(issues: list[Issue]) -> str:
    rows = []
    for issue in sorted(issues, key=lambda i: not i.is_error):
        color, mark = ('#ff5252', '✖') if issue.is_error else ('#ffb74d', '⚠')
        rows.append(f'<span style="color:{color}">{mark} {issue.text}</span>')
    return '<br>'.join(rows)


class MapPreview(QWidget):
    """A read-only view of a map that reports clicked cells."""
    cellClicked = pyqtSignal(int, int)
    cellRightClicked = pyqtSignal(int, int)
    nudged = pyqtSignal(int, int)        # arrow key: (dx, dy)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.doc: MapDocument | None = None
        self.tileset: TilesetImage | None = None
        self.zoom = 2.0
        self.arrival: tuple[int, int] | None = None
        self.facing = 'keep'
        self.source_zone: tuple[int, int, int, int] | None = None   # the door itself, when it's on this map
        self.back_zone: tuple[int, int, int, int] | None = None     # where the door back goes
        self.hidden: MapObject | None = None     # an object drawn elsewhere (a door back being moved)
        self.hover_cells = (1, 1)                # size of the hover outline, in cells
        self.hover: tuple[int, int] | None = None
        self.show_collision = True
        self.rate = lambda x, y: 'ok'
        self._checker = _checker_brush()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent)

    @property
    def cw(self) -> int:
        return max(1, round(self.doc.tile_width * self.zoom)) if self.doc else 1

    @property
    def ch(self) -> int:
        return max(1, round(self.doc.tile_height * self.zoom)) if self.doc else 1

    def set_map(self, doc: MapDocument, tileset: TilesetImage | None) -> None:
        self.doc, self.tileset, self.hover = doc, tileset, None
        self._resize()

    def set_zoom(self, zoom: float) -> None:
        self.zoom = zoom
        self._resize()

    def _resize(self) -> None:
        if self.doc is not None:
            self.setFixedSize(self.doc.width * self.cw, self.doc.height * self.ch)
        self.update()

    def cell_rect(self, x: int, y: int, w: int = 1, h: int = 1) -> QRect:
        return QRect(x * self.cw, y * self.ch, w * self.cw, h * self.ch)

    def pixel_rect(self, x: float, y: float, w: float, h: float) -> QRectF:
        sx, sy = self.cw / self.doc.tile_width, self.ch / self.doc.tile_height
        return QRectF(x * sx, y * sy, w * sx, h * sy)

    def cell_at(self, pos) -> tuple[int, int] | None:
        if self.doc is None:
            return None
        x, y = math.floor(pos.x() / self.cw), math.floor(pos.y() / self.ch)
        return (x, y) if self.doc.in_bounds(x, y) else None

    # --- input --------------------------------------------------------------------------------
    def mouseMoveEvent(self, ev) -> None:
        cell = self.cell_at(ev.pos())
        if cell != self.hover:
            self.hover = cell
            self.update()

    def leaveEvent(self, ev) -> None:
        self.hover = None
        self.update()

    def mousePressEvent(self, ev) -> None:
        self.setFocus()
        cell = self.cell_at(ev.pos())
        if cell is None:
            return
        if ev.button() == Qt.LeftButton:
            self.cellClicked.emit(*cell)
        elif ev.button() == Qt.RightButton:
            self.cellRightClicked.emit(*cell)

    def keyPressEvent(self, ev) -> None:
        step = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}.get(ev.key())
        if step and self.doc is not None:
            self.nudged.emit(*step)
            return
        super().keyPressEvent(ev)

    def wheelEvent(self, ev) -> None:
        if not ev.modifiers() & Qt.ControlModifier:
            ev.ignore()
            return
        if ev.angleDelta().y() > 0:
            bigger = [z for z in ZOOM_LEVELS if z > self.zoom + 1e-6]
            self.set_zoom(bigger[0] if bigger else self.zoom)
        else:
            smaller = [z for z in ZOOM_LEVELS if z < self.zoom - 1e-6]
            self.set_zoom(smaller[-1] if smaller else self.zoom)
        ev.accept()

    # --- painting -----------------------------------------------------------------------------
    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        clip = ev.rect()
        p.fillRect(clip, self._checker)
        doc = self.doc
        if doc is None:
            return
        cw, ch, ts = self.cw, self.ch, self.tileset
        x0, y0 = max(0, clip.left() // cw), max(0, clip.top() // ch)
        x1, y1 = min(doc.width - 1, clip.right() // cw), min(doc.height - 1, clip.bottom() // ch)

        # Every tile layer, like the game draws it (the editor's hide/show doesn't matter here).
        if ts is not None and ts.ok:
            for layer in doc.tile_layers():
                data = layer.data
                for y in range(y0, y1 + 1):
                    for x in range(x0, x1 + 1):
                        tile = data[y * doc.width + x]
                        pm = ts.scaled(tile, cw, ch) if tile >= 0 else None
                        if pm is not None:
                            p.drawPixmap(x * cw, y * ch, pm)

        font = QFont(self.font())
        font.setPixelSize(10)
        p.setFont(font)
        for obj in doc.objects.objects:
            if obj is self.hidden:
                continue
            rect = self.pixel_rect(obj.x, obj.y, obj.width, obj.height)
            if obj.tile is not None:
                pm = ts.scaled(obj.tile, max(1, round(rect.width())), max(1, round(rect.height()))) if ts else None
                if pm is not None:
                    p.drawPixmap(rect.topLeft().toPoint(), pm)
            elif obj.shape == 'rect':
                color = theme.object_color(obj.type)
                fill = QColor(color)
                fill.setAlpha(70)
                p.fillRect(rect, fill)
                p.setPen(QPen(color, 1.5))
                p.setBrush(Qt.NoBrush)
                p.drawRect(rect.adjusted(0.75, 0.75, -0.75, -0.75))
                if obj.name and rect.width() >= 30:
                    p.setPen(color.lighter(140))
                    p.drawText(rect.adjusted(3, 1, 0, 0), Qt.AlignLeft | Qt.AlignTop | Qt.TextDontClip, obj.name)
            else:
                p.setPen(QPen(QColor('white'), 1))
                p.setBrush(theme.object_color(obj.type))
                p.drawEllipse(self.pixel_rect(obj.x, obj.y, 0, 0).center(), 4, 4)

        if self.show_collision:
            for y in range(y0, y1 + 1):
                for x in range(x0, x1 + 1):
                    value = doc.collision.data[y * doc.width + x]
                    if value:
                        flag = primary_flag(value)
                        color = QColor(flag.color if flag else '#ffffff')
                        color.setAlpha(85)
                        p.fillRect(QRect(x * cw, y * ch, cw, ch), color)

        if min(cw, ch) >= 8:
            p.setPen(QPen(theme.GRID, 1))
            for x in range(x0, x1 + 2):
                p.drawLine(x * cw, y0 * ch, x * cw, (y1 + 1) * ch)
            for y in range(y0, y1 + 2):
                p.drawLine(x0 * cw, y * ch, (x1 + 1) * cw, y * ch)

        if self.source_zone is not None:
            rect = self.pixel_rect(*self.source_zone)
            color = QColor(theme.DOOR_SOURCE)
            fill = QColor(color)
            fill.setAlpha(80)
            p.fillRect(rect, fill)
            p.setPen(QPen(color, 2, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(rect.adjusted(1, 1, -1, -1))
            p.setPen(QColor('white'))
            p.drawText(rect.adjusted(3, 1, 0, 0), Qt.AlignLeft | Qt.AlignTop | Qt.TextDontClip, 'this door')

        if self.back_zone is not None:
            rect = self.pixel_rect(*self.back_zone)
            color = QColor(theme.ACCENT)
            fill = QColor(color)
            fill.setAlpha(90)
            p.fillRect(rect, fill)
            p.setPen(QPen(color, 2, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(rect.adjusted(1, 1, -1, -1))
            p.setPen(QColor('white'))
            p.drawText(rect.adjusted(3, 1, 0, 0), Qt.AlignLeft | Qt.AlignTop | Qt.TextDontClip, 'door back')

        if self.hover is not None and self.hover != self.arrival:
            p.setPen(QPen(QColor(RATING_COLORS[self.rate(*self.hover)]), 2))
            p.setBrush(Qt.NoBrush)
            w, h = self.hover_cells
            x, y = min(self.hover[0], doc.width - w), min(self.hover[1], doc.height - h)
            p.drawRect(QRectF(self.cell_rect(max(0, x), max(0, y), w, h)).adjusted(1, 1, -1, -1))
        if self.arrival is not None and doc.in_bounds(*self.arrival):
            draw_arrival(p, QRectF(self.cell_rect(*self.arrival)), self.facing)


class DoorDialog(QDialog):
    """Modal. After exec_() returns Accepted, read result_link(), result_back() and door_name().

    workspace: reads other maps (with the unsaved edits of open tabs) and knows map names.
    old_partner: (map, object) of the door back the door had when the dialog opened, or None."""

    def __init__(self, session, workspace, maps_dir: Path, zone: tuple[int, int, int, int],
                 door: MapObject | None = None, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self.workspace = workspace
        self.maps_dir = Path(maps_dir).resolve()
        self.zone = tuple(zone)
        self.door = door
        self.link = link_of(door) if door is not None else None
        self.this_path = session.path.resolve() if session.path else None
        self.this_name = map_name(self.this_path, self.maps_dir) if self.this_path else None
        self.target: MapDocument | None = None
        self.target_name: str | None = None     # THIS_MAP or a map name
        self.target_path: Path | None = None
        self.arrival: tuple[int, int] | None = None
        self.facing = 'keep'
        self.back_zone: tuple[int, int, int, int] | None = None
        self.back_door: MapObject | None = None
        self.back_link: DoorLink | None = None
        self._facing_manual = False
        self._arrival_manual = False
        self._name_manual = bool(door is not None and door.name)
        self._suggestion = ''
        self._last_index = 0
        self._fitted = False
        self.old_partner = None
        if door is not None and self.link is not None:
            found = workspace.resolve(session.tab, session.doc, door, self.link)
            if found is not None and found.partner is not None:
                self.old_partner = (found.target, found.partner)
        self._zone_issues = self._check_zone()

        self.setWindowTitle('Edit Door' if door is not None and is_door(door) else 'New Door')
        self.setWindowIcon(icon('door'))
        self.resize(1120, 720)
        self._build()
        self._fill_maps()
        self._select_initial()

    # --- construction -----------------------------------------------------------------------------
    def _build(self) -> None:
        outer = QHBoxLayout(self)
        left = QWidget()
        left.setFixedWidth(340)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 8, 0)
        heading = QLabel('Where does this door lead?')
        heading.setObjectName('heading')
        lv.addWidget(heading)

        lv.addWidget(QLabel('<b>1.</b> Pick the map'))
        self.map_box = QComboBox()
        self.map_box.setMaxVisibleItems(20)
        lv.addWidget(self.map_box)
        self.map_info = QLabel()
        self.map_info.setObjectName('hint')
        self.map_info.setWordWrap(True)
        lv.addWidget(self.map_info)
        lv.addSpacing(8)

        self.two_way_check = QCheckBox('Two-way: add a door back')
        self.two_way_check.setToolTip('The door back leads here, and each door puts the player just in front of '
                                      'the other.\nTurn it off for one-way exits (a hole, a slide, a teleporter).')
        two_way = True
        if self.link is not None:
            two_way = not self.link.one_way
        else:
            two_way = str(QSettings('ClassClass', 'MapEditor').value('two_way_doors', 'true')).lower() == 'true'
        self.two_way_check.setChecked(two_way)
        lv.addWidget(self.two_way_check)
        self.step_label = QLabel()
        lv.addWidget(self.step_label)
        self.arrival_label = QLabel()
        self.arrival_label.setWordWrap(True)
        lv.addWidget(self.arrival_label)
        self.suggestion_label = QLabel()
        self.suggestion_label.setObjectName('hint')
        self.suggestion_label.setWordWrap(True)
        lv.addWidget(self.suggestion_label)
        lv.addSpacing(8)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.facing_box = QComboBox()
        for facing in FACINGS:
            self.facing_box.addItem(FACING_LABELS[facing], facing)
        self.facing_box.setToolTip('Which way the player faces after arriving.\n"Keep" uses the direction they walked in.')
        form.addRow('Facing', self.facing_box)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText('door name')
        form.addRow('Door name', self.name_edit)
        lv.addLayout(form)
        lv.addSpacing(6)

        self.issues_label = QLabel()
        self.issues_label.setWordWrap(True)
        self.issues_label.setTextFormat(Qt.RichText)
        lv.addWidget(self.issues_label)
        lv.addStretch(1)
        self.collision_check = QCheckBox('Show collision on the map')
        self.collision_check.setChecked(True)
        lv.addWidget(self.collision_check)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok_button = self.buttons.button(QDialogButtonBox.Ok)
        self.ok_button.setText('Save Door' if self.door is not None and is_door(self.door) else 'Create Door')
        lv.addWidget(self.buttons)
        outer.addWidget(left)

        right = QVBoxLayout()
        self.hint = QLabel()
        self.hint.setObjectName('hint')
        self.hint.setWordWrap(True)
        right.addWidget(self.hint)
        self.stack = QStackedWidget()
        self.scroll = QScrollArea()
        self.scroll.setAlignment(Qt.AlignCenter)
        self.scroll.setStyleSheet(f'QScrollArea {{ background: {theme.CANVAS_BG}; }}')
        self.preview = MapPreview()
        self.preview.rate = lambda x, y: rating(self._issues_at(x, y))
        self.scroll.setWidget(self.preview)
        self.stack.addWidget(self.scroll)
        self.message = QLabel()
        self.message.setAlignment(Qt.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f'background: {theme.CANVAS_BG}; color: #aeb3bb; padding: 40px; font-size: 11pt;')
        self.stack.addWidget(self.message)
        right.addWidget(self.stack, 1)
        outer.addLayout(right, 1)

        self.map_box.currentIndexChanged.connect(self._on_map_chosen)
        self.preview.cellClicked.connect(self.click_cell)
        self.preview.cellRightClicked.connect(self.set_arrival)
        self.preview.nudged.connect(self._nudge)
        self.two_way_check.toggled.connect(self._on_two_way_toggled)
        self.facing_box.activated.connect(self._on_facing_chosen)
        self.name_edit.textEdited.connect(lambda _: setattr(self, '_name_manual', True))
        self.collision_check.toggled.connect(self._toggle_collision)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    @property
    def two_way(self) -> bool:
        return self.two_way_check.isChecked()

    def _fill_maps(self) -> None:
        box = self.map_box
        box.blockSignals(True)
        box.addItem('Choose a map...', None)
        box.addItem(icon('map'), f'This map ({self.this_name})' if self.this_name else 'This map (not saved yet)',
                    ('this', THIS_MAP, self.this_path))
        for name, path in self._maps():
            if path != self.this_path:
                box.addItem(name, ('map', name, path))
        link = self.link
        if link is not None and not link.same_map and link.map != self.this_name and self._index_of(link.map) < 0:
            path = map_path(link.map, self.maps_dir)
            if path.is_file():
                box.addItem(link.map, ('map', link.map, path))
            else:
                box.addItem(f'{link.map}  (missing)', ('missing', link.map, path))
        box.insertSeparator(box.count())
        box.addItem(icon('open'), 'Browse for a map file...', ('browse', None, None))
        box.blockSignals(False)

    def _maps(self) -> list[tuple[str, Path]]:
        """Maps to offer: the project's (if this map is in the project), or those in this map's folder."""
        if self.workspace.folder is not None and self.maps_dir == self.workspace.folder:
            return self.workspace.maps()
        from ..model.doors import find_maps
        return find_maps(self.maps_dir)

    def _index_of(self, name: str) -> int:
        for i in range(self.map_box.count()):
            data = self.map_box.itemData(i)
            if data and data[0] in ('map', 'missing') and data[1] == name:
                return i
        return -1

    def _select_initial(self) -> None:
        link, index = self.link, 0
        if link is not None:
            index = 1 if link.same_map or link.map == self.this_name else self._index_of(link.map)
        elif self.this_name:
            # A map with a door that leads back here (and isn't paired yet) is the likeliest destination.
            for i in range(2, min(self.map_box.count(), 2 + MAX_RETURN_SCAN)):
                data = self.map_box.itemData(i)
                if data and data[0] == 'map':
                    loaded = self._load(data[2])
                    if isinstance(loaded, MapDocument) and self._free_return_doors(loaded, data[2]):
                        index = i
                        break
        if self.map_box.currentIndex() == index:
            self._on_map_chosen(index)
        else:
            self.map_box.setCurrentIndex(index)

    # --- loading ----------------------------------------------------------------------------------
    def _load(self, path: Path) -> MapDocument | str:
        """The map at `path`, with unsaved edits if it's open in a tab. A string says why it can't be read."""
        try:
            return self.workspace.load(path)
        except (OSError, MapFormatError) as e:
            return str(e)

    def _free_return_doors(self, target: MapDocument, path: Path) -> list[MapObject]:
        """Doors on `target` (the map at `path`) that lead back here and aren't paired with another door here yet."""
        here, there = self.session.doc, map_name(path, self.maps_dir)
        out = []
        for back in return_doors(target, self.this_name):
            partner = partner_of(target, back, here, there)
            if partner is None or partner is self.door:
                out.append(back)
        return out

    # --- choosing ---------------------------------------------------------------------------------
    def _on_map_chosen(self, index: int) -> None:
        data = self.map_box.itemData(index)
        if data is not None and data[0] == 'browse':
            self._browse()
            return
        self._last_index = index
        self.target, self.target_name, self.target_path = None, None, None
        self.arrival, self.back_zone, self.back_door, self.back_link = None, None, None, None
        self._suggestion, self._facing_manual, self._arrival_manual = '', False, False
        tileset = None
        info = ''
        if data is None:
            self._show_message('Pick the map this door leads to from the list on the left.')
        elif data[0] == 'missing':
            self._show_message(f"The map '{data[1]}' this door led to is gone:\n{data[2]}\n\n"
                               'It may have been renamed or deleted. Pick the map the door should lead to.')
        elif data[0] == 'this':
            self.target, self.target_name, self.target_path = self.session.doc, THIS_MAP, self.this_path
            tileset = self.session.tileset
            info = 'A warp within this map (stairs, teleporters). The game doesn\'t need to load another map.'
        else:
            loaded = self._load(data[2])
            if isinstance(loaded, str):
                self._show_message(f"Can't open {data[2].name}:\n\n{loaded}")
            else:
                self.target, self.target_name, self.target_path = loaded, data[1], data[2]
                tileset = self.workspace.tileset_for(loaded)
                info = f'{data[2].name}  ·  {loaded.width} x {loaded.height} tiles of {loaded.tile_width} x {loaded.tile_height} px'
                if not tileset.ok:
                    info += f'<br><span style="color:#ffb74d">Its tileset can\'t be shown ({tileset.error}).</span>'
                if outside_maps_dir(data[1]):
                    info += ('<br><span style="color:#ffb74d">This map is outside the maps folder, so the game '
                             'won\'t find it there.</span>')
        self.map_info.setText(info)
        if self.target is not None:
            self._default_spot()
            self.preview.source_zone = self.zone if self.target_name == THIS_MAP else None
            self.preview.set_map(self.target, tileset)
            self.stack.setCurrentIndex(0)
            self._fit()
        if not self._name_manual and self.target is not None:
            self.name_edit.setText(unique_door_name(self.session.doc, self.target_name, exclude=self.door))
        self._update()

    def _show_message(self, text: str) -> None:
        self.message.setText(text)
        self.stack.setCurrentIndex(1)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, 'Choose the map this door leads to', str(self.maps_dir),
                                              'Maps (*.json);;All files (*)')
        box = self.map_box
        if not path:
            box.blockSignals(True)
            box.setCurrentIndex(self._last_index)
            box.blockSignals(False)
            return
        path = Path(path).resolve()
        index = 1 if path == self.this_path else -1
        if index < 0:
            for i in range(box.count()):
                data = box.itemData(i)
                if data and data[0] == 'map' and data[2] == path:
                    index = i
        if index < 0:
            name = map_name(path, self.maps_dir)
            index = box.count() - 2   # above the separator and "Browse"
            box.blockSignals(True)
            box.insertItem(index, name, ('map', name, path))
            box.blockSignals(False)
        box.setCurrentIndex(index)

    def _same_target_as_link(self) -> bool:
        link = self.link
        return link is not None and (self.target_name == link.map or
                                     (self.target_name == THIS_MAP and link.map == self.this_name) or
                                     (link.same_map and self.target_name == THIS_MAP))

    def _default_spot(self) -> None:
        """Start from the door's current setup, or from an obvious door back."""
        if self._same_target_as_link():
            link = self.link
            self.arrival, self.facing = (link.x, link.y), link.facing
            self._arrival_manual = self._facing_manual = True    # nothing moves unless the user changes something
            if self.old_partner is not None and self.old_partner[1] in doors(self.target):
                back = self.old_partner[1]
                self.back_door, self.back_zone = back, (back.x, back.y, back.width, back.height)
            elif self.two_way and self.target.in_bounds(link.x, link.y):
                # No door back yet (an older or one-way door): suggest one where the player arrives now.
                w, h = zone_size(self.session.doc, self.zone)
                self.back_zone = fit_zone(self.target, link.x, link.y, w, h)
                self._arrival_manual = self._facing_manual = False
                self._suggestion = ('Suggested a door back where the player used to arrive; they now arrive in '
                                    'front of it. Click to move it.')
            self._recompute()
            return
        self.facing = 'keep'
        if self.target_name and self.target_name != THIS_MAP:
            free = self._free_return_doors(self.target, self.target_path)
            if free:
                back = free[0]
                if self.two_way:
                    self.back_door, self.back_zone = back, (back.x, back.y, back.width, back.height)
                    name = f"'{back.name}'" if back.name else 'a door'
                    self._suggestion = f'Using {name}, which already leads back here, as the door back. Click to change it.'
                    self._recompute()
                else:
                    from ..model.doors import in_front_of
                    spot = in_front_of(self.target, back)
                    if spot is not None:
                        self.arrival, self.facing = (spot[0], spot[1]), spot[2]
                        name = f"'{back.name}'" if back.name else 'the door'
                        self._suggestion = f'Placed in front of {name}, which leads back here. Click to change it.'

    def click_cell(self, x: int, y: int) -> None:
        """Left click: the door back goes here (two-way), or the player arrives here (one-way)."""
        if self.target is None or not self.target.in_bounds(x, y):
            return
        if not self.two_way:
            self.set_arrival(x, y)
            return
        existing = next((d for d in doors(self.target) if cell_in_zone(self.target, x, y, d)
                         and d is not self.door and self._can_be_door_back(d)), None)
        if existing is not None:
            self.back_door, self.back_zone = existing, (existing.x, existing.y, existing.width, existing.height)
        else:
            w, h = zone_size(self.session.doc, self.zone)
            if self.back_door is not None and self.back_door is not self._old_partner_object():
                self.back_door = None   # a door clicked before isn't the door back any more
            self.back_zone = fit_zone(self.target, x, y, w, h)
        self._suggestion = ''
        self._arrival_manual = False
        self._recompute()
        self._update()

    def _old_partner_object(self) -> MapObject | None:
        return self.old_partner[1] if self.old_partner is not None and self._same_target_as_link() else None

    def _can_be_door_back(self, other: MapObject) -> bool:
        """A door the user clicked can become the door back if it leads here, or nowhere yet."""
        link = link_of(other)
        if link is None:
            return True
        if self.target_name == THIS_MAP:
            return link.same_map or link.map == self.this_name
        return self.this_name is not None and link.map == self.this_name

    def set_arrival(self, x: int, y: int) -> None:
        """Where the player appears. In two-way mode this overrides the cell in front of the door back."""
        if self.target is None or not self.target.in_bounds(x, y):
            return
        self.arrival = (x, y)
        self._suggestion = ''
        self._arrival_manual = self.two_way
        if not self._facing_manual:
            self.facing = facing_away_from_door(self.target, x, y)
        self._recompute()
        self._update()

    def _nudge(self, dx: int, dy: int) -> None:
        if self.target is None:
            return
        if self.two_way and self.back_zone is not None:
            left, top, _, _ = zone_cells(self.target, self.back_zone)
            w, h = zone_size(self.target, self.back_zone)
            self.back_zone = fit_zone(self.target, left + dx, top + dy, w, h)
            self._arrival_manual = False
            self._recompute()
            self._update()
        elif not self.two_way and self.arrival is not None:
            x, y = self.arrival[0] + dx, self.arrival[1] + dy
            if self.target.in_bounds(x, y):
                self.set_arrival(x, y)

    def _on_two_way_toggled(self, on: bool) -> None:
        QSettings('ClassClass', 'MapEditor').setValue('two_way_doors', on)
        if on and self.back_zone is None and self.arrival is not None and self.target is not None:
            w, h = zone_size(self.session.doc, self.zone)
            self.back_zone = fit_zone(self.target, *self.arrival, w, h)
            self._arrival_manual = False
        self._recompute()
        self._update()

    def _on_facing_chosen(self, index: int) -> None:
        self.facing = self.facing_box.itemData(index)
        self._facing_manual = True
        self._update()

    def _toggle_collision(self, on: bool) -> None:
        self.preview.show_collision = on
        self.preview.update()

    def _recompute(self) -> None:
        """Work out both arrivals from where the two doors are."""
        self.back_link = None
        if not self.two_way or self.target is None or self.back_zone is None:
            return
        there = None if self.target_name == THIS_MAP else self.target_name
        out, back = pair_links(self.session.doc, self.zone, self.this_name, self.target, self.back_zone, there,
                               door=self.door, back_door=self.back_door)
        self.back_link = back
        if not self._arrival_manual:
            self.arrival = (out.x, out.y)
            if not self._facing_manual:
                self.facing = out.facing

    # --- checks -------------------------------------------------------------------------------------
    def _check_zone(self) -> list[Issue]:
        doc = self.session.doc
        left, top, right, bottom = zone_cells(doc, self.zone)
        issues = []
        for other in doors(doc):
            if other is self.door:
                continue
            ol, ot, orr, ob = zone_cells(doc, other)
            if ol <= right and left <= orr and ot <= bottom and top <= ob:
                name = f"'{other.name}'" if other.name else 'another door'
                issues.append(Issue('warning', f'This door overlaps {name}. The player would hit both.'))
        return issues

    def _issues_at(self, x: int, y: int) -> list[Issue]:
        """For the hover outline: what clicking (x, y) would give."""
        if self.target is None:
            return []
        same = self.target_name == THIS_MAP
        if self.two_way:
            w, h = zone_size(self.session.doc, self.zone)
            zone = fit_zone(self.target, x, y, w, h)
            existing = next((d for d in doors(self.target) if cell_in_zone(self.target, x, y, d)
                             and d is not self.door and self._can_be_door_back(d)), None)
            if existing is not None:
                return []
            return back_zone_issues(self.target, zone, same_map=same, zone=self.zone, door=self.door,
                                    back_door=self._old_partner_object())
        return arrival_issues(self.target, x, y, same_map=same, source_zone=self.zone, door=self.door)

    def issues(self) -> list[Issue]:
        """Everything wrong with the door as currently set up."""
        out = list(self._zone_issues)
        same = self.target_name == THIS_MAP
        if self.two_way and self.target is not None:
            if self.this_name is None and not same:
                out.append(Issue('error', 'Save this map first: the door back needs its name to lead back here.'))
            if self.back_zone is not None:
                out += back_zone_issues(self.target, self.back_zone, same_map=same, zone=self.zone, door=self.door,
                                        back_door=self.back_door)
        if self.arrival is not None:
            out += self._arrival_issues(self.target, *self.arrival, same, self.zone, self.door)
        if self.back_link is not None:
            here = self.session.doc
            for issue in arrival_issues(here, self.back_link.x, self.back_link.y, same_map=same,
                                        source_zone=self.back_zone if same else None, door=self.back_door):
                out.append(Issue(issue.level, 'Coming back: ' + issue.text[0].lower() + issue.text[1:]))
        return out

    def _arrival_issues(self, target, x, y, same, zone, door) -> list[Issue]:
        moving = (self.back_door,) if self.two_way and self.back_door is not None else ()
        issues = arrival_issues(target, x, y, same_map=same, source_zone=zone, door=door, ignore=moving)
        if self.two_way and self.back_zone is not None and cell_in_zone(target, x, y, self.back_zone):
            issues.append(Issue('warning', 'The player lands on the door back. The game must only fire a door when '
                                           'the player walks into it, or they will bounce straight back.'))
        return issues

    # --- state --------------------------------------------------------------------------------------
    def _update(self) -> None:
        two_way = self.two_way
        self.facing_box.setCurrentIndex(FACINGS.index(self.facing))
        self.preview.arrival, self.preview.facing = self.arrival, self.facing
        self.preview.back_zone = self.back_zone if two_way else None
        self.preview.hidden = self.back_door if two_way and self.back_door is not None and self.back_zone != (
            self.back_door.x, self.back_door.y, self.back_door.width, self.back_door.height) else None
        self.preview.hover_cells = zone_size(self.session.doc, self.zone) if two_way else (1, 1)
        self.preview.update()
        self.suggestion_label.setText(self._suggestion)
        self.suggestion_label.setVisible(bool(self._suggestion))
        if two_way:
            self.step_label.setText('<b>2.</b> Click where the door back goes')
            self.hint.setText('Click where the door back goes (click a door that leads here to use it). The player '
                              'arrives in front of it. Right-click: choose the arrival cell yourself. Arrows move '
                              'the door back, Ctrl + wheel zooms. Red cells are solid.')
        else:
            self.step_label.setText('<b>2.</b> Click where the player appears')
            self.hint.setText('Click a cell to put the player there. Arrow keys move it, Ctrl + wheel zooms. '
                              'Red cells are solid.')
        issues = self.issues()
        if self.target is None:
            self.arrival_label.setText('<i>Pick a map first.</i>')
        elif two_way and self.back_zone is None:
            self.arrival_label.setText('<span style="color:#ffd54f">Not chosen yet: click on the map.</span>')
        elif not two_way and self.arrival is None:
            self.arrival_label.setText('<span style="color:#ffd54f">Not chosen yet: click a cell on the map.</span>')
        elif two_way:
            left, top, _, _ = zone_cells(self.target, self.back_zone)
            what = f"'{self.back_door.name}'" if self.back_door is not None and self.back_door.name else 'Door back'
            self.arrival_label.setText(f'{what} at cell <b>{left}, {top}</b>; the player arrives at '
                                       f'<b>{self.arrival[0]}, {self.arrival[1]}</b>')
        else:
            self.arrival_label.setText(f'Cell <b>{self.arrival[0]}, {self.arrival[1]}</b>')
        text = issues_html(issues)
        if self.ready() and not any(i.is_error for i in issues):
            ready = f'<span style="color:#66bb6a">✔ The player arrives at {describe(self.result_link())}.</span>'
            if two_way:
                ready += ('<br><span style="color:#66bb6a">✔ The door back leads here'
                          + (', to the cell in front of this door.' if self.back_link else '.') + '</span>')
            text = f'{ready}<br>{text}' if text else ready
        self.issues_label.setText(text)
        self.ok_button.setEnabled(self.ready() and not any(i.is_error for i in issues))

    def ready(self) -> bool:
        if self.target is None or self.arrival is None:
            return False
        return self.back_zone is not None if self.two_way else True

    def _fit(self) -> None:
        doc = self.preview.doc
        if doc is None:
            return
        room = self.scroll.viewport().size()
        best = ZOOM_LEVELS[0]
        for z in ZOOM_LEVELS:
            if z <= MAX_PREVIEW_ZOOM and doc.width * round(doc.tile_width * z) <= room.width() - 4 \
                    and doc.height * round(doc.tile_height * z) <= room.height() - 4:
                best = z
        self.preview.set_zoom(best)
        if self.arrival is not None:
            centre = self.preview.cell_rect(*self.arrival).center()
            self.scroll.ensureVisible(centre.x(), centre.y(), 80, 80)

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        if not self._fitted:   # the first fit happened before the dialog had its real size
            self._fitted = True
            self._fit()
        self.preview.setFocus()

    # --- result ---------------------------------------------------------------------------------------
    def result_link(self) -> DoorLink:
        x, y = self.arrival
        return DoorLink(self.target_name or THIS_MAP, x, y, self.facing, one_way=not self.two_way)

    def result_back(self) -> DoorBack | None:
        """The door back to add or update, or None for a one-way door."""
        if not self.two_way or self.back_zone is None or self.back_link is None:
            return None
        if self.back_door is not None and self.back_door.name:
            name = self.back_door.name
        else:
            taken = self.target if self.target_name != THIS_MAP else None
            name = unique_door_name(taken or self.session.doc, self.this_name if self.target_name != THIS_MAP else '')
            if self.target_name == THIS_MAP and name == self.door_name():
                name += '_back'
        return DoorBack(self.back_zone, self.back_link, self.back_door, name)

    def door_name(self) -> str:
        return self.name_edit.text().strip() or unique_door_name(self.session.doc, self.target_name or '', self.door)


@dataclass
class CheckRow:
    """One line of Check Doors: a door on this map, or a door on another map that leads here."""
    door: MapObject
    label: str
    leads: str
    issues: list[Issue]
    link: object = None        # workspace.Link, if known
    incoming: bool = False

    @property
    def missing_back(self) -> bool:
        return self.link is not None and getattr(self.link, 'status', '') == 'no_back'


class DoorCheckDialog(QDialog):
    """Every door in the map, and doors from other maps that lead here without a door back.

    Pick a row, then a button. Afterwards `action` is (kind, row) or None, kind being 'edit',
    'go' (show a door on another map), 'add_back' or 'add_all'. Double-clicking a row edits the
    door (or goes to it, for doors on other maps)."""

    def __init__(self, rows: list[CheckRow], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle('Check Doors')
        self.setWindowIcon(icon('door'))
        self.resize(900, 440)
        self.rows = rows
        self.action: tuple | None = None
        self.chosen: MapObject | None = None
        layout = QVBoxLayout(self)
        broken = sum(1 for row in rows if row.issues)
        missing = sum(1 for row in rows if row.missing_back)
        summary = QLabel(f'{len(rows)} door{"s" if len(rows) != 1 else ""}, '
                         + (f'<span style="color:#ffb74d">{broken} need attention</span>' if broken
                            else '<span style="color:#66bb6a">all fine</span>')
                         + '. Double-click a door to change where it leads.')
        layout.addWidget(summary)
        self.table = QTableWidget(len(rows), 3)
        self.table.setHorizontalHeaderLabels(['Door', 'Leads to', 'Status'])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        for n, row in enumerate(rows):
            self.table.setItem(n, 0, QTableWidgetItem(row.label))
            self.table.setItem(n, 1, QTableWidgetItem(row.leads))
            if row.issues:
                status = QTableWidgetItem('\n'.join(('✖ ' if i.is_error else '⚠ ') + i.text for i in row.issues))
                status.setForeground(QColor('#ff5252' if any(i.is_error for i in row.issues) else '#ffb74d'))
            else:
                paired = getattr(row.link, 'status', '') == 'paired'
                status = QTableWidgetItem('✔ OK, two-way' if paired else '✔ OK')
                status.setForeground(QColor('#66bb6a'))
            self.table.setItem(n, 2, status)
        self.table.resizeRowsToContents()
        self.table.cellDoubleClicked.connect(self._choose)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        self.edit_button = QPushButton(icon('door'), 'Change where it leads...')
        self.go_button = QPushButton(icon('link'), 'Go to that door')
        self.back_button = QPushButton(icon('add'), 'Add its door back')
        self.back_button.setToolTip('Adds a door where the player arrives, leading back, and moves the arrival in '
                                    'front of it.')
        self.all_button = QPushButton(f'Add all missing door backs ({missing})')
        self.all_button.setEnabled(missing > 0)
        for button, kind in ((self.edit_button, 'edit'), (self.go_button, 'go'), (self.back_button, 'add_back')):
            button.clicked.connect(lambda _=False, k=kind: self._act(k))
            buttons.addWidget(button)
        self.all_button.clicked.connect(lambda: self._finish(('add_all', None)))
        buttons.addWidget(self.all_button)
        buttons.addStretch(1)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self._update_buttons()

    def _current(self) -> CheckRow | None:
        rows = self.table.selectionModel().selectedRows()
        return self.rows[rows[0].row()] if rows else None

    def _update_buttons(self) -> None:
        row = self._current()
        self.edit_button.setEnabled(row is not None and not row.incoming)
        self.go_button.setEnabled(row is not None and row.incoming)
        self.back_button.setEnabled(row is not None and row.missing_back)

    def _act(self, kind: str) -> None:
        row = self._current()
        if row is not None:
            self._finish((kind, row))

    def _finish(self, action: tuple) -> None:
        self.action = action
        if action[1] is not None:
            self.chosen = action[1].door
        self.accept()

    def _choose(self, row: int, _column: int) -> None:
        chosen = self.rows[row]
        self._finish(('go' if chosen.incoming else 'edit', chosen))


__all__ = ['DoorDialog', 'DoorCheckDialog', 'CheckRow', 'DoorBack', 'MapPreview']
