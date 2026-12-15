#pragma once

#include <cstdint>
#include <filesystem>
#include <unordered_map>
#include <vector>
#include <SFML/System/Vector2.hpp>
#include <SFML/System/Time.hpp>
#include <string>
#include <optional>
#include <variant>

#include <map>
#include <SFML/Graphics/Rect.hpp>



struct AnimationFrame
{
    int tile;
    sf::Time duration;
};

struct MapObject
{
    int id;
    std::string name;
    std::string type;
    sf::IntRect bounds;
    std::optional<int> tile;
    std::map<std::string, std::variant<std::string, int, double, bool>> properties;
};

struct MapData
{
    std::filesystem::path tileset;
    std::string music;                       // music file name to play on this map, as written; empty: none
    sf::Vector2u mapSize{};
    sf::Vector2u tileSize{};

    std::vector<std::vector<int>> ground;    // Base, Detail, then the tile layers under Objects (-1: no tile)
    std::vector<std::vector<int>> overhead;  // tile layers above Objects: drawn over the player
    std::vector<std::uint8_t> collision;     // per cell: painted flags | Base tile's | Detail tile's
    std::vector<MapObject> objects;

    std::unordered_map<int, std::vector<AnimationFrame>> animations; // base tile id -> frames
};
