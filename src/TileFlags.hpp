#pragma once

#include <cstdint>

enum TileFlags : std::uint8_t
{
    TILE_NONE       = 0,
    TILE_SOLID      = 1 << 0,
    TILE_WATER      = 1 << 1,
    TILE_DAMAGE     = 1 << 2,
    TILE_INTERACTIVE = 1 << 3,
    TILE_SLOW       = 1 << 4,
    TILE_MONSTER_SPAWN = 1 << 5   // not collision: a cell where monsters can spawn
};
