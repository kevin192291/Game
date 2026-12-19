"""Drives the real editor offscreen: mouse and keyboard input on the canvas, panels, undo, save."""
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
_CONFIG = tempfile.mkdtemp()
os.environ['XDG_CONFIG_HOME'] = _CONFIG   # keep test runs out of the user's editor settings

try:
    from PyQt5.QtCore import QEvent, QPoint, Qt, QTimer
    from PyQt5.QtGui import QMouseEvent
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox
except ImportError:  # pragma: no cover
    QApplication = None

PROJECT = Path(__file__).resolve().parents[3]
ASSETS = PROJECT / 'assets'


def move(widget, pos, buttons=None):
    """QTest.mouseMove doesn't deliver move events on the offscreen platform, so send one directly."""
    event = QMouseEvent(QEvent.MouseMove, pos, Qt.NoButton, buttons or Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(widget, event)


@unittest.skipIf(QApplication is None, 'PyQt5 not installed')
@unittest.skipUnless((ASSETS / 'house1.json').is_file() and (ASSETS / 'tileset.gif').is_file(), 'project assets missing')
class EditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from mapeditor.ui.theme import apply_theme
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        from PyQt5.QtCore import QSettings
        from mapeditor.ui.main_window import MainWindow
        QSettings('ClassClass', 'MapEditor').clear()   # each test starts from default view options
        self.dir = Path(tempfile.mkdtemp()).resolve()
        shutil.copy(ASSETS / 'tileset.gif', self.dir / 'tileset.gif')
        # The project's house1 map, without whatever objects (doors) it has today, using the copied tileset.
        from mapeditor.model import Frame, load_map, save_map
        doc = load_map(ASSETS / 'house1.json')
        doc.objects.objects.clear()
        # house1 as it was before animations moved to the tileset (its file in assets/ may have none now).
        doc.animations = {49: [Frame(49, 200), Frame(50, 200), Frame(51, 200), Frame(52, 200)]}
        doc.tileset = self.dir / 'tileset.gif'
        save_map(doc, self.dir / 'house1.json')
        self.win = MainWindow(PROJECT)
        self.win.resize(1400, 900)
        self.win.show()
        self.assertTrue(self.win.open_path(self.dir / 'house1.json'))
        self.s = self.win.session
        self.canvas = self.win.canvas
        self.win.view.set_zoom(2)
        self.pump()

    def tearDown(self):
        for tab in self.s.tabs:
            tab.undo.setClean()   # no "save changes?" prompt
        self.win.close()
        self.win.deleteLater()
        self.pump()
        shutil.rmtree(self.dir)

    # --- helpers --------------------------------------------------------------------------------
    def pump(self, ms: int = 0):
        end = time.monotonic() + ms / 1000
        while True:
            self.app.processEvents()
            if time.monotonic() >= end:
                return
            time.sleep(0.005)

    def at(self, cx, cy, fx=0.5, fy=0.5) -> QPoint:
        """A point on the canvas over cell (cx, cy) of the map on screen (negative or past its size: a neighbour)."""
        o = self.canvas.origin
        return QPoint(o.x() + int((cx + fx) * self.canvas.cw), o.y() + int((cy + fy) * self.canvas.ch))

    def drag(self, points, button=Qt.LeftButton, modifiers=Qt.NoModifier):
        QTest.mousePress(self.canvas, button, modifiers, points[0])
        for p in points[1:]:
            move(self.canvas, p, button)
        QTest.mouseRelease(self.canvas, button, modifiers, points[-1])
        self.pump()

    def click(self, point, button=Qt.LeftButton, modifiers=Qt.NoModifier):
        self.drag([point], button, modifiers)

    def cell(self, layer, cx, cy):
        return layer.data[self.s.doc.index(cx, cy)]

    def use(self, layer, tool):
        self.s.set_active_layer(layer)
        self.win.select_tool(tool)
        self.assertIs(self.canvas.tool, self.win.tools[tool])

    # --- tests ------------------------------------------------------------------------------------
    def test_legacy_map_opens_with_fixed_layers(self):
        doc = self.s.doc
        self.assertEqual([l.name for l in doc.layers], ['Base', 'Detail', 'Objects', 'Collision'])
        # house1 kept its animation itself. Opening it moved it to the tileset, for every map that uses it.
        self.assertIn(49, doc.tile_animations)
        self.assertEqual(doc.animations, {})
        tiles = json.loads((self.dir / 'tileset.gif.tiles.json').read_text())
        self.assertEqual([a['tile'] for a in tiles['animations']], [49])
        self.assertEqual(json.loads((self.dir / 'house1.json').read_text())['animations'], [])
        self.assertIn('Moved 1 tile animation from house1 into tileset.gif.tiles.json', self.win.statusBar().currentMessage())
        self.assertTrue(self.s.tileset.ok)
        self.assertFalse(self.s.dirty)

    def test_brush_stroke_paints_and_is_one_undo_step(self):
        base = self.s.doc.base
        self.use(base, 'brush')
        self.s.select_tile(5)
        self.drag([self.at(6, 3), self.at(9, 3)])   # one jump: the stroke must fill the gap
        self.assertEqual([self.cell(base, x, 3) for x in range(6, 10)], [5, 5, 5, 5])
        self.assertTrue(self.s.dirty)
        self.s.undo.undo()
        self.assertEqual([self.cell(base, x, 3) for x in range(6, 10)], [29, 29, 29, 29])
        self.assertFalse(self.s.dirty)
        self.s.undo.redo()
        self.assertEqual(self.cell(base, 7, 3), 5)

    def test_multi_tile_stamp_from_tileset_drag(self):
        view = self.win.tileset_panel.view
        size = view.tile_size
        start = QPoint(size.width() * 3 + 2, size.height() * 4 + 2)     # tile 31 (dresser top)
        end = QPoint(size.width() * 3 + 2, size.height() * 5 + 2)       # tile 38 (dresser bottom)
        QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, start)
        move(view, end)
        QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, end)
        self.assertEqual((self.s.stamp.width, self.s.stamp.height, self.s.stamp.values), (1, 2, (31, 38)))
        self.use(self.s.doc.base, 'brush')
        self.click(self.at(10, 8))
        self.assertEqual((self.cell(self.s.doc.base, 10, 8), self.cell(self.s.doc.base, 10, 9)), (31, 38))

    def test_rect_and_bucket_fill(self):
        base = self.s.doc.base
        outside = self.cell(base, 6, 8)
        self.use(base, 'rect')
        self.s.select_tile(5)
        self.drag([self.at(7, 7), self.at(9, 9)])
        self.assertEqual({self.cell(base, x, y) for x in range(7, 10) for y in range(7, 10)}, {5})
        self.use(base, 'fill')
        self.s.select_tile(4)
        self.click(self.at(8, 8))
        self.assertEqual({self.cell(base, x, y) for x in range(7, 10) for y in range(7, 10)}, {4})
        self.assertEqual(self.cell(base, 6, 8), outside)

    def test_right_click_picks_tile_and_flags(self):
        self.use(self.s.doc.base, 'brush')
        self.click(self.at(8, 0), Qt.RightButton)        # brazier
        self.assertEqual(self.s.current_tile, 49)
        self.use(self.s.doc.collision, 'brush')
        self.click(self.at(0, 0), Qt.RightButton)        # wall: solid
        self.assertEqual(self.s.brush_flags, 1)

    def test_collision_painting(self):
        coll = self.s.doc.collision
        self.use(coll, 'brush')
        self.win.collision_panel.boxes[1].setChecked(True)   # + water
        self.win.collision_panel.boxes[0].setChecked(False)  # - solid
        self.assertEqual(self.s.brush_flags, 2)
        self.click(self.at(10, 10))
        self.assertEqual(self.cell(coll, 10, 10), 2)
        self.use(coll, 'eraser')
        self.click(self.at(0, 0))
        self.assertEqual(self.cell(coll, 0, 0), 0)

    def test_locked_and_hidden_layers_refuse_edits(self):
        base = self.s.doc.base
        self.use(base, 'brush')
        self.s.select_tile(5)
        base.locked = True
        self.click(self.at(10, 10))
        self.assertEqual(self.cell(base, 10, 10), 29)
        self.assertIn('locked', self.win.statusBar().currentMessage())
        base.locked, base.visible = False, False
        self.click(self.at(10, 10))
        self.assertEqual(self.cell(base, 10, 10), 29)

    def test_custom_layers(self):
        doc, panel = self.s.doc, self.win.layers_panel
        self.s.set_active_layer(doc.objects)
        panel.add_layer()                                    # goes above Objects
        self.assertEqual([l.name for l in doc.layers], ['Base', 'Detail', 'Objects', 'Layer 1', 'Collision'])
        added = doc.layers[3]
        self.assertIs(self.s.active_layer, added)
        self.assertFalse(self.win.act_raise_layer.isEnabled())   # can't go over Collision
        panel.move_layer(-1)
        self.assertEqual([l.name for l in doc.layers], ['Base', 'Detail', 'Layer 1', 'Objects', 'Collision'])
        self.assertFalse(self.win.act_lower_layer.isEnabled())   # can't go under Detail
        panel.tree.currentItem().setText(0, 'Roof')          # inline rename
        self.assertEqual(added.name, 'Roof')
        panel.duplicate_layer()
        self.assertEqual(doc.layers[3].name, 'Roof copy 1')
        panel.remove_layer()
        self.assertEqual(len(doc.layers), 5)
        for fixed in (doc.base, doc.detail):
            self.s.set_active_layer(fixed)
            panel.remove_layer()                             # fixed layers can't be removed
            self.assertEqual(len(doc.layers), 5)
        for _ in range(5):   # add, move, rename, duplicate, remove
            self.s.undo.undo()
        self.assertEqual([l.name for l in doc.layers], ['Base', 'Detail', 'Objects', 'Collision'])

    def test_detail_layer_shows_the_base_through_its_tiles(self):
        from mapeditor.model import LayerKind
        doc, ts = self.s.doc, self.s.tileset
        for option in ('show_grid', 'show_markers', 'play_animations', 'show_links'):
            self.s.set_view_option(option, False)
        images = [ts.pixmap(t).toImage() for t in range(ts.count)]
        alphas = [[images[t].pixelColor(x, y).alpha() for y in range(ts.tile_height) for x in range(ts.tile_width)]
                  for t in range(ts.count)]
        # A tile with see-through and solid pixels (a flower, say) and a fully solid ground tile.
        detail = next(t for t, a in enumerate(alphas) if 0 in a and 255 in a and t not in doc.tile_animations)
        ground = next(t for t, a in enumerate(alphas) if min(a) == 255 and t not in doc.tile_animations)
        i = next(i for i, f in enumerate(doc.collision.data) if not f)
        cx, cy = i % doc.width, i // doc.width

        self.win.act_goto[LayerKind.DETAIL].trigger()          # Ctrl+4
        self.assertIs(self.s.active_layer, doc.detail)
        self.assertEqual(self.win.act_goto[LayerKind.DETAIL].shortcut().toString(), 'Ctrl+4')
        self.use(doc.base, 'brush')
        self.s.select_tile(ground)
        self.click(self.at(cx, cy))
        self.use(doc.detail, 'brush')
        self.s.select_tile(detail)
        self.click(self.at(cx, cy))
        self.assertEqual((doc.base.data[i], doc.detail.data[i]), (ground, detail))
        move(self.canvas, QPoint(-50, -50), Qt.NoButton)          # no brush preview on the cell
        self.canvas.hover = None

        shot = self.canvas.grab().toImage()
        zoom = self.canvas.cw // ts.tile_width
        def pixel(image, x, y):
            return image.pixelColor(x, y).rgb()
        clear = next((x, y) for y in range(ts.tile_height) for x in range(ts.tile_width)
                     if images[detail].pixelColor(x, y).alpha() == 0)
        solid = next((x, y) for y in range(ts.tile_height) for x in range(ts.tile_width)
                     if images[detail].pixelColor(x, y).alpha() == 255)
        on_screen = lambda x, y: pixel(shot, cx * self.canvas.cw + x * zoom, cy * self.canvas.ch + y * zoom)
        self.assertEqual(on_screen(*clear), pixel(images[ground], *clear))     # the ground shows through
        self.assertEqual(on_screen(*solid), pixel(images[detail], *solid))     # the detail covers it

        # A Detail tile's collision counts, like a Base tile's.
        self.menu_action(self.win.tileset_panel.tile_menu(detail), 'Solid').trigger()
        self.assertTrue(doc.flags_at(cx, cy) & 1)
        self.assertEqual(doc.collision.data[i], 0)
        self.s.set_active_layer(doc.collision)
        self.win._show_hover(self.canvas._event(self.at(cx, cy), Qt.NoModifier))
        self.assertEqual(self.win.value_label.text(), f'Flags: Solid  ·  from tile {detail}: Solid')

        # Saved as its own layer, right above Base; the game reads it from there.
        self.assertTrue(self.win.save())
        data = json.loads((self.dir / 'house1.json').read_text())
        self.assertEqual(data['layers'][1]['kind'], 'detail')
        self.assertEqual(data['layers'][1]['tiles'][i], detail)
        self.assertEqual(data['cells'][i], [ground, 0])

    def test_copy_cells_to_another_map(self):
        from mapeditor.model import MapDocument, save_map
        from mapeditor.model import GridLayer, LayerKind
        errors = self.catch_errors()
        house = self.s.doc
        house.detail.data[house.index(2, 3)] = 26
        house.collision.data[house.index(3, 4)] = 2
        roof = GridLayer('Roof', LayerKind.TILES, [-1] * house.cell_count)
        house.layers.insert(house.layers.index(house.collision), roof)
        self.s.layersChanged.emit()
        source = {(x, y): (house.base.data[house.index(x, y)], house.detail.data[house.index(x, y)],
                           house.collision.data[house.index(x, y)]) for x in range(2, 5) for y in range(3, 5)}
        before = [list(layer.data) for layer in house.layers if layer.is_grid]

        # The Select tool works on tile layers now: drag a rectangle of cells.
        self.s.set_active_layer(house.base)
        self.assertTrue(self.win.tool_actions['select'].isEnabled())
        self.use(house.base, 'select')
        self.assertFalse(self.win.act_copy.isEnabled())
        self.drag([self.at(2, 3), self.at(3, 4), self.at(4, 4)])
        self.assertEqual(self.s.cell_selection, (2, 3, 4, 4))
        self.assertTrue(self.win.act_copy.isEnabled())
        self.canvas.grab()                                   # the selection outline paints

        self.win.act_copy.trigger()
        clip = self.s.clipboard
        self.assertEqual((clip.width, clip.height), (3, 2))
        self.assertEqual(clip.layer_names, ['Base', 'Detail', 'Roof', 'Collision'])
        QTest.keyClick(self.canvas, Qt.Key_Escape)           # Esc: no cells selected; the copy stays
        self.assertIsNone(self.s.cell_selection)

        # Another map, in its own tab, with no Roof layer.
        other = MapDocument.new(8, 6, house.tile_width, house.tile_height, self.dir / 'tileset.gif')
        save_map(other, self.dir / 'other.json')
        self.assertTrue(self.win.open_path(self.dir / 'other.json'))
        doc = self.s.doc
        self.assertIsNot(doc, house)
        self.assertTrue(self.win.act_paste.isEnabled())
        self.win.act_paste.trigger()
        self.assertIs(self.canvas.tool, self.win.paste_tool)
        self.assertIn('no layer called Roof', self.win.statusBar().currentMessage())
        self.s.set_active_layer(doc.collision)               # changing layers doesn't stop pasting
        self.assertIs(self.canvas.tool, self.win.paste_tool)

        # The copied cells follow the cursor before the click, then land with their top-left cell there.
        move(self.canvas, self.at(1, 1), Qt.NoButton)
        preview, _ = self.canvas._mockup()
        self.assertEqual(set(preview), {doc.base, doc.detail, doc.collision})
        self.assertEqual(preview[doc.base][doc.index(1, 1)], source[(2, 3)][0])
        self.canvas.grab()
        self.click(self.at(1, 1))
        for (x, y), (base, detail, flags) in source.items():
            i = doc.index(x - 1, y - 2)
            self.assertEqual((doc.base.data[i], doc.detail.data[i], doc.collision.data[i]), (base, detail, flags))

        # Each click pastes again, cut at the map's edge; one undo takes a whole paste back.
        self.click(self.at(6, 5))
        self.assertEqual(doc.base.data[doc.index(7, 5)], source[(3, 3)][0])
        self.s.tab.undo.undo()
        self.assertEqual(doc.base.data[doc.index(7, 5)], -1)
        self.assertEqual(doc.base.data[doc.index(1, 1)], source[(2, 3)][0])   # the first paste is still there

        # Locked layers aren't pasted into.
        doc.detail.locked = True
        self.click(self.at(4, 0))
        self.assertEqual(doc.detail.data[doc.index(4, 0)], -1)
        self.assertEqual(doc.base.data[doc.index(4, 0)], source[(2, 3)][0])
        self.assertIn('locked', self.win.statusBar().currentMessage())

        QTest.keyClick(self.canvas, Qt.Key_Escape)           # Esc stops pasting
        self.assertIs(self.canvas.tool, self.win.tools['select'])
        self.assertEqual([list(layer.data) for layer in house.layers if layer.is_grid], before)   # source untouched
        self.assertEqual(errors, [])

    def test_custom_layer_paints_over_base(self):
        doc = self.s.doc
        self.s.set_active_layer(doc.base)
        self.win.layers_panel.add_layer()
        layer = self.s.active_layer
        self.win.select_tool('brush')
        self.s.select_tile(26)
        self.click(self.at(10, 10))
        self.assertEqual(self.cell(layer, 10, 10), 26)
        self.assertEqual(self.cell(doc.base, 10, 10), 29)

    def test_monster_spawn_point_goes_where_clicked(self):
        from mapeditor.ui.tools import MONSTER_SPAWN_TYPE
        doc = self.s.doc
        objs = doc.objects.objects
        self.assertFalse(self.win.tool_actions['fill'].icon().isNull())      # 🪣
        self.assertFalse(self.win.tool_actions['monster'].icon().isNull())   # 💀
        # Picked on a tile layer, the tool switches to Objects.
        self.s.set_active_layer(doc.base)
        self.assertTrue(self.win.tool_actions['monster'].isEnabled())
        self.win.select_tool('monster')
        self.assertIs(self.s.active_layer, doc.objects)
        self.assertIs(self.canvas.tool, self.win.tools['monster'])
        # Never snapped, even with Snap on: the spawn goes on the pixel clicked.
        self.s.set_view_option('snap_objects', True)
        move(self.canvas, self.at(9, 12, 0.25, 0.75), Qt.NoButton)
        self.canvas.grab()                                   # the skull under the cursor paints
        self.click(self.at(9, 12, 0.25, 0.75))
        self.assertEqual([(o.shape, o.type, o.x, o.y) for o in objs], [('point', MONSTER_SPAWN_TYPE, 148, 204)])
        self.assertIs(self.s.selected, objs[0])
        self.canvas.grab()                                   # the placed skull paints
        # The skull is about a tile wide, and all of it can be clicked (an ordinary point is a small dot).
        self.use(doc.objects, 'select')
        self.s.select(None)
        self.click(self.at(9, 12, 0.6, 0.75))
        self.assertIs(self.s.selected, objs[0])
        self.s.undo.undo()
        self.assertEqual(objs, [])

    def test_monster_spawn_flags_cells_on_collision(self):
        from mapeditor.model.flags import MONSTER_SPAWN
        doc = self.s.doc
        coll = doc.collision
        for x in range(6, 10):
            coll.data[doc.index(x, 3)] = 0
        coll.data[doc.index(6, 3)] = 1                       # painted Solid: flagging the cell keeps it
        row = lambda: [self.cell(coll, x, 3) for x in range(6, 10)]
        self.use(coll, 'monster')                            # on Collision the tool stays there
        self.assertIs(self.s.active_layer, coll)
        self.drag([self.at(6, 3), self.at(9, 3)])            # one jump: the stroke fills the gap
        self.assertEqual(row(), [1 | MONSTER_SPAWN, MONSTER_SPAWN, MONSTER_SPAWN, MONSTER_SPAWN])
        self.assertEqual(self.s.undo.undoText(), 'Flag monster spawns')
        self.canvas.grab()                                   # skulls in the flagged cells paint
        # A stroke that starts on a flagged cell unflags, and leaves the cells' other flags alone.
        self.drag([self.at(6, 3), self.at(7, 3)])
        self.assertEqual(row(), [1, 0, MONSTER_SPAWN, MONSTER_SPAWN])
        self.assertEqual(self.s.undo.undoText(), 'Unflag monster spawns')
        self.s.undo.undo()
        self.assertEqual(row(), [1 | MONSTER_SPAWN, MONSTER_SPAWN, MONSTER_SPAWN, MONSTER_SPAWN])
        self.s.undo.undo()
        self.assertEqual(row(), [1, 0, 0, 0])

    def test_objects_zone_point_tile_select_move_nudge_delete(self):
        doc = self.s.doc
        objs = doc.objects.objects
        # A one-tile zone by clicking, then a dragged zone.
        self.use(doc.objects, 'rect')
        self.s.set_view_option('snap_objects', True)
        self.click(self.at(9, 14))
        self.assertEqual([(o.x, o.y, o.width, o.height, o.shape) for o in objs], [(144, 224, 16, 16, 'rect')])
        self.assertIs(self.s.selected, objs[0])
        self.drag([self.at(2, 2), self.at(4, 3)])
        self.assertEqual((objs[1].x, objs[1].y, objs[1].width, objs[1].height), (32, 32, 48, 32))
        # A point and a tile object.
        self.use(doc.objects, 'point')
        self.click(self.at(9, 12))
        self.assertEqual((objs[2].shape, objs[2].x, objs[2].y), ('point', 152, 200))
        self.use(doc.objects, 'brush')
        self.s.select_tile(26)
        self.click(self.at(12, 5))
        self.assertEqual((objs[3].shape, objs[3].tile, objs[3].x, objs[3].y), ('tile', 26, 192, 80))
        # Free placement: snapping off, the object follows the cursor to the pixel.
        self.s.set_view_option('snap_objects', False)
        self.click(self.at(12, 5, 0.25, 0.75))
        self.assertEqual((objs[4].x, objs[4].y), (188, 84))
        # Select + drag moves it; arrows nudge; one undo step each.
        self.use(doc.objects, 'select')
        self.drag([self.at(12, 5, 0.25, 0.75), self.at(14, 6, 0.25, 0.75)])
        self.assertIs(self.s.selected, objs[4])
        self.assertEqual((objs[4].x, objs[4].y), (220, 100))
        self.canvas.setFocus()
        for _ in range(3):
            QTest.keyClick(self.canvas, Qt.Key_Right)
        QTest.keyClick(self.canvas, Qt.Key_Down, Qt.ShiftModifier)
        self.assertEqual((objs[4].x, objs[4].y), (223, 116))
        self.s.undo.undo()   # consecutive nudges of one object merge into a single undo step
        self.assertEqual((objs[4].x, objs[4].y), (220, 100))
        # Resize the dragged zone by its handle.
        self.click(self.at(3, 2))
        self.assertIs(self.s.selected, objs[1])
        handle = self.canvas.resize_handle(objs[1]).center().toPoint()
        self.drag([handle, handle + QPoint(self.canvas.cw * 2, 0)])
        self.assertEqual((objs[1].width, objs[1].height), (80, 32))
        # Delete.
        count = len(objs)
        self.win.act_delete.trigger()
        self.assertEqual(len(objs), count - 1)
        self.s.undo.undo()
        self.assertEqual(len(objs), count)

    def test_object_properties_panel(self):
        doc, panel = self.s.doc, self.win.properties_panel
        self.use(doc.objects, 'rect')
        self.click(self.at(9, 14))
        door = self.s.selected
        panel.name.setText('front_door')
        panel.name.editingFinished.emit()
        panel.type.setEditText('door')
        panel.type.lineEdit().editingFinished.emit()
        panel._add_property()
        panel.table.item(0, 0).setText('map')
        panel.table.item(0, 2).setText('overworld')
        panel._add_property()
        panel.table.item(1, 0).setText('locked')
        panel.table.cellWidget(1, 1).setCurrentText('bool')
        panel.table.item(1, 2).setText('true')
        self.assertEqual((door.name, door.type), ('front_door', 'door'))
        self.assertEqual(door.properties, {'map': 'overworld', 'locked': True})
        panel.table.item(1, 2).setText('maybe')      # invalid bool: rejected, value kept
        self.assertEqual(door.properties['locked'], True)
        panel.x.setValue(100)
        self.assertEqual(door.x, 100)

    def test_locked_or_hidden_objects_layer_is_read_only(self):
        doc, panel = self.s.doc, self.win.properties_panel
        self.use(doc.objects, 'rect')
        self.click(self.at(9, 14))
        zone = self.s.selected
        doc.objects.locked = True
        panel.name.setText('renamed')
        panel.name.editingFinished.emit()
        self.assertEqual(zone.name, '')
        self.assertEqual(panel.name.text(), '')            # the form shows the stored value again
        panel._add_property()
        self.assertEqual(zone.properties, {})
        doc.objects.locked, doc.objects.visible = False, False
        self.s.select(None)
        self.use(doc.objects, 'select')
        self.drag([self.at(9, 14), self.at(11, 14)])       # can't grab what you can't see
        self.assertIsNone(self.s.selected)
        self.assertEqual(zone.x, 144)

    def test_animation_editor_and_live_preview(self):
        dialog_owner = self.win
        self.s.select_tile(29)                       # floor
        dialog_owner.open_animation_editor()
        dialog = dialog_owner.animation_dialog
        self.assertEqual(dialog.base_title.text(), 'Animating tile 29')
        dialog.duration.setValue(40)
        dialog._tile_clicked(29, 0)
        dialog._tile_clicked(5, 0)
        animations = self.s.doc.tile_animations
        self.assertEqual(animations[29], [(29, 40), (5, 40)])
        dialog._tile_clicked(8, int(Qt.ShiftModifier))   # 6, 7, 8 after the last frame (5)
        self.assertEqual([f.tile for f in animations[29]], [29, 5, 6, 7, 8])
        dialog.table.selectRow(1)
        dialog.duration.setValue(100)
        dialog._apply_duration(False)
        self.assertEqual(animations[29][1], (5, 100))
        dialog.table.item(0, 2).setText('70')        # inline edit
        self.assertEqual(animations[29][0], (29, 70))
        # Saved with the tileset straight away; the map itself has nothing to save.
        saved = json.loads((self.dir / 'tileset.gif.tiles.json').read_text())
        self.assertEqual(saved['animations'][0], {'tile': 29, 'frames': [{'tile': 29, 'duration': 70},
                         {'tile': 5, 'duration': 100}, {'tile': 6, 'duration': 40}, {'tile': 7, 'duration': 40},
                         {'tile': 8, 'duration': 40}]})
        self.assertFalse(self.s.dirty)
        # The map shows different frames over time.
        seen = set()
        for _ in range(30):
            self.pump(15)
            seen.add(self.s.shown_tile(29))
        self.assertGreaterEqual(len(seen), 3)
        # Removing frames and undo.
        dialog.table.selectRow(4)
        dialog._remove()
        self.assertEqual(len(animations[29]), 4)
        for _ in range(6):
            self.s.undo.undo()
        self.assertNotIn(29, self.s.doc.tile_animations)
        saved = json.loads((self.dir / 'tileset.gif.tiles.json').read_text())
        self.assertEqual([a['tile'] for a in saved['animations']], [49])
        self.assertFalse(self.s.dirty)
        dialog.close()

    def test_markers_and_rendering(self):
        self.use(self.s.doc.base, 'brush')
        image = self.canvas.grab().toImage()
        cell = self.canvas.cell_rect(8, 0)                 # animated brazier
        badge = image.pixelColor(cell.right() - 6, cell.top() + 7)
        self.assertGreater(badge.blue(), 180)              # accent-blue play triangle
        self.s.set_view_option('show_markers', False)
        image = self.canvas.grab().toImage()
        self.assertLess(image.pixelColor(cell.right() - 6, cell.top() + 7).blue(), 180)

    def test_collision_overlay_keeps_its_colour_next_to_objects(self):
        # Regression: a green spawn point's brush used to leak into the collision outlines.
        from mapeditor.model import MapObject
        from mapeditor.ui.commands import AddObjectsCommand
        doc = self.s.doc
        self.s.push(AddObjectsCommand(self.s, doc.objects, [MapObject(doc.take_object_id(), 100, 100, type='spawn')]))
        self.s.set_active_layer(doc.collision)
        image = self.canvas.grab().toImage()
        r = self.canvas.cell_rect(0, 5)                    # solid wall cell
        colour = image.pixelColor(r.center().x(), r.center().y())
        self.assertGreater(colour.red(), colour.green())

    def test_map_properties_resize_and_undo(self):
        from mapeditor.ui.commands import MapProperties, MapPropertiesCommand
        doc = self.s.doc
        self.s.push(MapPropertiesCommand(self.s, MapProperties(25, 10, 16, 16, doc.tileset)))
        self.assertEqual((doc.width, doc.height, len(doc.base.data), len(doc.collision.data)), (25, 10, 250, 250))
        self.assertEqual(self.canvas.width(), 25 * self.canvas.cw)
        self.s.undo.undo()
        self.assertEqual((doc.width, doc.height, len(doc.base.data)), (20, 15, 300))
        self.assertEqual(self.cell(doc.base, 8, 0), 49)

    def test_map_properties_music_and_undo(self):
        from mapeditor.ui.commands import MapProperties, MapPropertiesCommand
        doc = self.s.doc
        props = MapProperties.of(doc)
        self.assertEqual(props.music, '')
        props.music = 'house.ogg'
        self.s.push(MapPropertiesCommand(self.s, props))
        self.assertEqual(doc.music, 'house.ogg')
        self.assertEqual((doc.width, doc.height), (20, 15))   # nothing else changed
        self.assertIn('house.ogg', self.win.properties_panel.map_info.text())
        self.assertTrue(self.win.save())
        self.assertEqual(json.loads((self.dir / 'house1.json').read_text())['music'], 'house.ogg')
        self.s.undo.undo()
        self.assertEqual(doc.music, '')

    def test_save_writes_layers_and_game_compatible_cells(self):
        doc = self.s.doc
        self.s.set_active_layer(doc.objects)
        self.win.layers_panel.add_layer()
        self.win.select_tool('brush')
        self.s.select_tile(26)
        self.click(self.at(3, 3))
        self.use(doc.objects, 'point')
        self.click(self.at(9, 13))
        self.assertTrue(self.win.save())
        self.assertFalse(self.s.dirty)
        self.assertNotIn('*', self.win.windowTitle())
        data = json.loads((self.dir / 'house1.json').read_text())
        self.assertEqual([l['kind'] for l in data['layers']], ['base', 'detail', 'objects', 'tiles', 'collision'])
        # Stored relative to the map file.
        self.assertEqual((self.dir / data['tileset']).resolve(), (self.dir / 'tileset.gif').resolve())
        self.assertEqual(data['cells'][0], [21, 1])
        self.assertEqual(data['layers'][3]['tiles'][3 * 20 + 3], 26)
        self.assertEqual(data['layers'][2]['objects'][0]['x'], 152)
        self.assertEqual(data['animations'], [])                  # they're in tileset.gif.tiles.json

    # --- tile properties (collision and animations that belong to the tile) ----------------------------
    def catch_errors(self) -> list:
        """Exceptions inside Qt event handlers (painting, say) are printed, not raised: collect them."""
        import sys
        errors, hook = [], sys.excepthook
        sys.excepthook = lambda kind, error, trace: errors.append(error)
        self.addCleanup(setattr, sys, 'excepthook', hook)
        return errors

    @staticmethod
    def menu_action(menu, label):
        return next(a for a in menu.actions() if a.text().startswith(label))

    def test_tile_collision_from_the_tileset_menu(self):
        from mapeditor.model import Stamp
        errors = self.catch_errors()
        doc, panel = self.s.doc, self.win.tileset_panel
        props = doc.tile_properties
        # A floor cell: a tile with nothing painted on the Collision layer.
        i = next(i for i, (t, f) in enumerate(zip(doc.base.data, doc.collision.data)) if t >= 0 and not f)
        tile, cx, cy = doc.base.data[i], i % doc.width, i // doc.width
        cells = [(j % doc.width, j // doc.width) for j, t in enumerate(doc.base.data) if t == tile]
        self.assertGreater(len(cells), 1)

        menu = panel.tile_menu(tile)
        self.assertEqual(menu.actions()[0].text(), f'Collision of tile {tile}:')
        solid = self.menu_action(menu, 'Solid')
        self.assertFalse(solid.isChecked())
        self.assertFalse(self.menu_action(menu, 'No collision').isEnabled())
        solid.trigger()
        self.assertEqual(props.flags[tile], 1)
        self.assertTrue(all(doc.flags_at(x, y) & 1 for x, y in cells))   # every cell with that tile
        self.assertEqual(doc.collision.data[i], 0)                        # nothing was painted
        tiles_file = self.dir / 'tileset.gif.tiles.json'
        self.assertIn({'tile': tile, 'flags': 1}, json.loads(tiles_file.read_text())['tiles'])
        self.assertFalse(self.s.dirty)              # saved with the tileset; the map file has nothing new
        self.assertTrue(self.menu_action(panel.tile_menu(tile), 'Solid').isChecked())
        self.assertIn('on every map that uses tileset.gif', self.win.statusBar().currentMessage())

        # The status bar says where a cell's collision comes from, and both views draw it.
        self.s.set_active_layer(doc.collision)
        self.win._show_hover(self.canvas._event(self.at(cx, cy), Qt.NoModifier))
        self.assertEqual(self.win.value_label.text(), f'Flags: Solid  ·  from tile {tile}: Solid')
        self.canvas.grab()
        panel.view.grab()

        # Erasing the Collision layer can't take it away, and says why.
        self.use(doc.collision, 'eraser')
        self.click(self.at(cx, cy))
        self.assertIn(f'Tile {tile} has collision of its own (Solid)', self.win.statusBar().currentMessage())
        self.assertTrue(doc.flags_at(cx, cy) & 1)

        # Undo takes it out of the file too, and the map still has nothing to save.
        self.s.undo.undo()
        self.assertNotIn(tile, props.flags)
        self.assertNotIn(tile, [t['tile'] for t in json.loads(tiles_file.read_text())['tiles']])
        self.assertFalse(self.s.dirty)
        self.s.undo.redo()
        self.assertEqual(props.flags[tile], 1)
        self.assertFalse(self.s.dirty)

        # Several tiles selected in the tileset: right-clicking one of them changes them all.
        self.s.set_stamp(Stamp(2, 1, (60, 61)))
        menu = panel.tile_menu(61)
        self.assertEqual(menu.actions()[0].text(), 'Collision of the 2 selected tiles:')
        self.menu_action(menu, 'Water').trigger()
        self.assertEqual((props.flags[60], props.flags[61]), (2, 2))
        self.menu_action(panel.tile_menu(60), 'No collision').trigger()
        self.assertNotIn(60, props.flags)
        self.assertNotIn(61, props.flags)
        self.assertEqual(panel.menu_tiles(62), [62])    # a tile outside the selection is on its own
        self.assertEqual(errors, [])

    def test_tile_properties_go_with_the_tileset_to_every_map(self):
        from mapeditor.model import Frame, MapDocument, save_map
        folder = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, folder)
        shutil.copy(self.dir / 'tileset.gif', folder / 'tileset.gif')
        old = MapDocument.new(20, 15, tileset=folder / 'tileset.gif')
        old.animations = {49: [Frame(49, 200), Frame(50, 200)]}   # saved in the map, the old way
        save_map(old, folder / 'old.json')
        save_map(MapDocument.new(20, 15, tileset=folder / 'tileset.gif'), folder / 'new.json')

        # Opening the project moves the animation into the tileset's file, and out of old.json.
        self.assertTrue(self.win.open_project(folder))
        tiles_file = folder / 'tileset.gif.tiles.json'
        self.assertEqual([a['tile'] for a in json.loads(tiles_file.read_text())['animations']], [49])
        self.assertEqual(json.loads((folder / 'old.json').read_text())['animations'], [])
        # So the new map plays it.
        self.assertTrue(self.win.open_path(folder / 'new.json'))
        self.assertIn('Moved 1 tile animation from old into tileset.gif.tiles.json',
                      self.win.statusBar().currentMessage())
        new = self.s.tab
        self.assertEqual(new.doc.tile_animations[49], [(49, 200), (50, 200)])
        self.assertFalse(new.dirty)

        # Collision set through one map is on the other, which reads the same file.
        self.menu_action(self.win.tileset_panel.tile_menu(49), 'Damage').trigger()
        self.assertTrue(self.win.open_path(folder / 'old.json'))
        self.assertIs(self.s.doc.tile_properties, new.doc.tile_properties)
        self.assertEqual(self.s.doc.tile_flags(49), 4)
        self.assertFalse(self.s.dirty or new.dirty)

    def test_unsaved_changes_prompt(self):
        self.use(self.s.doc.base, 'brush')
        self.click(self.at(5, 5))
        answers = []
        original = QMessageBox.question
        QMessageBox.question = lambda *a, **k: answers.append(a[2]) or QMessageBox.Cancel
        try:
            self.assertFalse(self.win.maybe_save())
        finally:
            QMessageBox.question = original
        self.assertIn('house1.json', answers[0])


    # --- doors ------------------------------------------------------------------------------------
    def make_overworld(self, with_return_door=True):
        from mapeditor.model import MapDocument, MapObject, save_map
        from mapeditor.model.doors import DoorLink
        doc = MapDocument.new(30, 20, 16, 16, self.dir / 'tileset.gif')
        doc.base.data = [29] * doc.cell_count
        doc.collision.data[doc.index(3, 3)] = 1
        if with_return_door:
            doc.objects.objects.append(MapObject(doc.take_object_id(), 160, 80, 16, 16, 'house1_door', 'door',
                                                 properties=DoorLink('house1', 9, 13, 'up').properties()))
        save_map(doc, self.dir / 'overworld.json')
        (self.dir / 'settings.json').write_text('{"volume": 3}')    # not a map, so not listed

    def run_dialog(self, open_it, *steps):
        """Call open_it(), which opens a modal dialog. steps[i](dialog) runs while the i-th dialog is open.

        A step that leaves its dialog open gets it rejected, so a failing test can't hang."""
        errors, previous, done = [], [None], [0]

        def poke(i, tries=0):
            dialog = QApplication.activeModalWidget()
            if dialog is None or dialog is previous[0]:
                if tries < 100:
                    QTimer.singleShot(10, lambda: poke(i, tries + 1))
                else:
                    errors.append(AssertionError(f'dialog {i + 1} did not open'))
                return
            previous[0] = dialog
            if i + 1 < len(steps):
                QTimer.singleShot(0, lambda: poke(i + 1))
            try:
                steps[i](dialog)
            except BaseException as e:   # re-raised in the test below
                errors.append(e)
            finally:
                if dialog.isVisible():
                    dialog.reject()
                done[0] += 1

        QTimer.singleShot(0, lambda: poke(0))
        open_it()
        end = time.monotonic() + 3
        while done[0] < len(steps) and not errors and time.monotonic() < end:
            self.pump(10)
        if errors:
            raise errors[0]
        self.assertEqual(done[0], len(steps), 'not every dialog opened')

    @staticmethod
    def preview_click(dialog, cx, cy):
        QTest.mouseClick(dialog.preview, Qt.LeftButton, Qt.NoModifier, dialog.preview.cell_rect(cx, cy).center())

    def test_door_tool_works_from_any_layer(self):
        self.s.set_active_layer(self.s.doc.base)
        action = self.win.tool_actions['door']
        self.assertTrue(action.isEnabled())
        action.trigger()
        self.assertIs(self.s.active_layer, self.s.doc.objects)
        self.assertIs(self.canvas.tool, self.win.tools['door'])

    def test_two_way_door_is_one_drag_and_ok(self):
        self.make_overworld()
        self.win.select_tool('door')
        seen = {}

        def accept_suggestion(d):
            seen['maps'] = [d.map_box.itemText(i) for i in range(d.map_box.count())]
            seen.update(chosen=d.map_box.currentText(), arrival=d.arrival, facing=d.facing, title=d.windowTitle())
            self.assertTrue(d.ok_button.isEnabled())
            d.ok_button.click()

        self.run_dialog(lambda: self.drag([self.at(9, 14), self.at(10, 14)]), accept_suggestion)
        self.assertEqual(seen['title'], 'New Door')
        self.assertEqual(seen['chosen'], 'overworld')            # it has a door leading back here
        self.assertIn('This map (house1)', seen['maps'])
        self.assertFalse(any('settings' in m for m in seen['maps']))
        self.assertEqual((seen['arrival'], seen['facing']), ((10, 6), 'down'))   # in front of that door
        objs = self.s.doc.objects.objects
        self.assertEqual(len(objs), 1)
        door = objs[0]
        self.assertEqual((door.type, door.name, door.x, door.y, door.width, door.height),
                         ('door', 'door_to_overworld', 144, 224, 32, 16))
        self.assertEqual(door.properties, {'to_map': 'overworld', 'to_x': 10, 'to_y': 6, 'facing': 'down'})
        self.assertIs(self.s.selected, door)
        self.s.undo.undo()                                       # the whole thing is one undo step
        self.assertEqual(objs, [])

    def test_cancel_and_picking_the_arrival_cell(self):
        self.make_overworld(with_return_door=False)
        self.win.select_tool('door')

        def pick(d):
            self.assertIsNone(d.target)                          # no obvious destination: nothing preselected
            self.assertFalse(d.ok_button.isEnabled())
            d.map_box.setCurrentIndex(d._index_of('overworld'))
            self.assertTrue(d.two_way_check.isChecked())         # two-way by default
            self.assertIsNone(d.back_zone)
            self.assertFalse(d.ok_button.isEnabled())
            self.preview_click(d, 3, 3)                          # the door back goes on a solid cell: a warning
            self.assertEqual(d.back_zone, (48, 48, 16, 16))
            self.assertEqual((d.arrival, d.facing), ((3, 4), 'down'))   # the player arrives in front of it
            self.assertIn('solid', d.issues_label.text())
            self.assertTrue(d.ok_button.isEnabled())
            QTest.keyClick(d.preview, Qt.Key_Right)              # arrow keys move the door back
            self.assertEqual((d.back_zone, d.arrival), ((64, 48, 16, 16), (5, 3)))   # away from the solid cell
            self.assertNotIn('solid', d.issues_label.text())
            # One-way: a click picks the arrival cell itself.
            d.two_way_check.setChecked(False)
            self.preview_click(d, 3, 3)
            self.assertEqual(d.arrival, (3, 3))
            self.assertIn('solid', d.issues_label.text())
            QTest.keyClick(d.preview, Qt.Key_Right)              # arrow keys move the arrival
            self.assertEqual(d.arrival, (4, 3))
            self.assertIsNone(d.result_back())
            self.assertTrue(d.result_link().one_way)
            d.reject()

        self.run_dialog(lambda: self.click(self.at(5, 5)), pick)
        self.assertEqual(self.s.doc.objects.objects, [])
        self.assertFalse(self.s.dirty)
        self.assertEqual(len(self.s.tabs), 1)                    # cancelling doesn't open the other map

    def test_warp_within_the_same_map(self):
        from mapeditor.model.doors import FACINGS
        self.win.select_tool('door')

        def warp(d):
            d.two_way_check.setChecked(False)
            d.map_box.setCurrentIndex(1)
            self.assertIs(d.target, self.s.doc)
            self.preview_click(d, 9, 14)                         # inside the door itself
            self.assertFalse(d.ok_button.isEnabled())
            self.assertIn('straight back', d.issues_label.text())
            self.preview_click(d, 9, 3)
            d._on_facing_chosen(FACINGS.index('left'))
            d.ok_button.click()

        self.run_dialog(lambda: self.click(self.at(9, 14)), warp)
        door = self.s.doc.objects.objects[0]
        self.assertEqual(door.properties, {'to_map': '', 'to_x': 9, 'to_y': 3, 'facing': 'left', 'one_way': True})
        self.assertEqual(door.name, 'door_to_here')
        self.s.select(door)
        self.canvas.grab()                                       # draws the arrival marker for warps

    def test_two_way_warp_pair_on_one_map(self):
        self.win.select_tool('door')

        def warp(d):
            d.map_box.setCurrentIndex(1)
            self.preview_click(d, 9, 14)                         # the door back can't be the door itself
            self.assertIn("can't overlap this door", d.issues_label.text())
            self.assertFalse(d.ok_button.isEnabled())
            self.preview_click(d, 9, 5)
            self.assertTrue(d.ok_button.isEnabled())
            d.ok_button.click()

        self.run_dialog(lambda: self.click(self.at(9, 14)), warp)
        objs = self.s.doc.objects.objects
        self.assertEqual(len(objs), 2)
        door, back = objs
        self.assertEqual((back.x, back.y, back.name), (144, 80, 'door_to_here_back'))
        self.assertEqual((door.properties['to_map'], door.properties['to_x'], door.properties['to_y']), ('', 9, 6))
        self.assertEqual((back.properties['to_map'], back.properties['to_x'], back.properties['to_y']), ('', 9, 13))
        found = self.win.workspace.link_for(self.s.tab, door)
        self.assertEqual(found.status, 'paired')
        self.assertIs(found.partner, back)
        self.s.select(door)
        self.canvas.grab()                                       # draws the line between the pair
        self.s.undo.undo()                                       # one step
        self.assertEqual(objs, [])

    def test_editing_an_existing_door(self):
        self.make_overworld()
        self.win.select_tool('door')
        self.run_dialog(lambda: self.click(self.at(9, 14)), lambda d: d.ok_button.click())
        door = self.s.doc.objects.objects[0]
        overworld = self.s.tab_for(self.dir / 'overworld.json')
        self.assertIsNotNone(overworld)                          # opened in a background tab for the door back
        self.assertIs(self.win.session.tab.doc, self.s.doc)
        house1_door = overworld.doc.objects.objects[0]
        self.assertEqual(self.win.workspace.link_for(self.s.tab, door).partner, house1_door)
        seen = {}

        def move_door_back(d):
            seen.update(title=d.windowTitle(), chosen=d.map_box.currentText(), arrival=d.arrival,
                        back=d.back_door)
            self.preview_click(d, 12, 12)                        # move the door back
            d.ok_button.click()

        self.run_dialog(lambda: self.click(self.at(9, 14)), move_door_back)   # clicking a door edits it
        self.assertEqual((seen['title'], seen['chosen'], seen['arrival']), ('Edit Door', 'overworld', (10, 6)))
        self.assertIs(seen['back'], house1_door)
        self.assertEqual(len(self.s.doc.objects.objects), 1)
        self.assertEqual((door.properties['to_x'], door.properties['to_y'], door.properties['facing']), (12, 13, 'down'))
        self.assertEqual((house1_door.x, house1_door.y), (192, 192))     # the same door moved, not a new one
        self.assertEqual(len(overworld.doc.objects.objects), 1)
        self.s.undo.undo()                                       # undoes both maps
        self.assertEqual((door.properties['to_x'], door.properties['to_y']), (10, 6))
        self.assertEqual((house1_door.x, house1_door.y), (160, 80))
        # Double-clicking it with the Select tool opens the same dialog.
        self.win.select_tool('select')
        self.run_dialog(lambda: QTest.mouseDClick(self.canvas, Qt.LeftButton, Qt.NoModifier, self.at(9, 14)),
                        lambda d: seen.update(double_click=d.windowTitle()))
        self.assertEqual(seen['double_click'], 'Edit Door')

    def test_properties_panel_makes_a_zone_a_door(self):
        self.make_overworld()
        self.use(self.s.doc.objects, 'rect')
        self.click(self.at(4, 4))
        zone, panel = self.s.selected, self.win.properties_panel
        self.assertFalse(panel.door_box.isHidden())
        self.assertEqual(panel.door_button.text(), 'Make it a door...')
        self.run_dialog(panel.door_button.click, lambda d: d.ok_button.click())
        self.assertEqual(zone.type, 'door')
        self.assertIn('overworld', panel.door_label.text())
        self.assertEqual(panel.door_button.text(), 'Change where it leads...')

    def test_broken_door_is_reported_and_fixed(self):
        from mapeditor.model import MapObject
        from mapeditor.model.doors import DoorLink
        from mapeditor.ui.commands import AddObjectsCommand
        self.make_overworld(with_return_door=False)
        doc = self.s.doc
        broken = MapObject(doc.take_object_id(), 144, 224, 32, 16, 'front_door', 'door',
                           properties=DoorLink('renamed_map', 1, 1).properties())
        self.s.push(AddObjectsCommand(self.s, doc.objects, [broken]))
        self.assertTrue(self.win.save())
        self.assertIn('1 door needs attention', self.win.statusBar().currentMessage())
        seen = {}

        def report(d):
            seen['status'] = d.table.item(0, 2).text()
            d._choose(0, 0)                                      # what double-clicking the row does

        def fix(d):
            seen.update(item=d.map_box.currentText(), page=d.stack.currentIndex(), ok=d.ok_button.isEnabled())
            d.map_box.setCurrentIndex(d._index_of('overworld'))
            self.preview_click(d, 5, 5)
            d.ok_button.click()

        self.run_dialog(self.win.show_door_report, report, fix)
        self.assertIn("'renamed_map' not found", seen['status'])
        self.assertEqual((seen['item'], seen['page'], seen['ok']), ('renamed_map  (missing)', 1, False))
        self.assertEqual(broken.properties['to_map'], 'overworld')
        self.assertTrue(self.win.save())
        self.assertEqual(self.win.statusBar().currentMessage(),
                         'Saved house1.json. Still unsaved: overworld (File > Save All).')   # its new door back
        self.assertTrue(self.win.save_all())
        saved = json.loads((self.dir / 'overworld.json').read_text())
        objects = next(l for l in saved['layers'] if l['kind'] == 'objects')['objects']
        self.assertEqual([(o['x'], o['y'], o['properties']['to_map']) for o in objects], [(80, 80, 'house1')])

    def test_browse_for_a_map_outside_the_folder(self):
        from mapeditor.model import MapDocument, save_map
        far = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, far)
        save_map(MapDocument.new(4, 4), far / 'far.json')
        answers = iter([('', ''), (str(far / 'far.json'), '')])
        original = QFileDialog.getOpenFileName
        QFileDialog.getOpenFileName = lambda *a, **k: next(answers)
        self.addCleanup(setattr, QFileDialog, 'getOpenFileName', original)
        self.win.select_tool('door')

        def browse(d):
            last = d.map_box.count() - 1
            d.map_box.setCurrentIndex(last)                      # cancelled: back to where it was
            self.assertEqual(d.map_box.currentIndex(), 0)
            d.map_box.setCurrentIndex(last)
            self.assertTrue(d.map_box.currentText().endswith('/far'))
            self.assertIn('outside the maps folder', d.map_info.text())
            self.preview_click(d, 1, 1)
            d.ok_button.click()

        self.run_dialog(lambda: self.click(self.at(4, 4)), browse)
        self.assertTrue(self.s.doc.objects.objects[0].properties['to_map'].startswith('../'))

    def test_door_tool_respects_a_locked_objects_layer(self):
        self.s.doc.objects.locked = True
        self.win.select_tool('door')
        QTimer.singleShot(300, lambda: QApplication.activeModalWidget() and QApplication.activeModalWidget().reject())
        self.click(self.at(4, 4))
        self.assertEqual(self.s.doc.objects.objects, [])
        self.assertIn('locked', self.win.statusBar().currentMessage())


    # --- projects, tabs, two-way doors, the World ------------------------------------------------------
    def make_pair(self):
        """house1 (9, 14) <-> overworld (5, 5), made with the door dialog. Returns (door, door back, overworld tab)."""
        self.make_overworld(with_return_door=False)
        self.win.select_tool('door')

        def pick(d):
            d.map_box.setCurrentIndex(d._index_of('overworld'))
            self.preview_click(d, 5, 5)
            d.ok_button.click()

        self.run_dialog(lambda: self.click(self.at(9, 14)), pick)
        overworld = self.s.tab_for(self.dir / 'overworld.json')
        self.assertIsNotNone(overworld)
        door, back = self.s.doc.objects.objects[0], overworld.doc.objects.objects[0]
        return door, back, overworld

    def test_project_and_world_json(self):
        ws = self.win.workspace
        self.assertEqual(ws.folder, self.dir)
        self.assertEqual(self.win.tab_bar.tabText(0), f'World ({self.dir.name})')
        world = json.loads((self.dir / 'world.json').read_text())   # written when the project opened
        self.assertEqual((world['cell_width'], world['cell_height']), (320, 240))   # house1's size: one screen
        self.assertEqual(world['maps'], [{'map': 'house1', 'x': 0, 'y': 0, 'width': 320, 'height': 240,
                                          'col': 0, 'row': 0}])
        self.make_overworld()
        ws.rescan()                                              # what the folder watcher does
        names = [name for name, _ in ws.maps()]
        self.assertEqual(names, ['house1', 'overworld'])         # settings.json isn't a map
        world = json.loads((self.dir / 'world.json').read_text())
        self.assertEqual([m['map'] for m in world['maps']], ['house1', 'overworld'])
        panel = self.win.project_panel
        texts = [panel.tree.topLevelItem(i).text(0) for i in range(panel.tree.topLevelItemCount())]
        self.assertEqual(texts, ['house1', 'overworld'])
        self.assertTrue(panel.tree.topLevelItem(0).font(0).bold())            # the map on screen
        panel.tree.itemActivated.emit(panel.tree.topLevelItem(1), 0)          # double-click opens it
        self.assertEqual(self.s.path, self.dir / 'overworld.json')
        self.assertEqual(self.win.tab_bar.count(), 3)

    def test_neighbouring_maps_show_around_the_map(self):
        from PyQt5.QtGui import QColor
        from mapeditor.model import MapDocument, Stamp, save_map
        from mapeditor.ui.map_canvas import NEIGHBOUR_MARGIN
        errors = self.catch_errors()
        ws, canvas, house = self.win.workspace, self.canvas, self.s.doc   # house1: 20 x 15 tiles, at (0, 0)
        for name, tile in (('east', 29), ('southwest', 30), ('far', 31)):
            doc = MapDocument.new(20, 15, 16, 16, self.dir / 'tileset.gif')
            doc.base.data = [tile] * doc.cell_count
            save_map(doc, self.dir / f'{name}.json')
        ws.rescan()
        self.assertEqual(canvas.neighbours, [])                  # new maps go in a row with gaps between
        self.assertEqual(canvas.origin, QPoint(0, 0))
        ws.move_map('east', 320, 0)
        ws.move_map('southwest', -320, 240)                      # only touches house1's bottom-left corner
        ws.move_map('far', 960, 0)                               # an empty cell away from house1
        self.assertEqual(sorted((n.name, n.dx, n.dy) for n in canvas.neighbours),
                         [('east', 320, 0), ('southwest', -320, 240)])
        cw, ch, m = canvas.cw, canvas.ch, NEIGHBOUR_MARGIN
        self.assertEqual(canvas.origin, QPoint(m * cw, 0))      # margins left, right and below; none above
        self.assertEqual((canvas.width(), canvas.height()), ((20 + 2 * m) * cw, (15 + m) * ch))

        # They're drawn greyed out; the corner with no map stays empty.
        image = canvas.grab().toImage()
        from mapeditor.ui import theme
        empty = QColor(theme.CANVAS_BG).rgb()
        self.assertNotEqual(image.pixel(self.at(21, 3)), empty)             # east
        self.assertNotEqual(image.pixel(self.at(-2, 16)), empty)            # southwest
        self.assertEqual(image.pixel(self.at(21, 16)), empty)               # nothing south-east
        self.assertEqual(errors, [])

        # Clicks still land on the right cells of this map.
        self.use(house.base, 'brush')
        self.s.set_stamp(Stamp.single(7))
        self.click(self.at(19, 0))
        self.assertEqual(self.cell(house.base, 19, 0), 7)
        # Over a neighbour the brush shows no preview (a click there paints nothing), and a click picks its tile.
        before = list(house.base.data)
        move(canvas, self.at(20, 0), Qt.NoButton)
        self.assertEqual(canvas._mockup(), ({}, []))
        self.assertEqual(self.win.value_label.text(), 'Tile 29 on Base  ·  click to pick it')
        canvas.grab()                                            # the cell to pick is outlined
        self.click(self.at(21, 3))
        self.assertEqual(house.base.data, before)
        self.assertEqual(self.s.stamp, Stamp.single(29))
        self.assertIn("Picked tile 29 from east's Base layer (cell 1, 3)", self.win.statusBar().currentMessage())
        self.click(self.at(19, 1))                               # and paints with it here
        self.assertEqual(self.cell(house.base, 19, 1), 29)

        # Hovering one says which map and cell it is; double-clicking opens it there.
        move(canvas, self.at(22, 4), Qt.NoButton)
        self.assertEqual(self.win.cell_label.text(), 'east: cell 2, 4 (double-click to open)')
        QTest.mouseDClick(canvas, Qt.LeftButton, Qt.NoModifier, self.at(22, 4))
        self.pump()
        self.assertEqual(self.s.path, self.dir / 'east.json')
        self.assertEqual([n.name for n in canvas.neighbours], ['house1'])   # house1, with the unsaved edit
        self.assertEqual(canvas.origin, QPoint(m * canvas.cw, 0))

        # View > Neighbouring Maps (N) turns it off.
        self.win.act_neighbours.trigger()
        self.assertEqual((canvas.neighbours, canvas.origin), ([], QPoint(0, 0)))
        self.assertEqual((canvas.width(), canvas.height()), (20 * canvas.cw, 15 * canvas.ch))
        self.win.act_neighbours.trigger()
        self.assertEqual([n.name for n in canvas.neighbours], ['house1'])
        self.assertEqual(errors, [])

    def test_pick_a_tile_from_a_neighbouring_map(self):
        from mapeditor.model import EMPTY_TILE, GridLayer, LayerKind, MapDocument, Stamp, save_map
        errors = self.catch_errors()
        ws, canvas, house = self.win.workspace, self.canvas, self.s.doc
        east = MapDocument.new(20, 15, 16, 16, self.dir / 'tileset.gif')
        east.base.data = [29] * east.cell_count
        east.detail.data[east.index(0, 2)] = 26
        roof = GridLayer('Roof', LayerKind.TILES, [EMPTY_TILE] * east.cell_count)
        roof.data[east.index(2, 2)] = 62
        east.layers.insert(east.layers.index(east.objects), roof)
        save_map(east, self.dir / 'east.json')
        shutil.copy(self.dir / 'tileset.gif', self.dir / 'other.gif')
        west = MapDocument.new(20, 15, 16, 16, self.dir / 'other.gif')
        west.base.data = [5] * west.cell_count
        save_map(west, self.dir / 'west.json')
        ws.rescan()
        ws.move_map('east', 320, 0)
        ws.move_map('west', -320, 0)
        self.assertEqual(sorted(n.name for n in canvas.neighbours), ['east', 'west'])
        message = self.win.statusBar().currentMessage

        # It picks the tile on top there, and selects the same layer here.
        self.use(house.base, 'brush')
        move(canvas, self.at(20, 2), Qt.NoButton)
        self.assertEqual(self.win.value_label.text(), 'Tile 26 on Detail  ·  click to pick it')
        self.click(self.at(20, 2))
        self.assertEqual(self.s.stamp, Stamp.single(26))
        self.assertIs(self.s.active_layer, house.detail)
        self.assertIs(canvas.tool, self.win.tools['brush'])
        self.assertIn("from east's Detail layer (cell 0, 2), and selected Detail here", message())
        self.click(self.at(19, 2))                               # painted on Detail, where it was
        self.assertEqual(self.cell(house.detail, 19, 2), 26)
        self.click(self.at(21, 3))                               # only Base there
        self.assertEqual((self.s.stamp, self.s.active_layer), (Stamp.single(29), house.base))

        # A tile layer this map doesn't have: the tile is picked, the active layer stays, and it says why.
        self.click(self.at(22, 2))
        self.assertEqual((self.s.stamp, self.s.active_layer), (Stamp.single(62), house.base))
        self.assertIn("no layer called 'Roof'", message())
        house_roof = GridLayer('Roof', LayerKind.TILES, [EMPTY_TILE] * house.cell_count)
        house.layers.insert(house.layers.index(house.objects), house_roof)
        self.s.layersChanged.emit()
        self.click(self.at(22, 2))
        self.assertIs(self.s.active_layer, house_roof)

        # A layer hidden on the neighbour isn't drawn there, so the tile under it is picked.
        east_doc = next(n.doc for n in canvas.neighbours if n.name == 'east')
        east_doc.detail.visible = False
        self.click(self.at(20, 2))
        self.assertEqual((self.s.stamp, self.s.active_layer), (Stamp.single(29), house.base))
        east_doc.detail.visible = True

        # From Collision or Objects too. Right-click picks with any tool; Select keeps its left click.
        self.use(house.collision, 'brush')
        self.click(self.at(20, 2))
        self.assertEqual((self.s.stamp, self.s.active_layer), (Stamp.single(26), house.detail))
        self.use(house.objects, 'select')
        self.click(self.at(21, 5))
        self.assertIs(self.s.active_layer, house.objects)
        self.click(self.at(21, 5), Qt.RightButton)
        self.assertEqual((self.s.stamp, self.s.active_layer), (Stamp.single(29), house.base))

        # A map with another tileset: its tile numbers would be other pictures here, so nothing is picked.
        self.use(house.detail, 'brush')
        self.click(self.at(-1, 0))
        self.assertEqual((self.s.stamp, self.s.active_layer), (Stamp.single(29), house.detail))
        self.assertIn('another tileset', message())
        self.assertEqual(errors, [])

    def test_tabs_each_have_their_own_history(self):
        self.make_overworld()
        house1 = self.s.tab
        self.assertTrue(self.win.open_path(self.dir / 'overworld.json'))
        overworld = self.s.tab
        self.assertIsNot(overworld, house1)
        self.assertEqual([self.win.tab_bar.tabText(i) for i in range(3)], [f'World ({self.dir.name})', 'house1',
                                                                          'overworld'])
        self.use(self.s.doc.base, 'brush')
        self.s.select_tile(5)
        self.click(self.at(1, 1))
        self.assertEqual(self.cell(self.s.doc.base, 1, 1), 5)
        self.assertEqual(self.win.tab_bar.tabText(2), 'overworld *')
        self.assertFalse(house1.dirty)
        self.win.tab_bar.setCurrentIndex(1)                      # back to house1
        self.assertIs(self.s.tab, house1)
        self.assertFalse(self.win.act_undo.isEnabled())          # house1 has nothing to undo
        self.assertIn('house1', self.win.windowTitle())
        self.win.cycle_tab(1)                                    # Ctrl+Tab
        self.assertIs(self.s.tab, overworld)
        self.assertTrue(self.win.act_undo.isEnabled())
        self.win.act_undo.trigger()
        self.assertEqual(overworld.doc.base.data[overworld.doc.index(1, 1)], 29)
        self.assertTrue(self.win.open_path(self.dir / 'house1.json'))   # already open: just shows it
        self.assertEqual(len(self.s.tabs), 2)
        self.assertIs(self.s.tab, house1)
        self.assertTrue(self.win.close_tab(overworld))
        self.assertEqual(self.s.tabs, [house1])
        self.assertTrue(self.win.close_tab())                    # the last tab becomes a new untitled map
        self.assertEqual(len(self.s.tabs), 1)
        self.assertIsNone(self.s.path)

    def tab_menu(self, index, choice=None):
        """Right-click tab `index` and pick `choice` from its menu (None: just close it). Returns which of the menu's
        items were enabled, by text."""
        found, errors = {}, []

        def poke(tries=0):
            menu = QApplication.activePopupWidget()
            if menu is None:
                if tries < 100:
                    QTimer.singleShot(10, lambda: poke(tries + 1))
                else:
                    errors.append(AssertionError('the tab menu did not open'))
                return
            actions = {a.text(): a for a in menu.actions() if a.text()}
            found.update({text: a.isEnabled() for text, a in actions.items()})
            menu.close()
            if choice is not None:
                actions[choice].trigger()

        QTimer.singleShot(0, poke)
        self.win._tab_menu(self.win.tab_bar.tabRect(index).center())
        self.pump(10)
        if errors:
            raise errors[0]
        return found

    def test_tab_menu_closes_tabs_on_either_side_or_all_others_but_never_the_world(self):
        from mapeditor.model import MapDocument, save_map
        for name in ('a', 'b', 'c'):
            save_map(MapDocument.new(10, 10, 16, 16, self.dir / 'tileset.gif'), self.dir / f'{name}.json')
            self.assertTrue(self.win.open_path(self.dir / f'{name}.json'))
        house1, a, b, c = self.s.tabs
        bar = self.win.tab_bar
        titles = lambda: [bar.tabText(i).split(' (')[0] for i in range(bar.count())]
        self.assertEqual(titles(), ['World', 'house1', 'a', 'b', 'c'])

        # The World tab: nothing to its left, and it can't close itself.
        self.assertEqual(self.tab_menu(0), {'Close': False, 'Close Others': True, 'Close All to the Left': False,
                                            'Close All to the Right': True})
        self.assertEqual(self.tab_menu(4), {'Close': True, 'Close Others': True, 'Close All to the Left': True,
                                            'Close All to the Right': False})

        self.assertIs(self.s.tab, c)
        self.tab_menu(3, 'Close All to the Right')               # on b: c closes, and b takes its place on screen
        self.assertEqual(self.s.tabs, [house1, a, b])
        self.assertIs(self.s.tab, b)
        self.assertEqual(titles(), ['World', 'house1', 'a', 'b'])
        self.assertEqual(bar.currentIndex(), 3)

        self.win.show_tab(a)                                     # unsaved changes in a
        self.use(self.s.doc.base, 'brush')
        self.s.select_tile(5)
        self.click(self.at(1, 1))
        self.assertTrue(a.dirty)
        self.win.show_tab(b)
        asked = []
        original = QMessageBox.question
        self.addCleanup(setattr, QMessageBox, 'question', original)
        QMessageBox.question = lambda *args, **kw: asked.append(args[2]) or QMessageBox.Cancel
        self.tab_menu(3, 'Close All to the Left')                # asks about a only; Cancel closes nothing
        self.assertEqual(asked, ['Save the changes to a.json?'])
        self.assertEqual(self.s.tabs, [house1, a, b])
        QMessageBox.question = lambda *args, **kw: QMessageBox.Discard
        self.tab_menu(3, 'Close All to the Left')
        self.assertEqual(self.s.tabs, [b])
        self.assertEqual(titles(), ['World', 'b'])

        # Close Others while the World is on screen: it stays there, with the kept map behind it.
        self.assertTrue(self.win.open_path(self.dir / 'c.json'))
        c = self.s.tab
        self.win.show_world()
        self.tab_menu(1, 'Close Others')
        self.assertEqual(self.s.tabs, [b])
        self.assertIs(self.s.tab, b)
        self.assertTrue(self.win.in_world)
        self.assertEqual(bar.currentIndex(), 0)
        self.assertIs(self.s.undo_group.activeStack(), self.win.workspace.world_undo)

        # From the World tab, closing every map leaves a new untitled one, as closing the last tab does.
        self.tab_menu(0, 'Close Others')
        self.assertEqual(len(self.s.tabs), 1)
        self.assertIsNone(self.s.path)
        self.assertEqual(titles(), ['World', self.s.tab.title])
        self.assertTrue(self.win.in_world)

    def test_two_way_door_adds_its_door_back_and_undoes_together(self):
        door, back, overworld = self.make_pair()
        house1 = self.s.tab
        self.assertIsNot(house1, overworld)                      # the other map opened in the background
        self.assertEqual(door.properties, {'to_map': 'overworld', 'to_x': 5, 'to_y': 6, 'facing': 'down'})
        self.assertEqual((back.name, back.x, back.y, back.width, back.height), ('door_to_house1', 80, 80, 16, 16))
        self.assertEqual(back.properties, {'to_map': 'house1', 'to_x': 9, 'to_y': 13, 'facing': 'up'})
        self.assertIn('door back in overworld', self.win.statusBar().currentMessage())
        self.assertTrue(overworld.dirty)
        found = self.win.workspace.link_for(house1, door)
        self.assertEqual((found.status, found.partner), ('paired', back))
        self.assertEqual(self.canvas._door_label(door)[0], '⇄ overworld')
        self.s.undo.undo()                                       # one undo removes both doors
        self.assertEqual((house1.doc.objects.objects, overworld.doc.objects.objects), ([], []))
        self.s.undo.redo()
        self.assertEqual((house1.doc.objects.objects, overworld.doc.objects.objects), ([door], [back]))
        self.win.show_tab(overworld)                             # undoing on the other map undoes both too
        self.s.undo.undo()
        self.assertEqual((house1.doc.objects.objects, overworld.doc.objects.objects), ([], []))
        self.assertFalse(house1.dirty)

    def test_moving_or_deleting_a_door_keeps_its_door_back_in_step(self):
        from mapeditor.ui.commands import ChangeObjectCommand
        door, back, overworld = self.make_pair()
        before = door.state()
        self.s.push(ChangeObjectCommand(self.s, door, before, {**before, 'x': 160}, 'Move door'))
        self.assertEqual((back.properties['to_x'], back.properties['to_y']), (10, 13))   # arrives in front of it
        self.s.undo.undo()
        self.assertEqual((door.x, back.properties['to_x']), (144, 9))
        self.s.select(door)
        self.win.delete_selected()
        self.assertEqual((self.s.doc.objects.objects, overworld.doc.objects.objects), ([], []))
        self.assertEqual(self.win.statusBar().currentMessage(), 'Also deleted its door back in overworld.')
        self.s.undo.undo()
        self.assertEqual((self.s.doc.objects.objects, overworld.doc.objects.objects), ([door], [back]))
        # Deleting the door back from its own map takes this door with it as well.
        self.win.show_tab(overworld)
        self.s.select(back)
        self.win.delete_selected()
        self.assertEqual(self.s.tab_for(self.dir / 'house1.json').doc.objects.objects, [])

    def test_entrances_from_other_maps_and_adding_the_door_back(self):
        self.make_overworld()                                    # its door leads to house1 (9, 13), nothing back
        self.win.workspace.rescan()
        entrances = self.canvas.entrances()
        self.assertEqual([(l.source_name, l.door.name, l.status) for l in entrances],
                         [('overworld', 'house1_door', 'no_back')])
        self.assertIs(self.canvas.entrance_at(9, 13), entrances[0])
        self.assertEqual(self.canvas._entrance_text(entrances[0]), 'from overworld · no door back')
        self.canvas.grab()                                       # paints the marker
        rows = self.win.door_rows()
        self.assertEqual([(r.label, r.leads, r.incoming, r.missing_back) for r in rows],
                         [('house1_door', '← from overworld', True, True)])
        # Double-clicking the entrance goes to the door that leads here.
        self.use(self.s.doc.objects, 'select')
        QTest.mouseDClick(self.canvas, Qt.LeftButton, Qt.NoModifier, self.at(9, 13))
        self.pump()
        self.assertEqual(self.s.path, self.dir / 'overworld.json')
        self.assertEqual(self.s.selected.name, 'house1_door')
        self.win.show_tab(self.s.tab_for(self.dir / 'house1.json'))

        def add_back(d):
            self.assertIn('no door back', d.table.item(0, 2).text())
            d.table.selectRow(0)
            self.assertTrue(d.back_button.isEnabled())
            self.assertFalse(d.edit_button.isEnabled())          # it's on another map
            d.back_button.click()

        self.run_dialog(self.win.show_door_report, add_back)
        house1 = self.s.tab
        added = house1.doc.objects.objects
        self.assertEqual([(o.x, o.y, o.properties['to_map']) for o in added], [(144, 208, 'overworld')])
        overworld = self.s.tab_for(self.dir / 'overworld.json')
        house1_door = overworld.doc.objects.objects[0]
        self.assertEqual(house1_door.properties['to_y'], 14)     # moved in front of the new door back
        self.assertEqual(self.win.workspace.link_for(house1, added[0]).status, 'paired')
        self.assertEqual(self.canvas.entrances()[0].status, 'paired')
        self.s.undo.undo()                                       # both changes go together
        self.assertEqual((added, house1_door.properties['to_y']), ([], 13))

    def test_world_view(self):
        self.make_overworld()
        ws, world = self.win.workspace, self.win.world
        ws.rescan()
        self.win.act_world.trigger()
        self.assertTrue(self.win.in_world)
        self.assertEqual(self.win.tab_bar.currentIndex(), 0)
        self.assertIs(self.stack_widget(), world)
        self.assertFalse(self.win.act_check_doors.isEnabled())   # map actions are off in the World
        self.assertIs(self.s.undo_group.activeStack(), ws.world_undo)
        self.assertEqual(sorted(world.items_by_name), ['house1', 'overworld'])
        self.assertEqual(world.items_by_name['overworld'].pos().y(), 480)   # in a free cell, a row below house1
        world.grab()                                             # renders maps, seams, links and names
        item = world.items_by_name['overworld']
        world.snapping = True
        item.setPos(330, 7)                                      # dropped near the cell right of house1...
        world.snapping = False
        self.assertEqual((item.pos().x(), item.pos().y()), (320, 0))   # ...snaps into it
        world.moved(item)
        saved = {m['map']: (m['x'], m['y']) for m in json.loads((self.dir / 'world.json').read_text())['maps']}
        self.assertEqual(saved, {'house1': (0, 0), 'overworld': (320, 0)})
        from mapeditor.model.project import seams
        self.assertEqual(len(seams(ws.placements())), 1)
        world.grab()
        self.win.act_undo.trigger()                              # world moves have their own undo
        self.assertEqual(item.pos().y(), 480)
        saved = {m['map']: (m['x'], m['y']) for m in json.loads((self.dir / 'world.json').read_text())['maps']}
        self.assertEqual(saved['overworld'], (0, 480))
        world.openRequested.emit(self.dir / 'overworld.json')    # what double-clicking a map does
        self.assertFalse(self.win.in_world)
        self.assertEqual(self.s.path, self.dir / 'overworld.json')
        self.assertTrue(self.win.act_check_doors.isEnabled())

    def test_world_grid(self):
        from mapeditor.model.project import seams
        self.make_overworld()                                    # 480 x 320 px: 2 x 2 cells of 320 x 240
        ws, world = self.win.workspace, self.win.world
        ws.rescan()
        self.win.act_world.trigger()
        item = world.items_by_name['overworld']

        def saved():
            data = json.loads((self.dir / 'world.json').read_text())
            return {m['map']: (m['x'], m['y'], m.get('col'), m.get('row')) for m in data['maps']}

        self.assertEqual(saved()['overworld'], (0, 480, 0, 2))
        self.assertEqual(world.cell_of(item), (0, 2))
        self.assertIn('2 x 2 cells', item.toolTip())
        world.snapping = True
        item.setPos(500, 200)                                    # a drag snaps cell to cell
        world.snapping = False
        self.assertEqual((item.pos().x(), item.pos().y()), (640, 240))
        world.moved(item)
        self.assertEqual(saved()['overworld'], (640, 240, 2, 1))

        # A map off the grid (an old world.json, or Shift-dragged): no col/row; Snap All puts it in a free cell.
        ws.move_map('overworld', 170, 30)
        self.assertIsNone(world.cell_of(item))
        self.assertEqual(saved()['overworld'], (170, 30, None, None))
        world.grab()                                             # orange border, "off grid" tag, the note at the top
        self.win.act_snap_all.trigger()
        self.assertEqual(saved()['overworld'], (320, 0, 1, 0))  # (0, 0) is house1's
        self.assertEqual(self.win.statusBar().currentMessage(), 'Moved 1 map onto the grid (Ctrl+Z puts them back).')
        self.assertEqual(len(seams(ws.placements())), 1)         # now house1's neighbour
        self.win.act_undo.trigger()
        self.assertEqual(saved()['overworld'], (170, 30, None, None))
        self.win.act_redo.trigger()

        # A new cell size: maps keep their col and row.
        ws.set_cell((256, 224))
        data = json.loads((self.dir / 'world.json').read_text())
        self.assertEqual((data['cell_width'], data['cell_height']), (256, 224))
        self.assertEqual(saved(), {'house1': (0, 0, 0, 0), 'overworld': (256, 0, 1, 0)})
        self.win.act_undo.trigger()
        self.assertEqual(ws.cell(), (320, 240))
        self.assertEqual(saved()['overworld'], (320, 0, 1, 0))

        # Hovering an empty cell highlights it; double-clicking it asks for a new map there.
        world.fit()
        self.pump()
        west = world.mapFromScene(-160, 120)                     # the middle of cell (-1, 0)
        QApplication.sendEvent(world.viewport(), QMouseEvent(QEvent.MouseMove, west, Qt.NoButton, Qt.NoButton,
                                                             Qt.NoModifier))
        self.assertEqual(world.hover_cell, (-1, 0))
        world.grab()
        on_house1 = world.mapFromScene(160, 120)
        QApplication.sendEvent(world.viewport(), QMouseEvent(QEvent.MouseMove, on_house1, Qt.NoButton, Qt.NoButton,
                                                             Qt.NoModifier))
        self.assertIsNone(world.hover_cell)                      # not an empty cell
        asked = []
        world.newMapRequested.disconnect(self.win.new_map_at)
        world.newMapRequested.connect(lambda col, row: asked.append((col, row)))
        QTest.mouseDClick(world.viewport(), Qt.LeftButton, Qt.NoModifier, west)
        self.assertEqual(asked, [(-1, 0)])

        def name_it(d):
            self.assertEqual(d.windowTitle(), 'New Map in Cell (-1, 0)')
            self.assertEqual((d.width.value(), d.height.value()), (20, 15))   # fills the cell
            d.name.setText('west')
            d._accept()

        self.run_dialog(lambda: self.win.new_map_at(-1, 0), name_it)
        self.assertEqual(self.s.path, self.dir / 'west.json')
        self.assertEqual(saved()['west'], (-320, 0, -1, 0))
        self.assertIn(('west', 'house1', 0, 0, 0, 240), seams(ws.placements()))
        self.win.act_world.trigger()
        world.scale(0.01, 0.01)                                  # far out: no grid lines or labels
        world.grab()

    def test_tooltips_on_the_map(self):
        """Resting the mouse on the map sends a tooltip event (a QHelpEvent, which has no modifiers()).
        With Door Links on, the canvas answers it: a tip on an entrance marker, nothing elsewhere."""
        import sys
        from PyQt5.QtGui import QHelpEvent
        from PyQt5.QtWidgets import QToolTip
        errors = []                                              # exceptions inside Qt event handlers land here
        hook = sys.excepthook
        sys.excepthook = lambda kind, error, trace: errors.append(error)
        self.addCleanup(setattr, sys, 'excepthook', hook)
        self.make_pair()                                         # overworld's door back brings the player to house1
        self.assertTrue(self.s.show_links)                       # on by default
        entrance = self.win.workspace.incoming(self.s.tab)[0]

        def tip(cx, cy):
            point = self.at(cx, cy)
            QApplication.sendEvent(self.canvas, QHelpEvent(QEvent.ToolTip, point, self.canvas.mapToGlobal(point)))
            self.pump()
            return QToolTip.text() if QToolTip.isVisible() else ''

        self.assertEqual(tip(0, 0), '')
        self.assertIn("Entrance: door 'door_to_house1' on overworld brings the player here.",
                      tip(entrance.link.x, entrance.link.y))
        self.assertEqual(errors, [])

    def fake_trash(self, works=True):
        """Swap the system trash for a folder in the test directory (a real trash would get our test files)."""
        from unittest import mock
        trash = self.dir / '.trash'
        trash.mkdir(exist_ok=True)

        def move(path):
            if works:
                Path(path).rename(trash / Path(path).name)
            return works

        patcher = mock.patch('mapeditor.ui.workspace.move_to_trash', side_effect=move)
        patcher.start()
        self.addCleanup(patcher.stop)
        return trash

    def world_maps(self):
        return {m['map']: (m['x'], m['y']) for m in json.loads((self.dir / 'world.json').read_text())['maps']}

    def test_delete_map(self):
        door, back, overworld = self.make_pair()                 # house1 <-> overworld; overworld's side is unsaved
        house1 = self.s.tab_for(self.dir / 'house1.json')
        ws, world = self.win.workspace, self.win.world
        trash = self.fake_trash()
        path = self.dir / 'overworld.json'
        on_disk = path.read_bytes()
        ws.rescan()                                              # what the folder watcher does
        self.win.act_world.trigger()
        where = self.world_maps()['overworld']
        self.assertEqual(ws.delete_map(path), 'overworld is open: close its tab first.')   # the window does that

        # Delete on the selected map asks first. Cancel leaves everything alone.
        world.items_by_name['overworld'].setSelected(True)
        asked = []

        def cancel(d):
            asked.append((d.text(), d.informativeText()))
            d.reject()

        self.run_dialog(lambda: QTest.keyClick(world, Qt.Key_Delete), cancel)
        question, details = asked[0]
        self.assertEqual(question, 'Delete the map overworld?')
        self.assertIn('overworld.json goes to the trash', details)
        self.assertIn('Its unsaved changes are lost.', details)          # the door back made by make_pair
        self.assertIn('1 door on other maps leads here.', details)
        self.assertIn('house1: door_to_overworld', details)
        self.assertTrue(path.is_file())
        self.assertIs(self.s.tab_for(path), overworld)

        def delete(d):
            next(b for b in d.buttons() if b.text() == 'Delete Map').click()

        self.run_dialog(lambda: world.deleteRequested.emit(path), delete)   # right-click > Delete overworld...
        self.assertFalse(path.exists())
        self.assertEqual((trash / 'overworld.json').read_bytes(), on_disk)
        self.assertIsNone(self.s.tab_for(path))                         # its tab is closed
        self.assertNotIn('overworld', world.items_by_name)
        self.assertNotIn('overworld', self.world_maps())
        self.assertNotIn('overworld', [name for name, _ in ws.maps()])
        self.assertEqual(ws.link_for(house1, door).status, 'broken')    # house1's door now leads nowhere
        self.assertEqual(self.win.statusBar().currentMessage(),
                         'Deleted overworld: overworld.json is in the trash. Ctrl+Z brings it back.')
        self.assertTrue(self.win.in_world)
        world.grab()                                                    # the broken door's red dot

        self.win.act_undo.trigger()                                     # the file and its cell come back
        self.assertEqual(path.read_bytes(), on_disk)
        self.assertEqual(self.world_maps()['overworld'], where)
        self.assertIn('overworld', world.items_by_name)
        self.assertEqual(ws.link_for(house1, door).status, 'no_back')   # the unsaved door back is gone
        self.win.act_redo.trigger()
        self.assertFalse(path.exists())
        self.assertNotIn('overworld', self.world_maps())
        self.win.act_undo.trigger()
        self.assertTrue(path.is_file())

    def test_delete_map_without_a_trash(self):
        self.make_overworld()
        self.win.workspace.rescan()
        self.fake_trash(works=False)
        path = self.dir / 'overworld.json'
        answers = []
        original = QMessageBox.question
        QMessageBox.question = lambda *a: answers.pop(0)
        self.addCleanup(setattr, QMessageBox, 'question', original)

        def delete(d):
            next(b for b in d.buttons() if b.text() == 'Delete Map').click()

        answers.append(QMessageBox.Cancel)                              # "Delete it for good?" No.
        self.run_dialog(lambda: self.win.delete_map(path), delete)
        self.assertTrue(path.is_file())
        self.assertEqual(self.win.workspace.world_undo.count(), 0)     # nothing to undo
        answers.append(QMessageBox.Yes)
        self.run_dialog(lambda: self.win.delete_map(path), delete)
        self.assertFalse(path.exists())
        self.assertEqual(self.win.statusBar().currentMessage(),
                         'Deleted overworld. Ctrl+Z brings it back until you close the editor.')
        self.win.act_undo.trigger()
        self.assertTrue(path.is_file())

    def test_delete_the_map_on_screen(self):
        """World > Delete Map with a map tab on screen deletes that map; it's the only tab, so an untitled one stays."""
        self.fake_trash()
        path = self.dir / 'house1.json'
        self.assertEqual(self.s.path, path)

        def delete(d):
            next(b for b in d.buttons() if b.text() == 'Delete Map').click()

        self.run_dialog(self.win.act_delete_map.trigger, delete)
        self.assertFalse(path.exists())
        self.assertEqual(len(self.s.tabs), 1)
        self.assertIsNone(self.s.path)
        self.assertTrue(self.win.in_world)
        self.assertEqual(self.world_maps(), {})
        self.win.act_delete_map.trigger()                               # nothing selected in the World
        self.assertIn('Select a map in the World tab', self.win.statusBar().currentMessage())

    def stack_widget(self):
        return self.win.stack.currentWidget()

    def test_save_all_and_restoring_the_open_tabs(self):
        from mapeditor.ui.main_window import MainWindow
        door, back, overworld = self.make_pair()
        self.assertTrue(self.win.save_all())
        self.assertFalse(any(t.dirty for t in self.s.tabs))
        saved = json.loads((self.dir / 'overworld.json').read_text())
        objects = next(l for l in saved['layers'] if l['kind'] == 'objects')['objects']
        self.assertEqual([o['name'] for o in objects], ['door_to_house1'])
        self.win.show_tab(overworld)
        self.win.close()                                         # remembers the project and its tabs
        again = MainWindow(PROJECT)
        self.addCleanup(again.deleteLater)
        self.addCleanup(again.close)
        again.show()
        again.restore_last_session()
        self.assertEqual(again.workspace.folder, self.dir)
        self.assertEqual([t.path for t in again.session.tabs], [self.dir / 'house1.json', self.dir / 'overworld.json'])
        self.assertEqual(again.session.path, self.dir / 'overworld.json')
        found = again.workspace.link_for(again.session.tab, again.session.doc.objects.objects[0])
        self.assertEqual(found.status, 'paired')

    def test_new_map_goes_in_the_project(self):
        warnings = []
        original = QMessageBox.warning
        QMessageBox.warning = lambda parent, title, text, *a: warnings.append(text)
        self.addCleanup(setattr, QMessageBox, 'warning', original)

        def name_it(d):
            self.assertEqual(d.name.text(), 'map1')
            d.name.setText('house1')                             # taken
            d._accept()
            self.assertEqual(warnings, ['There is already a map called house1.'])
            d.name.setText('../escape')
            d._accept()
            self.assertIn('Use letters', warnings[-1])
            self.assertTrue(d.isVisible())
            d.name.setText('caves/cave1')
            d._accept()

        self.run_dialog(self.win.new_map, name_it)
        path = self.dir / 'caves' / 'cave1.json'
        self.assertTrue(path.is_file())
        self.assertEqual(self.s.path, path)
        self.assertEqual(len(self.s.tabs), 2)
        self.assertIn('caves/cave1', [name for name, _ in self.win.workspace.maps()])
        world = json.loads((self.dir / 'world.json').read_text())
        self.assertIn('caves/cave1', [m['map'] for m in world['maps']])

    # --- hover mockups ------------------------------------------------------------------------------
    def hover(self, point):
        QApplication.sendEvent(self.canvas, QMouseEvent(QEvent.MouseMove, point, Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        self.pump()

    def unhover(self):
        QApplication.sendEvent(self.canvas, QEvent(QEvent.Leave))
        self.pump()

    def snapshot(self):
        return self.canvas.grab().toImage()

    def test_brush_mockup_looks_exactly_like_the_painted_result(self):
        from mapeditor.model import Stamp
        doc = self.s.doc
        self.s.set_view_option('play_animations', False)    # identical frames in both screenshots
        self.s.set_active_layer(doc.base)
        self.win.layers_panel.add_layer()                   # a layer above Base covers one of the cells
        self.s.active_layer.data[doc.index(11, 8)] = 26
        self.s.notify_cells()
        self.use(doc.base, 'brush')
        self.s.set_stamp(Stamp(2, 1, (5, 4)))
        self.unhover()
        before = self.snapshot()
        self.hover(self.at(10, 8))
        mockup = self.snapshot()
        self.assertNotEqual(mockup, before)
        self.click(self.at(10, 8))
        self.assertEqual((self.cell(doc.base, 10, 8), self.cell(doc.base, 11, 8)), (5, 4))
        self.assertEqual(mockup, self.snapshot())           # pixel for pixel, the layer above included
        self.unhover()
        self.s.undo.undo()
        self.assertEqual(self.snapshot(), before)           # and nothing is left behind

    def test_fill_and_rectangle_mockups(self):
        base = self.s.doc.base
        self.s.set_view_option('play_animations', False)
        self.use(base, 'fill')
        self.s.select_tile(4)
        self.hover(self.at(8, 8))
        mockup = self.snapshot()                            # the whole area the fill would cover
        self.click(self.at(8, 8))
        self.assertEqual(self.cell(base, 15, 12), 4)
        self.assertEqual(mockup, self.snapshot())

        self.use(base, 'rect')
        self.s.select_tile(5)
        QTest.mousePress(self.canvas, Qt.LeftButton, Qt.NoModifier, self.at(3, 3))
        move(self.canvas, self.at(6, 5))
        self.pump()
        dragging = self.snapshot()
        QTest.mouseRelease(self.canvas, Qt.LeftButton, Qt.NoModifier, self.at(6, 5))
        self.pump()
        self.assertEqual({self.cell(base, x, y) for x in range(3, 7) for y in range(3, 6)}, {5})
        self.unhover()                                      # drop the hover outline, keep the placed tiles
        inside = self.canvas.cell_rect(3, 3, 4, 3).adjusted(3, 3, -3, -3)   # inside the drag outline
        self.assertEqual(dragging.copy(inside), self.snapshot().copy(inside))

    def test_collision_and_tile_object_mockups(self):
        self.s.set_view_option('play_animations', False)
        self.use(self.s.doc.collision, 'brush')             # paints Solid
        self.hover(self.at(10, 10))
        mockup = self.snapshot()
        self.click(self.at(10, 10))
        self.assertEqual(mockup, self.snapshot())

        self.use(self.s.doc.objects, 'brush')
        self.s.select_tile(26)
        self.unhover()
        before = self.snapshot()
        self.hover(self.at(12, 5))
        mockup = self.snapshot()
        self.click(self.at(12, 5))
        inside = self.canvas.cell_rect(12, 5).adjusted(4, 4, -4, -4)
        self.assertNotEqual(mockup.copy(inside), before.copy(inside))
        self.assertEqual(mockup.copy(inside), self.snapshot().copy(inside))

    def test_no_mockup_on_a_locked_layer(self):
        base = self.s.doc.base
        self.s.set_view_option('play_animations', False)
        self.use(base, 'brush')
        self.s.select_tile(5)
        base.locked = True
        self.unhover()
        before = self.snapshot()
        self.hover(self.at(14, 10))
        inside = self.canvas.cell_rect(14, 10).adjusted(4, 4, -4, -4)
        self.assertEqual(before.copy(inside), self.snapshot().copy(inside))

    def test_fill_mockup_is_computed_once_per_cell(self):
        from unittest import mock
        from mapeditor.model.edits import flood_changes
        self.use(self.s.doc.base, 'fill')
        self.s.select_tile(4)
        with mock.patch('mapeditor.ui.tools.flood_changes', wraps=flood_changes) as flood:
            self.hover(self.at(8, 8))
            self.hover(self.at(8, 8, 0.2, 0.8))             # same cell, different pixel
            for _ in range(5):
                self.canvas.repaint()                       # animation frames repaint all the time
            self.assertEqual(flood.call_count, 1)
            self.click(self.at(8, 8))                       # the fill itself, then one preview of the new map
            self.canvas.repaint()
            self.assertEqual(flood.call_count, 3)


if __name__ == '__main__':
    unittest.main()
