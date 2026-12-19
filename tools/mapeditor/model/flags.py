"""Collision flag bits. These must match src/TileFlags.hpp."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CollisionFlag:
    bit: int
    label: str
    cpp_name: str
    letter: str   # shown on collision cells in the editor
    color: str    # overlay colour, #rrggbb

    @property
    def mask(self) -> int:
        return 1 << self.bit


FLAGS: tuple[CollisionFlag, ...] = (
    CollisionFlag(0, 'Solid', 'TILE_SOLID', 'S', '#ff5252'),
    CollisionFlag(1, 'Water', 'TILE_WATER', 'W', '#42a5f5'),
    CollisionFlag(2, 'Damage', 'TILE_DAMAGE', 'D', '#ff9800'),
    CollisionFlag(3, 'Interactive', 'TILE_INTERACTIVE', 'I', '#ffd54f'),
    CollisionFlag(4, 'Slow', 'TILE_SLOW', 'L', '#66bb6a'),
    # Not collision: marks a cell where the game can spawn monsters. Drawn as a skull on the map.
    CollisionFlag(5, 'Monster spawn', 'TILE_MONSTER_SPAWN', '💀', '#e040fb'),
)

MONSTER_SPAWN = FLAGS[5].mask

# The game stores flags in a std::uint8_t.
MAX_FLAGS_VALUE = 255

# A cell with several flags is coloured by the first of these that it has.
_OVERLAY_ORDER = (0, 2, 1, 4, 3, 5)


def primary_flag(value: int) -> CollisionFlag | None:
    for bit in _OVERLAY_ORDER:
        if value & (1 << bit):
            return FLAGS[bit]
    return None


def flag_letters(value: int) -> str:
    return ''.join(f.letter for f in FLAGS if value & f.mask)


def describe(value: int) -> str:
    names = [f.label for f in FLAGS if value & f.mask]
    unknown = value & ~sum(f.mask for f in FLAGS)
    if unknown:
        names.append(f'bits 0x{unknown:02x}')
    return ' + '.join(names) if names else 'None'
