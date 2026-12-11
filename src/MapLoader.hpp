
#pragma once

#include "MapData.hpp"

#include <SFML/System/Time.hpp>
#include <nlohmann/json.hpp>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <optional>
#include <string>
#include <utility>

class MapLoader
{
private:
    std::filesystem::path mapsDirectory_;

public:
    explicit MapLoader(std::filesystem::path directory = "Maps") : mapsDirectory_(std::move(directory)) {}

    std::optional<MapData> load(const std::string& name) const
    {
        const auto path = mapsDirectory_ / (name + ".json");

        std::ifstream file(path);

        if (!file.is_open())
        {
            std::cerr << "Unable to open map: " << path << '\n';

            return std::nullopt;
        }

        try
        {
            nlohmann::json json;
            file >> json;

            MapData map;

            map.mapSize = {json.at("width").get<unsigned>(), json.at("height").get<unsigned>()};

            map.tileSize = {json.at("tile_width").get<unsigned>(), json.at("tile_height").get<unsigned>()};

            map.tileset = json.at("tileset").get<std::string>();

            // Support projects saved using absolute paths
            // by the Python editor.
            if (map.tileset.is_absolute() || !std::filesystem::exists(map.tileset))
            {
                map.tileset = std::filesystem::path("assets") / map.tileset.filename();
            }

            if (map.mapSize.x == 0 || map.mapSize.y == 0 || map.tileSize.x == 0 || map.tileSize.y == 0)
            {
                std::cerr << "Invalid map dimensions\n";
                return std::nullopt;
            }

            const auto expectedCount = std::size_t{map.mapSize.x} * map.mapSize.y;

            const auto& cells = json.at("cells");

            if (!cells.is_array() || cells.size() != expectedCount)
            {
                std::cerr << "Invalid tile count in: " << path << '\n';

                return std::nullopt;
            }

            map.tiles.reserve(expectedCount);

            for (const auto& cell : cells)
            {
                if (!cell.is_array() || cell.size() != 2)
                {
                    std::cerr << "Invalid tile data\n";
                    return std::nullopt;
                }

                const int id = cell.at(0).get<int>();
                const int flags = cell.at(1).get<int>();

                if (id < -1 || flags < 0 || flags > 255)
                {
                    std::cerr << "Invalid tile ID or flags\n";
                    return std::nullopt;
                }

                map.tiles.push_back({id, static_cast<std::uint8_t>(flags)});
            }

            // Older maps have no "animations" key; json.at() would throw and the whole map would fail to load.
            if (json.contains("animations"))
            {
                for (const auto& anim : json.at("animations"))
                {
                    for (const auto& f : anim.at("frames"))
                    {
                        map.animations[anim.at("tile").get<int>()].push_back(
                            {f.at("tile").get<int>(), sf::milliseconds(f.at("duration").get<int>())});
                    }
                }
            }

            return map;
        }
        catch (const std::exception& e)
        {
            std::cerr << "Failed to load map: " << path << '\n' << e.what() << '\n';

            return std::nullopt;
        }
    }
};
