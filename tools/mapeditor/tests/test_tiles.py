"""Tile properties: the tileset's .tiles.json, how maps share it, and how it adds to collision."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from mapeditor.model import Frame, MapDocument
from mapeditor.model.cpp import used_pairs
from mapeditor.model.doors import arrival_issues
from mapeditor.model.tiles import (TileLibrary, TileProperties, properties_path, read_tile_properties,
                                   tile_properties_text, write_tile_properties)

SOLID, WATER = 1, 2


class TilePropertiesTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.image = self.dir / 'tileset.png'
        self.image.write_bytes(b'not really a png: the library only needs the file to exist')
        self.path = properties_path(self.image)

    def tearDown(self):
        os.chmod(self.dir, 0o755)
        shutil.rmtree(self.dir)

    def doc(self, animations=None, tileset=True) -> MapDocument:
        doc = MapDocument.new(4, 3, tileset=self.image if tileset else None)
        doc.animations = dict(animations or {})
        return doc

    # --- the file ----------------------------------------------------------------------------------
    def test_file_sits_next_to_the_image(self):
        self.assertEqual(self.path, self.dir / 'tileset.png.tiles.json')

    def test_write_then_read(self):
        props = TileProperties(self.path, 16, 16, flags={4: SOLID, 61: SOLID | WATER, 7: 0},
                               animations={220: [Frame(220, 550), Frame(221, 550)]})
        write_tile_properties(props)
        self.assertTrue(props.exists)
        text = self.path.read_text()
        self.assertIn('    {"tile": 4, "flags": 1},\n    {"tile": 61, "flags": 3}\n', text)   # one per line, sorted
        self.assertNotIn('"tile": 7', text)                                                 # no flags: not listed
        back = read_tile_properties(self.path, 16, 16)
        self.assertTrue(back.usable and back.exists)
        self.assertEqual(back.flags, {4: SOLID, 61: SOLID | WATER})
        self.assertEqual(back.animations, {220: [(220, 550), (221, 550)]})
        self.assertEqual(json.loads(text)['format'], 'classclass-tiles')

    def test_missing_file_is_empty_and_usable(self):
        props = read_tile_properties(self.path, 16, 16)
        self.assertTrue(props.usable)
        self.assertFalse(props.exists)
        self.assertEqual((props.flags, props.animations), ({}, {}))

    def test_bad_files_are_reported_and_not_used(self):
        good = json.loads(tile_properties_text(TileProperties(self.path, 16, 16)))
        cases = [
            ('{not json', 'not valid JSON'),
            (json.dumps([1, 2]), 'does not contain an object'),
            (json.dumps({**good, 'tile_width': 32}), 'for 32 x 16 tiles, and this map uses 16 x 16'),
            (json.dumps({**good, 'version': 99}), 'version 99'),
            (json.dumps({**good, 'tiles': [{'tile': 3, 'flags': 300}]}), 'flags of tile 3'),
            (json.dumps({**good, 'tiles': [{'tile': 3, 'flags': 1}, {'tile': 3, 'flags': 2}]}), 'tile 3 is listed twice'),
            (json.dumps({**good, 'animations': [{'tile': 1, 'frames': []}]}), 'animation 0'),
        ]
        for text, message in cases:
            with self.subTest(message):
                self.path.write_text(text)
                props = read_tile_properties(self.path, 16, 16)
                self.assertFalse(props.usable)
                self.assertIn(message, props.error)
                self.assertEqual(props.flags_of(3), 0)
                with self.assertRaises(ValueError):   # never overwrites a file it couldn't read
                    write_tile_properties(props)

    # --- collision ----------------------------------------------------------------------------------
    def test_a_cell_has_its_base_tiles_flags_plus_what_is_painted(self):
        doc = self.doc()
        doc.tile_properties = TileProperties(self.path, 16, 16, flags={5: SOLID})
        doc.base.data[doc.index(1, 1)] = 5
        doc.base.data[doc.index(2, 1)] = 5
        doc.collision.data[doc.index(2, 1)] = WATER
        doc.collision.data[doc.index(3, 1)] = WATER
        self.assertEqual([doc.flags_at(x, 1) for x in range(4)], [0, SOLID, SOLID | WATER, WATER])
        self.assertEqual(doc.cell_flags()[4:8], [0, SOLID, SOLID | WATER, WATER])
        self.assertEqual(doc.collision.data[doc.index(1, 1)], 0)   # the layer itself is unchanged
        # The C++ snippet export can't read the tileset's file, so its flags include the tile's.
        self.assertIn((5, SOLID | WATER), used_pairs(doc))
        # Door checks see it too.
        self.assertIn('solid', ' '.join(i.text for i in arrival_issues(doc, 1, 1)))

    def test_detail_tiles_add_their_collision_too(self):
        from mapeditor.model.cpp import level_snippet
        doc = self.doc()
        doc.tile_properties = TileProperties(self.path, 16, 16, flags={5: SOLID, 8: WATER})
        doc.base.data[0], doc.detail.data[0] = 5, 8
        doc.detail.data[1] = 8
        self.assertEqual(doc.flags_at(0, 0), SOLID | WATER)
        self.assertEqual(doc.flags_at(1, 0), WATER)
        self.assertEqual(doc.cell_flags()[:2], [SOLID | WATER, WATER])
        self.assertEqual(doc.colliding_tiles(0), [5, 8])
        # The C++ snippet gets the Detail layer as a second list of tile ids.
        names = {pair: f'T{pair[0]}_{pair[1]}' for pair in used_pairs(doc)}
        code = level_snippet(doc, names, 'tileset.png')
        self.assertIn('const std::vector<int> detail = {\n     8,  8, -1, -1,\n', code)
        self.assertIn('level, {4, 3}, {}, detail))', code)

    def test_a_map_without_tile_properties_has_only_painted_collision(self):
        doc = self.doc()
        doc.base.data[0] = 5
        doc.collision.data[0] = WATER
        self.assertEqual(doc.flags_at(0, 0), WATER)

    def test_unusable_properties_add_nothing(self):
        doc = self.doc({9: [Frame(9, 100)]})
        doc.tile_properties = TileProperties(self.path, 16, 16, flags={5: SOLID}, error='broken')
        doc.base.data[0] = 5
        self.assertEqual(doc.flags_at(0, 0), 0)
        self.assertEqual(doc.tile_animations, {9: [(9, 100)]})   # the map's own, as before

    # --- sharing and moving animations -------------------------------------------------------------
    def test_maps_with_the_same_tileset_share_one_object(self):
        library = TileLibrary()
        a, b = self.doc(), self.doc()
        library.attach(a)
        library.attach(b)
        self.assertIs(a.tile_properties, b.tile_properties)
        a.tile_properties.flags[3] = SOLID
        self.assertEqual(b.tile_flags(3), SOLID)

    def test_no_image_no_properties(self):
        library = TileLibrary()
        doc = self.doc(tileset=False)
        self.assertIsNone(library.attach(doc))
        self.assertIsNone(doc.tile_properties)
        missing = MapDocument.new(4, 3, tileset=self.dir / 'gone.png')
        library.attach(missing)
        self.assertIsNone(missing.tile_properties)
        self.assertFalse((self.dir / 'gone.png.tiles.json').exists())

    def test_animations_move_from_maps_into_the_tileset(self):
        library = TileLibrary()
        first = self.doc({220: [Frame(220, 550), Frame(221, 550)]})
        moved = library.attach(first)
        self.assertEqual(moved.tiles, [220])
        self.assertEqual(first.animations, {})
        self.assertEqual(first.tile_animations[220], [(220, 550), (221, 550)])
        self.assertEqual(json.loads(self.path.read_text())['animations'][0]['tile'], 220)
        self.assertIn('Moved 1 tile animation from map1 into tileset.png.tiles.json', moved.text('map1'))
        # A new map with no animations of its own plays them.
        blank = self.doc()
        self.assertIsNone(library.attach(blank))
        self.assertIn(220, blank.tile_animations)
        # Another map: its new animation is added; for a tile the tileset has, the tileset's wins.
        second = self.doc({220: [Frame(220, 10)], 300: [Frame(300, 80)]})
        moved = library.attach(second)
        self.assertEqual((moved.tiles, moved.dropped), ([300], [220]))
        self.assertIn('has a different one, which is used', moved.text('map2'))
        self.assertEqual(second.tile_animations[220], [(220, 550), (221, 550)])
        saved = read_tile_properties(self.path, 16, 16)
        self.assertEqual(sorted(saved.animations), [220, 300])

    def test_a_removed_animation_stays_removed(self):
        library = TileLibrary()
        doc = self.doc({220: [Frame(220, 550)]})
        library.attach(doc)
        props = doc.tile_properties
        del props.animations[220]
        write_tile_properties(props)
        library.attach(doc)          # doc.animations is empty now: nothing comes back
        self.assertNotIn(220, props.animations)

    @unittest.skipIf(hasattr(os, 'geteuid') and os.geteuid() == 0, 'root can write anywhere')
    def test_animations_stay_in_the_map_if_the_tileset_file_cant_be_written(self):
        os.chmod(self.dir, 0o555)
        library = TileLibrary()
        doc = self.doc({220: [Frame(220, 550)]})
        self.assertIsNone(library.attach(doc))
        self.assertEqual(doc.animations, {220: [(220, 550)]})    # still saved with the map
        self.assertEqual(doc.tile_properties.animations, {})
        self.assertIn(220, doc.tile_animations)                   # and still shown


if __name__ == '__main__':
    unittest.main()
