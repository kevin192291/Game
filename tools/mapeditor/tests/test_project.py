"""The project model: world.json and the geometry the World view and the game use."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from mapeditor.model.project import (FORMAT_NAME, GAP, Placement, Project, WorldFormatError, overlapping, seams,
                                     snap)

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

    def test_new_maps_are_placed_in_a_row_below_the_others(self):
        project = Project.load(self.dir)
        first = project.placements({'house1': ROOM, 'house1-room2': ROOM})
        self.assertEqual(first, [Placement('house1', 0, 0, *ROOM), Placement('house1-room2', 320 + GAP, 0, *ROOM)])
        project.move('house1-room2', 320, 0)
        later = project.placements({'house1': ROOM, 'house1-room2': ROOM, 'cave': (160, 160)})
        self.assertEqual(later[0], Placement('cave', 0, 240 + GAP, 160, 160))   # below everything placed so far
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
        self.assertEqual(data['maps'][1], {'map': 'house1-room2', 'x': 320, 'y': 0, 'width': 320, 'height': 240})
        again = Project.load(self.dir)
        self.assertEqual((again.positions, again.sizes), (project.positions, sizes))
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


class GeometryTests(unittest.TestCase):
    def test_seams_where_maps_touch(self):
        a = Placement('a', 0, 0, 320, 240)
        b = Placement('b', 320, 80, 320, 240)          # to the right, shifted down
        c = Placement('c', 0, 240, 160, 160)           # below a
        far = Placement('far', 2000, 0, 10, 10)
        self.assertEqual(sorted(seams([a, b, c, far])), [('a', 'b', 320, 80, 320, 240), ('a', 'c', 0, 240, 160, 240)])
        corner = Placement('corner', 320, 240, 16, 16)  # only touches a's corner: not a seam
        self.assertEqual(seams([a, corner]), [])

    def test_overlapping(self):
        a = Placement('a', 0, 0, 320, 240)
        self.assertEqual(overlapping([a, Placement('b', 320, 0, 10, 10)]), set())
        self.assertEqual(overlapping([a, Placement('b', 319, 0, 10, 10), Placement('c', 900, 0, 1, 1)]), {'a', 'b'})

    def test_snap_to_the_grid_and_to_nearby_edges(self):
        a = Placement('a', 0, 0, 320, 240)
        self.assertEqual(snap(330, 5, 320, 240, [a], threshold=14), (320, 0))      # pulled against a's right edge
        self.assertEqual(snap(400, 5, 320, 240, [a], threshold=14, grid=(16, 16)), (400, 0))   # too far: the grid
        self.assertEqual(snap(407, 9, 320, 240, [a], threshold=14, grid=(16, 16)), (400, 16))  # nearest tile
        self.assertEqual(snap(-310, 230, 320, 240, [a], threshold=14), (-320, 240))   # below-left, corner to corner


if __name__ == '__main__':
    unittest.main()
