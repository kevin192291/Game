// Where each map sits in the world: assets/world.json, which the map editor's World tab writes.
//   {"maps": [{"map": "map1", "x": 0, "y": 0, "width": 320, "height": 240, ...}, ...], ...}
// Maps whose edges touch are neighbours, and the player walks from one into the other.
#pragma once

#include <SFML/Graphics/Rect.hpp>
#include <SFML/System/Vector2.hpp>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <string>
#include <vector>

class WorldLayout
{
public:
    // Reads `path`. With no file, every map sits at (0, 0) and has no neighbours.
    // Returns false, and leaves the layout empty, if the file is broken.
    bool load(const std::filesystem::path& path)
    {
        maps_.clear();
        if (!std::filesystem::exists(path))
        {
            return true;
        }

        std::ifstream file(path);
        try
        {
            nlohmann::json json;
            file >> json;
            for (const auto& entry : json.at("maps"))
            {
                maps_[entry.at("map").get<std::string>()] =
                    sf::FloatRect({entry.at("x").get<float>(), entry.at("y").get<float>()},
                                  {entry.at("width").get<float>(), entry.at("height").get<float>()});
            }
        }
        catch (const std::exception& e)
        {
            std::cerr << "Failed to read the world layout: " << path << '\n' << e.what() << '\n';
            maps_.clear();
            return false;
        }
        return true;
    }

    // Where the map's top-left corner is in the world, in pixels. A map the layout doesn't list is at (0, 0).
    sf::Vector2f origin(const std::string& map) const
    {
        const auto it = maps_.find(map);
        return it == maps_.end() ? sf::Vector2f{} : it->second.position;
    }

    // Every map that shares a stretch of edge with `map`. Touching at a corner doesn't count. The same rule
    // as the editor's World tab (seams() in tools/mapeditor/model/project.py).
    std::vector<std::string> neighbours(const std::string& map) const
    {
        std::vector<std::string> out;
        const auto it = maps_.find(map);
        if (it == maps_.end())
        {
            return out;
        }
        const sf::FloatRect& a = it->second;
        for (const auto& [name, b] : maps_)
        {
            if (name == map)
            {
                continue;
            }
            const bool sideBySide = (right(a) == b.position.x || right(b) == a.position.x) &&
                                    std::min(bottom(a), bottom(b)) > std::max(a.position.y, b.position.y);
            const bool stacked = (bottom(a) == b.position.y || bottom(b) == a.position.y) &&
                                 std::min(right(a), right(b)) > std::max(a.position.x, b.position.x);
            if (sideBySide || stacked)
            {
                out.push_back(name);
            }
        }
        return out;
    }

private:
    static float right(const sf::FloatRect& r) { return r.position.x + r.size.x; }
    static float bottom(const sf::FloatRect& r) { return r.position.y + r.size.y; }

    std::map<std::string, sf::FloatRect> maps_; // map name -> place in the world, pixels
};
