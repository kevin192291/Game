// Doors: zones on a map's Objects layer that send the player to a cell of a map.
// The map editor writes them as objects of type "door" (docs/map-format.md, "Doors").
#pragma once

#include "MapData.hpp"
#include "direction.hpp"

#include <SFML/Graphics/Rect.hpp>
#include <SFML/System/Vector2.hpp>

#include <iostream>
#include <optional>
#include <string>
#include <variant>

struct Door
{
    std::string name;
    sf::FloatRect zone;              // where the door is, in pixels from its map's top-left corner
    std::string toMap;               // the map it leads to, as MapLoader::load() takes it; "" means its own map
    sf::Vector2i toCell;             // the cell the player arrives on
    std::optional<Direction> facing; // which way the player faces on arrival; none: the way they were going
};

// The door an object describes: type "door", a size, and the properties to_map, to_x and to_y.
// For an object of type "door" without them, prints why it's ignored.
inline std::optional<Door> doorFrom(const MapObject& object, const std::string& mapName)
{
    if (object.type != "door")
    {
        return std::nullopt;
    }

    const auto text = [&object](const char* key) -> const std::string*
    {
        const auto it = object.properties.find(key);
        return it == object.properties.end() ? nullptr : std::get_if<std::string>(&it->second);
    };
    const auto number = [&object](const char* key) -> const int*
    {
        const auto it = object.properties.find(key);
        return it == object.properties.end() ? nullptr : std::get_if<int>(&it->second);
    };

    const std::string* toMap = text("to_map");
    const int* toX = number("to_x");
    const int* toY = number("to_y");
    if (toMap == nullptr || toX == nullptr || toY == nullptr || object.bounds.size.x <= 0 || object.bounds.size.y <= 0)
    {
        std::cerr << "Door \"" << object.name << "\" (object " << object.id << ") on " << mapName
                  << " needs a size, to_map, to_x and to_y; ignoring it\n";
        return std::nullopt;
    }

    Door door{object.name, sf::FloatRect(object.bounds), *toMap, {*toX, *toY}, std::nullopt};
    if (const std::string* facing = text("facing"))
    {
        if (*facing == "up")
            door.facing = Direction::up;
        else if (*facing == "down")
            door.facing = Direction::down;
        else if (*facing == "left")
            door.facing = Direction::left;
        else if (*facing == "right")
            door.facing = Direction::right;
        // "keep", or anything else: keep the direction the player was going
    }
    return door;
}
