
#pragma once

#include "MapData.hpp"

#include <SFML/System/Time.hpp>
#include <cstddef>
#include <nlohmann/json.hpp>
#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <optional>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

class MapLoader
{
private:
    std::filesystem::path mapsDirectory_;

    // "animations": [{"tile": 49, "frames": [{"tile": 49, "duration": 200}, ...]}, ...] (maps and tile properties)
    static std::unordered_map<int, std::vector<AnimationFrame>> readAnimations(const nlohmann::json& list)
    {
        std::unordered_map<int, std::vector<AnimationFrame>> animations;
        for (const auto& anim : list)
        {
            auto& frames = animations[anim.at("tile").get<int>()];
            for (const auto& f : anim.at("frames"))
            {
                frames.push_back({f.at("tile").get<int>(), sf::milliseconds(f.at("duration").get<int>())});
            }
        }
        return animations;
    }

    // The tileset's tile properties, which the map editor saves next to the image as
    // "<image file name>.tiles.json" (assets/tileset.png -> assets/tileset.png.tiles.json). Every
    // map that uses the tileset shares them. A tile's flags are added to each cell whose base or
    // Detail tile it is, and its animation replaces one the map has for the same tile (older maps
    // saved their own).
    // baseIndex and detailIndex say which grids of map.ground are the Base and Detail layers.
    // No file: nothing to add. Returns false if the file is broken.
    static bool applyTileProperties(MapData& map, std::size_t baseIndex, std::optional<std::size_t> detailIndex)
    {
        const std::filesystem::path path = map.tileset.string() + ".tiles.json";
        if (!std::filesystem::exists(path))
        {
            return true;
        }

        std::ifstream file(path);
        if (!file.is_open())
        {
            std::cerr << "Unable to open tile properties: " << path << '\n';
            return false;
        }

        try
        {
            nlohmann::json json;
            file >> json;

            // They describe tiles of one size; a map that cuts the image differently doesn't use them.
            if (json.at("tile_width").get<unsigned>() != map.tileSize.x ||
                json.at("tile_height").get<unsigned>() != map.tileSize.y)
            {
                std::cerr << path << " is for other tile sizes than this map; ignoring it\n";
                return true;
            }

            std::unordered_map<int, std::uint8_t> flags;
            for (const auto& entry : json.value("tiles", nlohmann::json::array()))
            {
                const int tile = entry.at("tile").get<int>();
                const int value = entry.value("flags", 0);
                if (tile < 0 || value < 0 || value > 255)
                {
                    std::cerr << "Invalid tile flags in " << path << '\n';
                    return false;
                }
                flags[tile] = static_cast<std::uint8_t>(value);
            }

            // Each cell gets the flags of its Base tile and of its Detail tile, on top of what's painted.
            const auto& base = map.ground[baseIndex];
            for (std::size_t i = 0; i < map.collision.size(); ++i)
            {
                if (const auto it = flags.find(base[i]); it != flags.end())
                {
                    map.collision[i] |= it->second;
                }
                if (detailIndex)
                {
                    if (const auto it = flags.find(map.ground[*detailIndex][i]); it != flags.end())
                    {
                        map.collision[i] |= it->second;
                    }
                }
            }

            for (auto& [tile, frames] : readAnimations(json.value("animations", nlohmann::json::array())))
            {
                map.animations[tile] = std::move(frames);
            }
        }
        catch (const std::exception& e)
        {
            std::cerr << "Failed to read tile properties: " << path << '\n' << e.what() << '\n';
            return false;
        }
        return true;
    }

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

            // Optional: maps saved before it existed have no "music".
            map.music = json.value("music", std::string{});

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

            // Maps from the old editor have only "cells". Opening and saving them in the map editor adds "layers".
            if (!json.contains("layers"))
            {
                std::cerr << "No \"layers\" in " << path << ": it seems to be an invalid map file\n";
                return std::nullopt;
            }

            bool pastObjects = false;
            std::optional<std::size_t> baseIndex;
            std::optional<std::size_t> detailIndex;

            for (const auto& layer : json.at("layers"))
            {
                const std::string kind = layer.at("kind").get<std::string>();
                const std::string name = layer.value("name", kind);

                if (kind == "base" || kind == "detail" || kind == "tiles")
                {
                    auto tiles = layer.at("tiles").get<std::vector<int>>();
                    if (tiles.size() != expectedCount)
                    {
                        std::cerr << "Layer \"" << name << "\" has " << tiles.size() << " tiles, expected "
                                  << expectedCount << ", in: " << path << '\n';
                        return std::nullopt;
                    }
                    if (std::any_of(tiles.begin(), tiles.end(), [](int id) { return id < -1; }))
                    {
                        std::cerr << "Invalid tile ID in layer \"" << name << "\" of: " << path << '\n';
                        return std::nullopt;
                    }

                    if (kind == "base")
                    {
                        baseIndex = map.ground.size();
                    }
                    else if (kind == "detail")
                    {
                        detailIndex = map.ground.size();
                    }

                    // Base and Detail are always ground; other tile layers go over the player once Objects is passed.
                    if (kind == "tiles" && pastObjects)
                    {
                        map.overhead.push_back(std::move(tiles));
                    }
                    else
                    {
                        map.ground.push_back(std::move(tiles));
                    }
                }
                else if (kind == "objects")
                {
                    pastObjects = true;

                    for (const auto& entry : layer.value("objects", nlohmann::json::array()))
                    {
                        MapObject object;
                        object.id = entry.at("id").get<int>();
                        object.name = entry.value("name", "");
                        object.type = entry.value("type", "");
                        object.bounds = sf::IntRect({entry.at("x").get<int>(), entry.at("y").get<int>()},
                                                    {entry.value("width", 0), entry.value("height", 0)});
                        if (entry.contains("tile"))
                        {
                            object.tile = entry.at("tile").get<int>();
                        }

                        // Kept in a variable: looping over items() of a temporary would read freed memory.
                        const auto properties = entry.value("properties", nlohmann::json::object());
                        for (const auto& [key, value] : properties.items())
                        {
                            if (value.is_string())
                            {
                                object.properties[key] = value.get<std::string>();
                            }
                            else if (value.is_boolean())
                            {
                                object.properties[key] = value.get<bool>();
                            }
                            else if (value.is_number_integer())
                            {
                                object.properties[key] = value.get<int>();
                            }
                            else if (value.is_number_float())
                            {
                                object.properties[key] = value.get<double>();
                            }
                        }

                        map.objects.push_back(std::move(object));
                    }
                }
                else if (kind == "collision")
                {
                    const auto flags = layer.at("flags").get<std::vector<int>>();
                    if (flags.size() != expectedCount)
                    {
                        std::cerr << "Collision layer has " << flags.size() << " values, expected " << expectedCount
                                  << ", in: " << path << '\n';
                        return std::nullopt;
                    }

                    std::vector<std::uint8_t> collision;
                    collision.reserve(expectedCount);
                    for (const int value : flags)
                    {
                        if (value < 0 || value > 255)
                        {
                            std::cerr << "Invalid collision flags " << value << " in: " << path << '\n';
                            return std::nullopt;
                        }
                        collision.push_back(static_cast<std::uint8_t>(value));
                    }
                    map.collision = std::move(collision);
                }
                // Any other kind: a layer this game doesn't use. Skip it.
            }

            if (!baseIndex || map.collision.empty())
            {
                std::cerr << "A map needs a Base layer and a Collision layer: " << path << '\n';
                return std::nullopt;
            }

            // Older maps have no "animations" key; json.at() would throw and the whole map would fail to load.
            if (json.contains("animations"))
            {
                map.animations = readAnimations(json.at("animations"));
            }

            // Collision and animations that belong to the tileset's tiles.
            if (!applyTileProperties(map, *baseIndex, detailIndex))
            {
                return std::nullopt;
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
