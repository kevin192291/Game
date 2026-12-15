import json
import shutil
import tempfile
import unittest
from pathlib import Path

from mapeditor.model import (EMPTY_TILE, Frame, GridLayer, LayerKind, MapDocument, MapFormatError, MapObject,
                             load_map, save_map)
from mapeditor.model.fileio import document_from_json, map_to_json_text

PROJECT = Path(__file__).resolve().parents[3]


class FileTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / 'tiles.png').write_bytes(b'not really an image')

    def tearDown(self):
        shutil.rmtree(self.dir)

    def sample(self) -> MapDocument:
        doc = MapDocument.new(3, 2, 16, 16, self.dir / 'tiles.png')
        doc.base.data = [1, 2, 3, 4, 5, 6]
        doc.collision.data = [1, 0, 0, 0, 2, 17]
        decor = GridLayer('Decor', LayerKind.TILES, [EMPTY_TILE, 9, EMPTY_TILE, EMPTY_TILE, EMPTY_TILE, 10], locked=True)
        roof = GridLayer('Roof', LayerKind.TILES, [7] * 6, visible=False)
        doc.detail.data = [EMPTY_TILE, EMPTY_TILE, 8, EMPTY_TILE, EMPTY_TILE, EMPTY_TILE]
        doc.layers[2:2] = [decor]    # above Detail
        doc.layers.insert(4, roof)   # above Objects
        doc.objects.objects = [
            MapObject(doc.take_object_id(), 32, 16, 16, 16, 'front_door', 'door',
                      properties={'map': 'overworld', 'spawn': 'house1', 'locked': False, 'cost': 3, 'speed': 1.5}),
            MapObject(doc.take_object_id(), 8, 9, name='house1', type='spawn'),
            MapObject(doc.take_object_id(), 3, 4, 16, 16, tile=49),
        ]
        doc.animations = {49: [Frame(49, 200), Frame(50, 120)]}
        doc.tile_names = {(29, 0): 'GRASS'}
        doc.music = 'town.ogg'
        return doc

    def test_round_trip(self):
        doc = self.sample()
        path = self.dir / 'map.json'
        save_map(doc, path)
        back = load_map(path)
        self.assertEqual([(l.name, l.kind, l.visible, l.locked) for l in back.layers],
                         [(l.name, l.kind, l.visible, l.locked) for l in doc.layers])
        self.assertEqual([l.data for l in back.layers if l.is_grid], [l.data for l in doc.layers if l.is_grid])
        self.assertEqual([o.__dict__ for o in back.objects.objects], [o.__dict__ for o in doc.objects.objects])
        self.assertIs(type(back.objects.objects[0].properties['locked']), bool)
        self.assertIs(type(back.objects.objects[0].properties['speed']), float)
        self.assertEqual(back.animations, doc.animations)
        self.assertEqual(back.tile_names, doc.tile_names)
        self.assertEqual(back.music, 'town.ogg')
        self.assertEqual(back.next_object_id, 4)
        self.assertEqual(back.tileset, (self.dir / 'tiles.png').resolve())

    def test_written_format(self):
        path = self.dir / 'map.json'
        save_map(self.sample(), path)
        text = path.read_text()
        data = json.loads(text)
        self.assertEqual(data['version'], 2)
        self.assertEqual(data['tileset'], 'tiles.png')     # relative to the map
        self.assertEqual(data['music'], 'town.ogg')        # stored as written
        # The current game reads `cells`: [Base tile, Collision flags] per cell.
        self.assertEqual(data['cells'], [[1, 1], [2, 0], [3, 0], [4, 0], [5, 2], [6, 17]])
        self.assertIn('      "tiles": [\n        1, 2, 3,\n        4, 5, 6\n      ]', text)   # one row per line
        self.assertFalse((self.dir / 'map.json.tmp').exists())

    def test_legacy_format_converts(self):
        legacy = {'tileset': '/some/other/machine/assets/tiles.png', 'width': 2, 'height': 1,
                  'tile_width': 16, 'tile_height': 16, 'cells': [[5, 1], [-1, 0]],
                  'tile_names': [[5, 1, 'WALL']], 'animations': [{'tile': 5, 'frames': [{'tile': 6, 'duration': 90}]}]}
        doc = document_from_json(legacy, self.dir / 'old.json')
        self.assertEqual(doc.format_version, 1)
        self.assertEqual([l.kind for l in doc.layers],
                         [LayerKind.BASE, LayerKind.DETAIL, LayerKind.OBJECTS, LayerKind.COLLISION])
        self.assertEqual(doc.detail.data, [EMPTY_TILE] * doc.cell_count)   # old maps get an empty Detail layer
        self.assertEqual(doc.base.data, [5, -1])
        self.assertEqual(doc.collision.data, [1, 0])
        self.assertEqual(doc.tileset, (self.dir / 'tiles.png').resolve())   # found next to the map by name
        self.assertEqual(doc.animations, {5: [Frame(6, 90)]})
        self.assertEqual(doc.tile_names, {(5, 1): 'WALL'})
        self.assertEqual(doc.music, '')                    # maps from before music have none

    def test_missing_fixed_layers_are_added(self):
        data = {'version': 2, 'width': 1, 'height': 1, 'tile_width': 8, 'tile_height': 8,
                'layers': [{'name': 'Decor', 'kind': 'tiles', 'tiles': [3]}]}
        doc = document_from_json(data, self.dir / 'm.json')
        self.assertEqual([l.name for l in doc.layers], ['Base', 'Detail', 'Decor', 'Objects', 'Collision'])

    def test_errors_explain_the_problem(self):
        base = {'version': 2, 'width': 2, 'height': 1, 'tile_width': 16, 'tile_height': 16}
        cases = [
            ({**base, 'layers': [{'name': 'Base', 'kind': 'base', 'tiles': [1]}]}, 'has 1 values, expected 2'),
            ({**base, 'layers': [{'name': 'Base', 'kind': 'base', 'tiles': [1, -2]}]}, 'contains -2'),
            ({**base, 'layers': [{'name': 'X', 'kind': 'lava', 'tiles': []}]}, "unknown kind 'lava'"),
            ({**base, 'layers': [{'name': 'Collision', 'kind': 'collision', 'flags': [0, 300]}]}, 'contains 300'),
            ({**base, 'layers': [], 'animations': [{'tile': 1, 'frames': [{'tile': 2, 'duration': 0}]}]},
             'duration must be between 1'),
            ({**base, 'version': 9, 'layers': []}, 'format 9'),
            ({**base, 'width': True, 'layers': []}, 'width must be a whole number'),
            ({**base, 'music': 3, 'layers': []}, 'music must be text'),
            ({**base, 'layers': [{'kind': 'objects', 'objects': [{'id': 1, 'x': 0, 'y': 0}, {'id': 1, 'x': 0, 'y': 0}]}]},
             'unique'),
            (base, 'neither "layers" nor "cells"'),
        ]
        for data, message in cases:
            with self.subTest(message=message):
                with self.assertRaises(MapFormatError) as caught:
                    document_from_json(data, self.dir / 'bad.json')
                self.assertIn(message, str(caught.exception))

    def test_project_map_loads(self):
        path = PROJECT / 'assets' / 'house1.json'
        if not path.is_file():
            self.skipTest('assets/house1.json not present')
        doc = load_map(path)
        doc.check()
        self.assertEqual(doc.cell_count, len(doc.base.data))
        text = map_to_json_text(doc, path.parent)
        self.assertEqual(json.loads(text)['cells'], [[t, f] for t, f in zip(doc.base.data, doc.collision.data)])


if __name__ == '__main__':
    unittest.main()
