#pragma once

#include <cstdint>
#include "TileFlags.hpp"

struct Tile
{
    int id;
    std::uint8_t flags = TILE_NONE;
};

// Existing definitions
constexpr Tile GRASS{29};
constexpr Tile WALL{28, TILE_SOLID};
constexpr Tile LAVA{29, TILE_DAMAGE};
constexpr Tile WATER{29, TILE_WATER};
constexpr Tile EMPTY{-1};

// Additional walkable tiles
constexpr Tile TILE_5{5};

// Additional solid tiles
constexpr Tile TILE_4{4, TILE_SOLID};
constexpr Tile TILE_9{9, TILE_SOLID};
constexpr Tile TILE_11{11, TILE_SOLID};
constexpr Tile TILE_15{15, TILE_SOLID};
constexpr Tile TILE_16{16, TILE_SOLID};
constexpr Tile TILE_17{17, TILE_SOLID};
constexpr Tile TILE_19{19, TILE_SOLID};
constexpr Tile TILE_21{21, TILE_SOLID};
constexpr Tile TILE_22{22, TILE_SOLID};
constexpr Tile TILE_23{23, TILE_SOLID};
constexpr Tile TILE_26{26, TILE_SOLID};
constexpr Tile TILE_27{27, TILE_SOLID};
constexpr Tile TILE_30{30, TILE_SOLID};
constexpr Tile TILE_31{31, TILE_SOLID};
constexpr Tile TILE_32{32, TILE_SOLID};
constexpr Tile TILE_33{33, TILE_SOLID};
constexpr Tile TILE_34{34, TILE_SOLID};
constexpr Tile TILE_35{35, TILE_SOLID};
constexpr Tile TILE_36{36, TILE_SOLID};
constexpr Tile TILE_37{37, TILE_SOLID};
constexpr Tile TILE_38{38, TILE_SOLID};
constexpr Tile TILE_39{39, TILE_SOLID};
constexpr Tile TILE_40{40, TILE_SOLID};
constexpr Tile TILE_41{41, TILE_SOLID};
