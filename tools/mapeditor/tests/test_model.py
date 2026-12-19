import re
import unittest
from pathlib import Path

from mapeditor.model import EMPTY_TILE, Frame, GridLayer, LayerKind, MapDocument, Stamp, frame_at
from mapeditor.model.cpp import level_snippet, parse_tile_names, used_pairs
from mapeditor.model.edits import flood_changes, line, rect_changes, stamp_changes
from mapeditor.model.flags import FLAGS, MONSTER_SPAWN, describe, flag_letters, primary_flag


class FrameTests(unittest.TestCase):
    def test_frame_at_loops(self):
        frames = [Frame(1, 100), Frame(2, 50)]
        self.assertEqual([frame_at(frames, ms) for ms in (0, 99, 100, 149, 150, 260)], [1, 1, 2, 2, 1, 2])


class StampAndEditTests(unittest.TestCase):
    def test_stamp_wraps(self):
        s = Stamp(2, 2, (1, 2, 3, 4))
        self.assertEqual((s.at(0, 0), s.at(1, 0), s.at(2, 1), s.at(3, 3)), (1, 2, 3, 4))

    def test_stamp_clipped_at_edges(self):
        out = stamp_changes(3, 3, 2, 2, Stamp(2, 2, (1, 2, 3, 4)))
        self.assertEqual(out, {8: 1})

    def test_rect_fill_pattern_aligned_to_top_left(self):
        out = rect_changes(4, 4, 3, 2, 1, 1, Stamp(2, 1, (7, 8)))
        self.assertEqual(out, {5: 7, 6: 8, 7: 7, 9: 7, 10: 8, 11: 7})

    def test_flood_fill_only_connected_matching_cells(self):
        data = [0, 0, 1,
                0, 1, 0,
                1, 0, 0]
        out = flood_changes(data, 3, 3, 0, 0, Stamp.single(5))
        self.assertEqual(out, {0: 5, 1: 5, 3: 5})
        self.assertEqual(flood_changes(data, 3, 3, 0, 0, Stamp.single(0)), {})   # nothing to change
        self.assertEqual(flood_changes(data, 3, 3, 9, 9, Stamp.single(5)), {})   # outside the map

    def test_line_is_gapless(self):
        cells = line(0, 0, 5, 2)
        self.assertEqual(cells[0], (0, 0))
        self.assertEqual(cells[-1], (5, 2))
        for (ax, ay), (bx, by) in zip(cells, cells[1:]):
            self.assertLessEqual(max(abs(ax - bx), abs(ay - by)), 1)


class DocumentTests(unittest.TestCase):
    def test_new_map_has_the_four_fixed_layers_in_order(self):
        doc = MapDocument.new(4, 3)
        self.assertEqual([l.kind for l in doc.layers],
                         [LayerKind.BASE, LayerKind.DETAIL, LayerKind.OBJECTS, LayerKind.COLLISION])
        self.assertEqual(doc.base.data, [EMPTY_TILE] * 12)
        self.assertEqual(doc.detail.data, [EMPTY_TILE] * 12)
        self.assertTrue(doc.detail.is_tiles)
        self.assertFalse(doc.detail.removable)
        self.assertEqual(doc.collision.data, [0] * 12)
        doc.check()

    def test_layer_move_rules(self):
        doc = MapDocument.new(2, 2)
        decor = GridLayer('Decor', LayerKind.TILES, [EMPTY_TILE] * 4)
        doc.layers.insert(doc.insert_index_above(doc.objects), decor)   # above Objects, below Collision
        self.assertEqual([l.name for l in doc.layers], ['Base', 'Detail', 'Objects', 'Decor', 'Collision'])
        self.assertTrue(doc.can_move(decor, 2))
        self.assertFalse(doc.can_move(decor, 1))       # nothing goes between Base and Detail
        self.assertFalse(doc.can_move(decor, 0))       # nothing goes under Base
        self.assertFalse(doc.can_move(decor, 4))       # nothing goes over Collision
        self.assertFalse(doc.can_move(doc.base, 1))    # Base doesn't move
        self.assertFalse(doc.can_move(doc.detail, 2))  # nor does Detail
        self.assertEqual(doc.insert_index_above(doc.collision), 4)
        self.assertEqual(doc.insert_index_above(doc.base), 2)    # a new layer "above Base" goes above Detail

    def test_unique_layer_names(self):
        doc = MapDocument.new(1, 1)
        doc.layers.insert(1, GridLayer('Layer 1', LayerKind.TILES, [EMPTY_TILE]))
        self.assertEqual(doc.unique_layer_name(), 'Layer 2')

    def test_resize_keeps_top_left(self):
        doc = MapDocument.new(3, 2)
        doc.base.data = [1, 2, 3, 4, 5, 6]
        self.assertEqual(doc.resized_data(doc.base, 2, 3), [1, 2, 4, 5, EMPTY_TILE, EMPTY_TILE])

    def test_check_rejects_broken_structure(self):
        doc = MapDocument.new(2, 2)
        doc.layers.reverse()
        with self.assertRaises(ValueError):
            doc.check()


class FlagTests(unittest.TestCase):
    def test_flags_match_tileflags_hpp(self):
        self.assertEqual([(f.cpp_name, f.mask) for f in FLAGS],
                         [('TILE_SOLID', 1), ('TILE_WATER', 2), ('TILE_DAMAGE', 4), ('TILE_INTERACTIVE', 8), ('TILE_SLOW', 16),
                          ('TILE_MONSTER_SPAWN', 32)])
        header = Path(__file__).resolve().parents[3] / 'src' / 'TileFlags.hpp'
        if header.is_file():   # the game's own list, so the two can't drift apart
            found = {name: 1 << int(bit) for name, bit in re.findall(r'(TILE_\w+)\s*=\s*1\s*<<\s*(\d+)', header.read_text())}
            self.assertEqual(found, {f.cpp_name: f.mask for f in FLAGS})

    def test_describe(self):
        self.assertEqual(describe(0), 'None')
        self.assertEqual(describe(1 | 4), 'Solid + Damage')
        self.assertEqual(flag_letters(3), 'SW')
        self.assertEqual(primary_flag(2 | 4).label, 'Damage')   # damage outranks water for colouring
        self.assertEqual(describe(MONSTER_SPAWN), 'Monster spawn')
        self.assertEqual(flag_letters(1 | MONSTER_SPAWN), 'S💀')
        self.assertEqual(primary_flag(1 | MONSTER_SPAWN).label, 'Solid')   # a spawn never hides a cell's collision colour
        self.assertEqual(primary_flag(MONSTER_SPAWN).label, 'Monster spawn')


class CppTests(unittest.TestCase):
    def test_parse_tile_names(self):
        source = '''
            constexpr Tile GRASS{29};
            constexpr Tile WALL{28, TILE_SOLID};      // comment
            constexpr Tile POOL{3, TILE_WATER | TILE_SLOW};
            /* constexpr Tile HIDDEN{1}; */
            constexpr Tile WEIRD{4, SOMETHING_ELSE};
        '''
        self.assertEqual(parse_tile_names(source), {(29, 0): 'GRASS', (28, 1): 'WALL', (3, 18): 'POOL'})

    def test_level_snippet(self):
        doc = MapDocument.new(2, 1)
        doc.base.data = [29, 28]
        doc.collision.data = [0, 1]
        self.assertEqual(used_pairs(doc), [(28, 1), (29, 0)])
        text = level_snippet(doc, {(29, 0): 'GRASS', (28, 1): 'WALL'}, 'tileset.gif')
        self.assertIn('    GRASS, WALL,', text)
        self.assertIn('map.load("assets/tileset.gif", {16, 16}, level, {2, 1})', text)
        with self.assertRaises(KeyError):
            level_snippet(doc, {}, 'tileset.gif')


if __name__ == '__main__':
    unittest.main()
