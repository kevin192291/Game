"""The project model: world.json and the geometry the World view and the game use."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from mapeditor.model.project import (DEFAULT_CELL, FORMAT_NAME, Placement, Project, WorldFormatError, align_to_grid,
                                     cell_at, cell_of, default_cell, nearest_free_cell, occupied_cells, overlapping,
                                     neighbours, regrid, seams, snap, snap_to_cell, span)

ROOM = (320, 240)


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_a_folder_without_world_json_is_an_empty_project(self):
        project = Project.load(self.dir)
        self.assertEqual((project.folder, project.name, project.positions), (self.dir, self.dir.name, {}))
        self.assertTrue(project.needs_saving({}))       # no file yet

    def test_new_maps_go_in_free_cells_in_a_row_below_the_others(self):
        project = Project.load(self.dir)
        first = project.placements({'house1': ROOM, 'house1-room2': ROOM})
        self.assertEqual(project.cell, ROOM)                     # the grid is decided by the maps
        # An empty cell between them, so they aren't neighbours until you put them side by side.
        self.assertEqual(first, [Placement('house1', 0, 0, *ROOM), Placement('house1-room2', 640, 0, *ROOM)])
        project.move('house1-room2', 320, 0)
        later = project.placements({'house1': ROOM, 'house1-room2': ROOM, 'cave': (160, 160), 'field': (640, 240)})
        # One empty row below everything placed so far, then left to right with an empty cell between.
        self.assertEqual(later[0], Placement('cave', 0, 480, 160, 160))
        self.assertEqual(later[1], Placement('field', 640, 480, 640, 240))
        # A map whose file went away is left out but keeps its spot.
        self.assertEqual([p.name for p in project.placements({'house1': ROOM})], ['house1'])
        self.assertIn('house1-room2', project.positions)

    def test_save_and_load_round_trip(self):
        project = Project.load(self.dir)
        sizes = {'house1': ROOM, 'house1-room2': ROOM}
        project.placements(sizes)
        project.move('house1-room2', 320, 0)
        project.save(sizes)
        text = project.path.read_text()
        self.assertEqual(text.count('\n    {"map"'), 2)    # one map per line: easy to read and to diff
        data = json.loads(text)
        self.assertEqual((data['format'], data['version'], data['name']), (FORMAT_NAME, 1, self.dir.name))
        self.assertEqual((data['cell_width'], data['cell_height']), ROOM)
        self.assertEqual(data['maps'][1], {'map': 'house1-room2', 'x': 320, 'y': 0, 'width': 320, 'height': 240,
                                           'col': 1, 'row': 0})
        again = Project.load(self.dir)
        self.assertEqual((again.positions, again.sizes, again.cell), (project.positions, sizes, ROOM))
        self.assertFalse(again.needs_saving(sizes))
        self.assertTrue(again.needs_saving({'house1': ROOM, 'house1-room2': (640, 240)}))   # resized
        self.assertTrue(again.needs_saving({**sizes, 'cave': ROOM}))                        # a new map
        self.assertFalse((self.dir / 'world.json.tmp').exists())

    def test_bad_world_files_are_reported(self):
        cases = {
            '{"maps": [': 'not valid JSON',
            '[1, 2]': 'not a world file',
            '{"version": 99, "maps": []}': 'world format 99',
            '{"maps": [{"x": 1}]}': 'needs a "map" name',
            '{"maps": [{"map": "a", "x": 1.5}]}': 'whole numbers',
            '{"maps": [{"map": "a", "x": true}]}': 'whole numbers',
            '{"cell_width": 0, "cell_height": 240, "maps": []}': 'cell_width and cell_height',
            '{"cell_width": 320, "maps": []}': 'cell_width and cell_height',
            '{"cell_width": 320.5, "cell_height": 240, "maps": []}': 'cell_width and cell_height',
        }
        for text, message in cases.items():
            (self.dir / 'world.json').write_text(text)
            with self.subTest(text=text), self.assertRaises(WorldFormatError) as caught:
                Project.load(self.dir)
            self.assertIn(message, str(caught.exception))

    def test_a_named_project(self):
        (self.dir / 'world.json').write_text('{"name": "Kanto", "maps": [{"map": "a", "x": 16, "y": 32}]}')
        project = Project.load(self.dir)
        self.assertEqual((project.name, project.positions), ('Kanto', {'a': (16, 32)}))

    def test_a_world_file_without_a_grid_gets_one_and_keeps_its_positions(self):
        """world.json from before the grid: nothing moves, the maps off the grid just have no col/row."""
        (self.dir / 'world.json').write_text('{"maps": [{"map": "house1", "x": 160, "y": -176, "width": 320, '
                                             '"height": 240}, {"map": "cave", "x": 640, "y": 0}]}')
        project = Project.load(self.dir)
        sizes = {'house1': ROOM, 'cave': ROOM}
        self.assertIsNone(project.cell)
        self.assertTrue(project.needs_saving(sizes))             # to write the grid
        project.save(sizes)
        self.assertFalse(project.needs_saving(sizes))
        data = json.loads(project.path.read_text())
        self.assertEqual((data['cell_width'], data['cell_height']), ROOM)
        self.assertEqual(data['maps'], [
            {'map': 'cave', 'x': 640, 'y': 0, 'width': 320, 'height': 240, 'col': 2, 'row': 0},
            {'map': 'house1', 'x': 160, 'y': -176, 'width': 320, 'height': 240},                 # off the grid
        ])
        project.cell = (256, 224)                                 # a changed grid needs writing too
        self.assertTrue(project.needs_saving(sizes))


class GeometryTests(unittest.TestCase):
    def test_seams_where_maps_touch(self):
        a = Placement('a', 0, 0, 320, 240)
        b = Placement('b', 320, 80, 320, 240)          # to the right, shifted down
        c = Placement('c', 0, 240, 160, 160)           # below a
        far = Placement('far', 2000, 0, 10, 10)
        self.assertEqual(sorted(seams([a, b, c, far])), [('a', 'b', 320, 80, 320, 240), ('a', 'c', 0, 240, 160, 240)])
        corner = Placement('corner', 320, 240, 16, 16)  # only touches a's corner: not a seam
        self.assertEqual(seams([a, corner]), [])

    def test_neighbours_are_the_maps_around_one(self):
        me = Placement('me', 320, 240, 320, 240)
        around = [Placement(n, x, y, 320, 240) for n, x, y in (
            ('top_left', 0, 0), ('top', 320, 0), ('top_right', 640, 0), ('left', 0, 240), ('right', 640, 240),
            ('bottom_left', 0, 480), ('bottom', 320, 480), ('bottom_right', 640, 480))]
        far = Placement('far', 1280, 240, 320, 240)            # one empty cell away
        on_top = Placement('on_top', 400, 300, 50, 50)          # overlaps it: not a neighbour
        found = neighbours([me, far, on_top] + around, 'me', (96, 96))
        self.assertEqual(sorted(p.name for p in found), sorted(p.name for p in around))
        self.assertEqual(neighbours([me, Placement('near', 700, 240, 320, 240)], 'me', (96, 96))[0].name, 'near')
        self.assertEqual(neighbours([me, Placement('gap', 800, 240, 320, 240)], 'me', (96, 96)), [])
        self.assertEqual(neighbours(around, 'me', (96, 96)), [])   # not in the world

    def test_overlapping(self):
        a = Placement('a', 0, 0, 320, 240)
        self.assertEqual(overlapping([a, Placement('b', 320, 0, 10, 10)]), set())
        self.assertEqual(overlapping([a, Placement('b', 319, 0, 10, 10), Placement('c', 900, 0, 1, 1)]), {'a', 'b'})

    def test_default_cell_is_the_most_common_map_size(self):
        self.assertEqual(default_cell({}), DEFAULT_CELL)
        self.assertEqual(default_cell({'a': (160, 160), 'b': ROOM, 'c': ROOM}), ROOM)
        self.assertEqual(default_cell({'b': (640, 480), 'a': ROOM}), ROOM)   # a tie: the first by name
        self.assertEqual(default_cell({'empty': (0, 0)}), DEFAULT_CELL)

    def test_cells(self):
        self.assertEqual(cell_of(Placement('a', 640, -240, *ROOM), ROOM), (2, -1))
        self.assertIsNone(cell_of(Placement('a', 160, 0, *ROOM), ROOM))
        self.assertEqual(cell_at(-1, 239.5, ROOM), (-1, 0))
        self.assertEqual(span(320, 240, ROOM), (1, 1))
        self.assertEqual(span(400, 480, ROOM), (2, 2))            # partly into a second column
        self.assertEqual(span(160, 160, ROOM), (1, 1))            # a small room still takes a whole cell
        self.assertEqual(snap_to_cell(170, -130, ROOM), (320, -240))
        self.assertEqual(snap_to_cell(150, -110, ROOM), (0, 0))
        big = Placement('big', -320, 0, 400, 240)                 # 2 x 1 cells, the second only partly
        self.assertEqual(occupied_cells([big, Placement('a', 640, 240, 160, 160)], ROOM),
                         {(-1, 0), (0, 0), (2, 1)})

    def test_nearest_free_cell(self):
        a = Placement('a', 0, 0, *ROOM)
        self.assertEqual(nearest_free_cell(320, 240, 100, 20, [], ROOM), (0, 0))
        self.assertEqual(nearest_free_cell(320, 240, 100, 20, [a], ROOM), (320, 0))   # (0, 0) is taken
        # 2 cells wide: at (-320, 0) or (0, 0) it would cover a. The nearest corner that clears a is below it.
        self.assertEqual(nearest_free_cell(640, 240, -150, 10, [a], ROOM), (0, 240))

    def test_align_to_grid(self):
        on = Placement('on', 0, 0, *ROOM)                         # on the grid: stays
        a = Placement('a', 330, 0, *ROOM)
        b = Placement('b', 350, 20, *ROOM)                        # same nearest cell as a; a is higher, so a gets it
        moves = align_to_grid([on, a, b], ROOM)
        self.assertEqual(moves, {'a': (320, 0), 'b': (320, 240)})
        self.assertEqual(align_to_grid([on], ROOM), {})
        placed = [on] + [Placement(n, *xy, *ROOM) for n, xy in moves.items()]
        self.assertEqual(overlapping(placed), set())

    def test_regrid_keeps_each_map_in_its_cell(self):
        maps = [Placement('a', 320, -240, *ROOM), Placement('b', 0, 0, *ROOM), Placement('off', 10, 10, *ROOM)]
        self.assertEqual(regrid(maps, ROOM, (256, 224)), {'a': (256, -224)})   # b is at (0, 0) either way

    def test_snap_to_the_grid_and_to_nearby_edges(self):
        a = Placement('a', 0, 0, 320, 240)
        self.assertEqual(snap(330, 5, 320, 240, [a], threshold=14), (320, 0))      # pulled against a's right edge
        self.assertEqual(snap(400, 5, 320, 240, [a], threshold=14, grid=(16, 16)), (400, 0))   # too far: the grid
        self.assertEqual(snap(407, 9, 320, 240, [a], threshold=14, grid=(16, 16)), (400, 16))  # nearest tile
        self.assertEqual(snap(-310, 230, 320, 240, [a], threshold=14), (-320, 240))   # below-left, corner to corner


if __name__ == '__main__':
    unittest.main()
