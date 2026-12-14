"""Copying a rectangle of cells and pasting it, on the same map or another one (model/clip.py)."""
import unittest
from pathlib import Path

from mapeditor.model import EMPTY_TILE, GridLayer, LayerKind, MapDocument
from mapeditor.model.clip import clamp_rect, copy_cells, missing_layers, paste_changes, tileset_note


def numbered(doc: MapDocument, layer: GridLayer, start: int) -> None:
    """Give every cell of a layer its own value, so a test can see where each one went."""
    layer.data = [start + i for i in range(doc.cell_count)]


class ClipTests(unittest.TestCase):
    def source(self) -> MapDocument:
        doc = MapDocument.new(5, 4, 16, 16, Path('/maps/tiles.png'))
        numbered(doc, doc.base, 100)
        doc.detail.data[doc.index(1, 1)] = 7          # the rest of Detail stays empty
        doc.collision.data[doc.index(2, 2)] = 3
        roof = GridLayer('Roof', LayerKind.TILES, [EMPTY_TILE] * doc.cell_count)
        roof.data[doc.index(2, 1)] = 40
        doc.layers.insert(doc.layers.index(doc.collision), roof)
        return doc

    def test_copy_takes_every_visible_grid_layer(self):
        doc = self.source()
        clip = copy_cells(doc, (1, 1, 2, 2), 'house')
        self.assertEqual((clip.width, clip.height, clip.source), (2, 2, 'house'))
        self.assertEqual(clip.layer_names, ['Base', 'Detail', 'Roof', 'Collision'])   # no Objects
        base, detail, roof, collision = (layer.values for layer in clip.layers)
        self.assertEqual(base, (106, 107, 111, 112))
        self.assertEqual(detail, (7, EMPTY_TILE, EMPTY_TILE, EMPTY_TILE))
        self.assertEqual(roof, (EMPTY_TILE, 40, EMPTY_TILE, EMPTY_TILE))
        self.assertEqual(collision, (0, 0, 0, 3))

    def test_hidden_layers_are_left_out(self):
        doc = self.source()
        doc.detail.visible = False
        doc.collision.visible = False
        self.assertEqual(copy_cells(doc, (0, 0, 1, 1)).layer_names, ['Base', 'Roof'])
        for layer in doc.layers:
            layer.visible = False
        self.assertIsNone(copy_cells(doc, (0, 0, 1, 1)))

    def test_the_rectangle_is_cut_to_the_map(self):
        doc = self.source()
        self.assertEqual(clamp_rect(doc, (-3, 2, 9, 9)), (0, 2, 4, 3))
        self.assertIsNone(clamp_rect(doc, (6, 0, 8, 2)))
        self.assertEqual(copy_cells(doc, (3, 2, 9, 9)).width, 2)

    def test_paste_goes_into_the_same_layers_of_another_map(self):
        clip = copy_cells(self.source(), (1, 1, 2, 2))
        other = MapDocument.new(4, 3, 16, 16, Path('/maps/tiles.png'))
        numbered(other, other.detail, 500)                 # pasted empty Detail cells must clear these
        changes = paste_changes(other, clip, 0, 1)
        self.assertEqual(set(changes), {other.base, other.detail, other.collision})   # no Roof on this map
        self.assertEqual(changes[other.base], {4: 106, 5: 107, 8: 111, 9: 112})
        self.assertEqual(changes[other.detail], {4: 7, 5: EMPTY_TILE, 8: EMPTY_TILE, 9: EMPTY_TILE})
        self.assertEqual(changes[other.collision], {4: 0, 5: 0, 8: 0, 9: 3})
        self.assertEqual(missing_layers(other, clip), ['Roof'])

    def test_a_tile_layer_goes_to_the_one_with_its_name(self):
        clip = copy_cells(self.source(), (2, 1, 2, 1))
        other = MapDocument.new(3, 3, 16, 16)
        decor = GridLayer('Decor', LayerKind.TILES, [EMPTY_TILE] * 9)
        roof = GridLayer('Roof', LayerKind.TILES, [EMPTY_TILE] * 9)
        other.layers[2:2] = [decor, roof]
        changes = paste_changes(other, clip, 1, 1)
        self.assertNotIn(decor, changes)
        self.assertEqual(changes[roof], {4: 40})
        self.assertEqual(missing_layers(other, clip), [])

    def test_paste_is_cut_at_the_map_edge(self):
        clip = copy_cells(self.source(), (0, 0, 2, 1))     # 3 x 2
        other = MapDocument.new(4, 3)
        self.assertEqual(paste_changes(other, clip, 2, 2)[other.base], {10: 100, 11: 101})
        self.assertEqual(paste_changes(other, clip, -2, 0)[other.base], {0: 102, 4: 107})
        self.assertEqual(paste_changes(other, clip, 9, 9), {})

    def test_tileset_note(self):
        clip = copy_cells(self.source(), (0, 0, 0, 0))
        self.assertIsNone(tileset_note(MapDocument.new(2, 2, 16, 16, Path('/maps/tiles.png')), clip))
        self.assertIn('other.png', tileset_note(MapDocument.new(2, 2, 16, 16, Path('/maps/other.png')), clip))
        self.assertIn('32 x 32', tileset_note(MapDocument.new(2, 2, 32, 32, Path('/maps/tiles.png')), clip))


if __name__ == '__main__':
    unittest.main()
