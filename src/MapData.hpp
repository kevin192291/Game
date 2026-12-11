#pragma once

#include <filesystem>
#include <unordered_map>
#include <vector>
#include <SFML/System/Vector2.hpp>
#include <SFML/System/Time.hpp>

#include "tile.hpp"

struct AnimationFrame
{
    int tile;
    sf::Time duration;
};

struct MapData
{
    std::filesystem::path tileset;

    sf::Vector2u tileSize{};
    sf::Vector2u mapSize{};

    std::vector<Tile> tiles;
    std::unordered_map<int, std::vector<AnimationFrame>> animations; // base tile id -> frames
};
