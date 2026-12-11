import json
import shutil
import tempfile
import unittest
from pathlib import Path

from mapeditor.model import MapDocument, MapFormatError, MapObject, load_map, save_map
from mapeditor.model.doors import (DoorLink, arrival_issues, back_zone_issues, check_doors, clamp_zone,
                                   facing_away_from_door, find_maps, fit_zone, in_front_of, is_door, link_of, map_name,
                                   map_path, near_zone, outside_maps_dir, pair_links, partner_of, return_doors,
                                   unique_door_name, with_link, zone_cells)


def door(doc, cx, cy, w=1, h=1, link: DoorLink | None = None, name='') -> MapObject:
    obj = MapObject(doc.take_object_id(), cx * doc.tile_width, cy * doc.tile_height, w * doc.tile_width,
                    h * doc.tile_height, name, 'door', properties=link.properties() if link else {})
    doc.objects.objects.append(obj)
    return obj


class LinkTests(unittest.TestCase):
    def test_link_round_trip_keeps_other_properties(self):
        doc = MapDocument.new(5, 5)
        obj = door(doc, 1, 1)
        obj.properties = {'locked': True, 'to_map': 'old'}
        obj.properties = with_link(obj.properties, DoorLink('overworld', 3, 4, 'up'))
        self.assertEqual(obj.properties, {'locked': True, 'to_map': 'overworld', 'to_x': 3, 'to_y': 4, 'facing': 'up'})
        self.assertEqual(link_of(obj), DoorLink('overworld', 3, 4, 'up'))
        self.assertTrue(is_door(obj))

    def test_one_way_is_only_written_when_true(self):
        doc = MapDocument.new(5, 5)
        obj = door(doc, 1, 1, link=DoorLink('pit', 2, 2, one_way=True))
        self.assertIs(obj.properties['one_way'], True)
        self.assertTrue(link_of(obj).one_way)
        obj.properties = with_link(obj.properties, DoorLink('pit', 2, 2))      # made two-way again
        self.assertNotIn('one_way', obj.properties)
        self.assertFalse(link_of(obj).one_way)

    def test_incomplete_or_odd_links(self):
        doc = MapDocument.new(5, 5)
        obj = door(doc, 1, 1)
        obj.properties = {'to_map': 'x', 'to_x': 1}                      # no to_y yet
        self.assertIsNone(link_of(obj))
        obj.properties = {'to_map': 'x', 'to_x': True, 'to_y': 2}       # bool is not a cell number
        self.assertIsNone(link_of(obj))
        obj.properties = {'to_map': ' x ', 'to_x': 1, 'to_y': 2, 'facing': 'sideways'}
        self.assertEqual(link_of(obj), DoorLink('x', 1, 2, 'keep'))
        obj.type = 'trigger'
        self.assertFalse(is_door(obj))
        point = MapObject(99, 0, 0, type='door')
        self.assertFalse(is_door(point))                                 # a door must be a zone

    def test_unique_names(self):
        doc = MapDocument.new(5, 5)
        self.assertEqual(unique_door_name(doc, 'overworld'), 'door_to_overworld')
        first = door(doc, 0, 0, name='door_to_overworld')
        self.assertEqual(unique_door_name(doc, 'dungeon/cave 1'), 'door_to_cave_1')
        self.assertEqual(unique_door_name(doc, 'overworld'), 'door_to_overworld_2')
        self.assertEqual(unique_door_name(doc, 'overworld', exclude=first), 'door_to_overworld')
        self.assertEqual(unique_door_name(doc, ''), 'door_to_here')


class MapFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_names_match_what_the_game_loads(self):
        self.assertEqual(map_name(self.dir / 'house1.json', self.dir), 'house1')
        self.assertEqual(map_name(self.dir / 'dungeon' / 'cave.json', self.dir), 'dungeon/cave')
        self.assertEqual(map_path('dungeon/cave', self.dir), self.dir / 'dungeon' / 'cave.json')
        outside = map_name(self.dir.parent / 'elsewhere.json', self.dir)
        self.assertEqual(outside, '../elsewhere')
        self.assertTrue(outside_maps_dir(outside))
        self.assertFalse(outside_maps_dir('dungeon/cave'))

    def test_find_maps_skips_other_json_and_hidden_folders(self):
        save_map(MapDocument.new(2, 2), self.dir / 'b.json')
        (self.dir / 'sub').mkdir()
        save_map(MapDocument.new(2, 2), self.dir / 'sub' / 'a.json')
        (self.dir / 'legacy.json').write_text(json.dumps({'width': 1, 'height': 1, 'cells': [[0, 0]]}))
        (self.dir / 'settings.json').write_text('{"volume": 3}')
        (self.dir / 'broken.json').write_text('{not json')
        (self.dir / '.cache').mkdir()
        save_map(MapDocument.new(2, 2), self.dir / '.cache' / 'hidden.json')
        self.assertEqual([name for name, _ in find_maps(self.dir)], ['b', 'legacy', 'sub/a'])
        self.assertEqual(find_maps(self.dir / 'nope'), [])


class GeometryTests(unittest.TestCase):
    def test_zone_cells_and_clamping(self):
        doc = MapDocument.new(10, 8)
        self.assertEqual(zone_cells(doc, (16, 32, 32, 16)), (1, 2, 2, 2))
        self.assertEqual(zone_cells(doc, (20, 20, 1, 1)), (1, 1, 1, 1))           # free-positioned, tiny
        self.assertEqual(clamp_zone(doc, -3, 6, 1, 12), (0, 96, 32, 32))           # partly off the map
        self.assertIsNone(clamp_zone(doc, 11, 0, 14, 3))                           # entirely off the map

    def test_in_front_of_a_door(self):
        doc = MapDocument.new(10, 8)
        street = door(doc, 4, 2, w=2)                       # middle column 4
        self.assertEqual(in_front_of(doc, street), (4, 3, 'down'))
        doc.collision.data[doc.index(4, 3)] = 1             # something solid in front: try above
        self.assertEqual(in_front_of(doc, street), (4, 1, 'up'))
        bottom_wall = door(doc, 7, 7)                       # on the map's bottom edge: below is off the map
        self.assertEqual(in_front_of(doc, bottom_wall), (7, 6, 'up'))
        boxed = MapDocument.new(1, 1)
        self.assertIsNone(in_front_of(boxed, door(boxed, 0, 0)))

    def test_in_front_of_prefers_walking_away_from_a_wall_or_the_edge(self):
        doc = MapDocument.new(20, 15)
        right_edge = door(doc, 19, 10)                      # a doorway on the map's right edge
        self.assertEqual(in_front_of(doc, right_edge), (18, 10, 'left'))
        left_edge = door(doc, 0, 10)
        self.assertEqual(in_front_of(doc, left_edge), (1, 10, 'right'))
        in_wall = door(doc, 5, 5)
        doc.collision.data[doc.index(5, 4)] = 1             # a wall above: walk out downwards
        self.assertEqual(in_front_of(doc, in_wall), (5, 6, 'down'))
        doc.collision.data[doc.index(5, 4)] = 0
        doc.collision.data[doc.index(5, 6)] = 1             # a wall below: walk out upwards
        self.assertEqual(in_front_of(doc, in_wall), (5, 4, 'up'))
        # The player never arrives on a door: one that's about to be added (blocked) or already there.
        # A door that's about to move away (ignore) doesn't count.
        bottom = (5 * 16, 14 * 16, 16, 16)
        self.assertEqual(in_front_of(doc, bottom), (5, 13, 'up'))
        self.assertEqual(in_front_of(doc, bottom, blocked=[(5 * 16, 13 * 16, 16, 16)]), (4, 14, 'left'))
        above = door(doc, 5, 13)
        self.assertEqual(in_front_of(doc, bottom), (4, 14, 'left'))
        self.assertEqual(in_front_of(doc, bottom, ignore=(above,)), (5, 13, 'up'))

    def test_facing_away_from_an_adjacent_door(self):
        doc = MapDocument.new(10, 8)
        door(doc, 4, 2)
        self.assertEqual(facing_away_from_door(doc, 4, 3), 'down')
        self.assertEqual(facing_away_from_door(doc, 4, 1), 'up')
        self.assertEqual(facing_away_from_door(doc, 5, 2), 'right')
        self.assertEqual(facing_away_from_door(doc, 8, 6), 'keep')

    def test_return_doors(self):
        doc = MapDocument.new(5, 5)
        back = door(doc, 1, 1, link=DoorLink('house1', 3, 3))
        door(doc, 2, 2, link=DoorLink('shop', 1, 1))
        door(doc, 3, 3)                                     # no link yet
        self.assertEqual(return_doors(doc, 'house1'), [back])
        self.assertEqual(return_doors(doc, None), [])


class PairTests(unittest.TestCase):
    """A door and its door back: each one's arrival is next to the other."""

    def setUp(self):
        self.house = MapDocument.new(20, 15)
        self.room = MapDocument.new(20, 15)

    def test_pair_links_put_each_player_in_front_of_the_other_door(self):
        zone = (19 * 16, 10 * 16, 16, 16)                   # house1's right edge
        back_zone = fit_zone(self.room, 0, 10, 1, 1)        # room2's left edge
        out, back = pair_links(self.house, zone, 'house1', self.room, back_zone, 'house1-room2')
        self.assertEqual(out, DoorLink('house1-room2', 1, 10, 'right'))
        self.assertEqual(back, DoorLink('house1', 18, 10, 'left'))

    def test_partner_of(self):
        a = door(self.house, 19, 10, link=DoorLink('room', 1, 10, 'right'))
        b = door(self.room, 0, 10, link=DoorLink('house', 18, 10, 'left'))
        decoy = door(self.room, 5, 5, link=DoorLink('house', 2, 2))          # leads back, but somewhere else
        self.assertIs(partner_of(self.house, a, self.room, 'house'), b)
        self.assertIs(partner_of(self.room, b, self.house, 'room'), a)
        self.assertIsNone(partner_of(self.room, decoy, self.house, 'room'))
        self.assertIsNone(partner_of(self.house, a, self.room, 'elsewhere'))   # b leads to 'house', not 'elsewhere'
        # Arriving right on the door back counts too (the Pokemon style of warp pairs).
        a.properties = DoorLink('room', 0, 10).properties()
        self.assertIs(partner_of(self.house, a, self.room, 'house'), b)

    def test_warp_pairs_on_one_map(self):
        stairs = door(self.house, 2, 2, link=DoorLink('', 2, 11, 'down'))
        back = door(self.house, 2, 10, link=DoorLink('', 2, 3, 'down'))
        self.assertIs(partner_of(self.house, stairs, self.house, 'house'), back)
        before = MapObject(stairs.id, **stairs.state())                     # a copy (as before an edit) isn't its own partner
        self.assertIs(partner_of(self.house, before, self.house, 'house'), back)

    def test_fit_zone_keeps_the_size_and_stays_on_the_map(self):
        self.assertEqual(fit_zone(self.room, 19, 14, 2, 1), (18 * 16, 14 * 16, 32, 16))
        self.assertEqual(fit_zone(self.room, -3, 2, 1, 2), (0, 32, 16, 32))
        self.assertEqual(fit_zone(MapDocument.new(2, 2), 0, 0, 5, 5), (0, 0, 32, 32))
        self.assertTrue(near_zone(self.room, (16, 16, 16, 16), 2, 2))
        self.assertFalse(near_zone(self.room, (16, 16, 16, 16), 3, 1))

    def test_back_zone_issues(self):
        other = door(self.room, 4, 4, name='cellar')
        self.room.collision.data[self.room.index(8, 8)] = 1
        texts = lambda issues: [(i.level, i.text) for i in issues]
        on_cellar = texts(back_zone_issues(self.room, (64, 64, 16, 16), same_map=False))
        self.assertEqual(len(on_cellar), 1)
        self.assertEqual(on_cellar[0][0], 'error')
        self.assertIn("'cellar'", on_cellar[0][1])
        self.assertEqual(back_zone_issues(self.room, (64, 64, 16, 16), same_map=False, back_door=other), [])
        self.assertEqual([lvl for lvl, _ in texts(back_zone_issues(self.room, (128, 128, 16, 16), same_map=False))],
                         ['warning'])                                       # solid: can't be walked into
        self.assertTrue(back_zone_issues(self.room, (0, 0, 16, 16), same_map=True, zone=(0, 0, 32, 16))[0].is_error)


class ArrivalTests(unittest.TestCase):
    def setUp(self):
        self.doc = MapDocument.new(10, 8)
        self.doc.collision.data[self.doc.index(2, 2)] = 1 | 4   # solid + damage

    def test_fine(self):
        self.assertEqual(arrival_issues(self.doc, 5, 5), [])

    def test_off_the_map_is_an_error(self):
        issues = arrival_issues(self.doc, 10, 3)
        self.assertEqual(len(issues), 1)
        self.assertTrue(issues[0].is_error)
        self.assertIn('outside the map', issues[0].text)

    def test_collision_warnings(self):
        texts = [i.text for i in arrival_issues(self.doc, 2, 2)]
        self.assertTrue(any('solid' in t for t in texts) and any('hurts' in t for t in texts))
        self.assertFalse(any(i.is_error for i in arrival_issues(self.doc, 2, 2)))

    def test_landing_inside_the_same_door_is_an_error(self):
        zone = (3 * 16, 3 * 16, 32, 16)
        issues = arrival_issues(self.doc, 4, 3, same_map=True, source_zone=zone)
        self.assertTrue(issues and issues[0].is_error)
        self.assertEqual(arrival_issues(self.doc, 4, 3, same_map=False, source_zone=zone), [])   # other map: fine

    def test_landing_on_another_door_warns(self):
        other = door(self.doc, 6, 6, name='cellar')
        texts = [i.text for i in arrival_issues(self.doc, 6, 6)]
        self.assertTrue(any("'cellar'" in t for t in texts))
        # Editing that same door on this map: the "inside this door" error covers it, not a second warning.
        issues = arrival_issues(self.doc, 6, 6, same_map=True, source_zone=other, door=other)
        self.assertEqual([i.is_error for i in issues], [True])


class CheckDoorsTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        other = MapDocument.new(6, 6)
        other.collision.data[other.index(1, 1)] = 1
        save_map(other, self.dir / 'overworld.json')
        (self.dir / 'broken.json').write_text('{"version": 2, "width": 0}')

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_report(self):
        doc = MapDocument.new(5, 5)
        ok = door(doc, 0, 0, link=DoorLink('overworld', 3, 3))
        solid = door(doc, 1, 0, link=DoorLink('overworld', 1, 1))
        off_map = door(doc, 2, 0, link=DoorLink('overworld', 9, 9))
        gone = door(doc, 3, 0, link=DoorLink('renamed', 1, 1))
        unreadable = door(doc, 4, 0, link=DoorLink('broken', 1, 1))
        unlinked = door(doc, 0, 1)
        warp = door(doc, 1, 1, link=DoorLink('', 4, 4))
        loop = door(doc, 2, 1, link=DoorLink('', 2, 1))
        by_name = door(doc, 3, 1, link=DoorLink('house1', 4, 4))   # this map, referred to by its own name
        loads = []

        def load(path):
            loads.append(path)
            return load_map(path)

        one_way = door(doc, 4, 1, link=DoorLink('overworld', 3, 3, one_way=True))
        results = dict(check_doors(doc, self.dir, self.dir / 'house1.json', load))
        summary = {obj: [(i.level, i.text) for i in issues] for obj, issues in results.items()}
        no_back = [('warning', "No door back: 'overworld' has no door leading back here next to where the player "
                               'arrives.')]
        self.assertEqual(summary[ok], no_back)                    # fine, except that nothing leads back
        self.assertEqual(summary[one_way], [])                    # one-way on purpose
        self.assertEqual([lvl for lvl, _ in summary[warp]], ['warning'])
        self.assertEqual([lvl for lvl, _ in summary[by_name]], ['warning'])
        self.assertEqual([lvl for lvl, _ in summary[solid]], ['warning', 'warning'])
        self.assertIn('outside the map', summary[off_map][0][1])
        self.assertIn("'renamed' not found", summary[gone][0][1])
        self.assertIn("can't be read", summary[unreadable][0][1])
        self.assertIn('No destination', summary[unlinked][0][1])
        self.assertIn('straight back', summary[loop][0][1])
        self.assertEqual(loads.count(self.dir / 'overworld.json'), 1)   # each target map is read once
        with self.assertRaises(MapFormatError):
            load_map(self.dir / 'broken.json')

    def test_a_door_with_its_door_back_is_fine(self):
        doc = MapDocument.new(5, 5)
        overworld = load_map(self.dir / 'overworld.json')
        overworld.objects.objects.append(MapObject(1, 3 * 16, 2 * 16, 16, 16, 'back', 'door',
                                                   properties=DoorLink('house1', 0, 1, 'down').properties()))
        save_map(overworld, self.dir / 'overworld.json')
        front = door(doc, 0, 0, link=DoorLink('overworld', 3, 3, 'down'))
        results = dict(check_doors(doc, self.dir, self.dir / 'house1.json', load_map))
        self.assertEqual(results[front], [])


if __name__ == '__main__':
    unittest.main()
