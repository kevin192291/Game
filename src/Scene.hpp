// The part of the world around the player: the map they're on, the maps next to it, and the doors.
// Going through a door fades to black and back; walking off the edge of a map into its neighbour
// scrolls the screen across, one screen at a time.
//   Scene scene("assets", hero);
//   if (!scene.start("house1", {42.f, 32.f})) { return 1; }
//   Each update step:  scene.update(dt);
//   Each frame:        scene.draw(window);
//
// Positions are world pixels. Each map is placed where assets/world.json puts it, so a map and its
// neighbours line up, and the hero keeps the same position while walking from one into the other.
#pragma once

#include "Camera.hpp"
#include "Door.hpp"
#include "ICollisionWorld.hpp"
#include "MapLoader.hpp"
#include "TileMap.hpp"
#include "World.hpp"
#include "actor.hpp"

#include <SFML/Graphics.hpp>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <iostream>
#include <memory>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

class Scene : public ICollisionWorld
{
public:
    // assets: the maps folder, with world.json in it.
    Scene(std::filesystem::path assets, Actor& hero) : assets_(std::move(assets)), hero_(hero)
    {
        world_.load(assets_ / "world.json");
    }

    // Put the hero on map `name`, at `position` (pixels from the map's top-left corner).
    // Returns false if the map can't be loaded.
    bool start(const std::string& name, sf::Vector2f position)
    {
        if (!enter(name))
        {
            return false;
        }
        hero_.setCenter(current_->tiles.getPosition() + position);
        doorsAsleep_ = doorAt(hero_.getCenter()) != nullptr;
        mode_ = Mode::Playing;
        return true;
    }

    // One fixed update step: the hero moves, then uses a door or walks into the next map;
    // or a transition goes on. Tile animations play all the time.
    void update(sf::Time dt)
    {
        for (Map* map : nearby_)
        {
            map->tiles.update(dt);
        }

        switch (mode_)
        {
        case Mode::Playing:
            hero_.moveCharacter(*this);
            if (!current_->tiles.bounds().contains(hero_.getCenter()))
            {
                walkIntoNeighbour();
            }
            else
            {
                useDoor();
            }
            break;

        case Mode::Scrolling:
            progress_ += dt / ScrollTime;
            if (progress_ >= 1.f)
            {
                previous_ = nullptr;
                mode_ = Mode::Playing;
            }
            break;

        case Mode::FadingOut:
            progress_ += dt / FadeTime;
            if (progress_ >= 1.f)
            {
                goThrough(door_);
                progress_ = 0.f;
                mode_ = Mode::FadingIn;
            }
            break;

        case Mode::FadingIn:
            progress_ += dt / FadeTime;
            if (progress_ >= 1.f)
            {
                mode_ = Mode::Playing;
            }
            break;
        }
    }

    // The maps, the hero, and the fade if one is going on. Sets the target's view.
    void draw(sf::RenderTarget& target) const
    {
        const sf::Vector2f center = cameraNow();
        target.setView(screenView(center, target.getSize()));

        // While scrolling, the map being left is on screen too.
        std::vector<const Map*> shown = {current_};
        if (mode_ == Mode::Scrolling && previous_ != nullptr)
        {
            shown.push_back(previous_);
        }

        for (const Map* map : shown)
        {
            map->tiles.drawGround(target);
        }
        // Tile objects go here (step 3).
        target.draw(hero_);
        for (const Map* map : shown)
        {
            map->tiles.drawOverhead(target);
        }
        hero_.drawCollisionBounds(target); // debugging aid: on top of everything

        if (mode_ == Mode::FadingOut || mode_ == Mode::FadingIn)
        {
            const float dark = std::clamp(mode_ == Mode::FadingOut ? progress_ : 1.f - progress_, 0.f, 1.f);
            sf::RectangleShape cover(ScreenSize);
            cover.setPosition(center - ScreenSize / 2.f);
            cover.setFillColor(sf::Color(0, 0, 0, static_cast<std::uint8_t>(255.f * dark)));
            target.draw(cover);
        }
    }

    // Blocked by solid cells of the map the hero is on and of its neighbours, and by the edge of the world:
    // any part of the body that's on no map at all.
    bool collides(const sf::FloatRect& bounds) const override
    {
        for (const Map* map : nearby_)
        {
            if (map->tiles.collidesInside(bounds))
            {
                return true;
            }
        }

        const sf::Vector2f corners[4] = {bounds.position, bounds.position + sf::Vector2f{bounds.size.x, 0.f},
                                         bounds.position + sf::Vector2f{0.f, bounds.size.y}, bounds.position + bounds.size};
        for (const sf::Vector2f& corner : corners)
        {
            const auto onMap = [&corner](const Map* map) { return touches(map->tiles.bounds(), corner); };
            if (std::none_of(nearby_.begin(), nearby_.end(), onMap))
            {
                return true;
            }
        }
        return false;
    }

    // The map the hero is on.
    const std::string& mapName() const { return current_->name; }

    // True while the screen scrolls or fades: the hero can't move.
    bool inTransition() const { return mode_ != Mode::Playing; }

private:
    static constexpr sf::Time ScrollTime = sf::seconds(0.5f); // walking into the next map
    static constexpr sf::Time FadeTime = sf::seconds(0.2f);   // each half of going through a door

    enum class Mode
    {
        Playing,   // the hero walks around
        Scrolling, // the camera moves from the map just left to the one just entered
        FadingOut, // the screen goes black before the hero goes through door_
        FadingIn,  // the screen comes back on the other side
    };

    struct Map
    {
        std::string name;
        TileMap tiles;           // placed in the world: tiles.getPosition() is the map's top-left corner
        std::vector<Door> doors; // zones in world pixels
    };

    // `point` is on the rectangle or on its edge.
    static bool touches(const sf::FloatRect& r, sf::Vector2f point)
    {
        return point.x >= r.position.x && point.x <= r.position.x + r.size.x && point.y >= r.position.y &&
               point.y <= r.position.y + r.size.y;
    }

    // The loaded map called `name`, loading it if needed. nullptr if it can't be (MapLoader prints why).
    Map* load(const std::string& name)
    {
        if (const auto it = maps_.find(name); it != maps_.end())
        {
            return it->second.get();
        }

        const auto data = MapLoader(assets_).load(name);
        if (!data)
        {
            return nullptr;
        }
        auto map = std::make_unique<Map>();
        map->name = name;
        if (!map->tiles.load(*data))
        {
            std::cerr << "Can't load the tileset of map " << name << ": " << data->tileset << '\n';
            return nullptr;
        }
        const sf::Vector2f origin = world_.origin(name);
        map->tiles.setPosition(origin);
        for (const MapObject& object : data->objects)
        {
            if (auto door = doorFrom(object, name))
            {
                door->zone.position += origin;
                map->doors.push_back(std::move(*door));
            }
        }
        return maps_.emplace(name, std::move(map)).first->second.get();
    }

    // Make `name` the map the hero is on, with its neighbours loaded. Maps that are neither are let go.
    // Returns false, and changes nothing, if the map can't be loaded.
    bool enter(const std::string& name)
    {
        Map* map = load(name);
        if (map == nullptr)
        {
            return false;
        }
        current_ = map;
        nearby_ = {map};
        for (const std::string& next : world_.neighbours(name))
        {
            // A neighbour that can't be loaded stays a wall (MapLoader printed why).
            if (Map* neighbour = load(next))
            {
                nearby_.push_back(neighbour);
            }
        }
        std::erase_if(maps_, [this](const auto& entry)
                      { return std::find(nearby_.begin(), nearby_.end(), entry.second.get()) == nearby_.end(); });
        return true;
    }

    // The hero's middle has left the map: they're on a neighbour now. Scroll over to it.
    void walkIntoNeighbour()
    {
        const sf::Vector2f at = hero_.getCenter();
        for (Map* map : nearby_)
        {
            if (map != current_ && map->tiles.bounds().contains(at))
            {
                scrollFrom_ = cameraCenter(at, current_->tiles.bounds());
                previous_ = current_;
                enter(map->name); // already loaded, so this can't fail; the map just left is one of its neighbours
                scrollTo_ = cameraCenter(at, current_->tiles.bounds());
                progress_ = 0.f;
                mode_ = Mode::Scrolling;
                return;
            }
        }
    }

    // The door of the hero's map under `point`, if any.
    const Door* doorAt(sf::Vector2f point) const
    {
        for (const Door& door : current_->doors)
        {
            if (door.zone.contains(point))
            {
                return &door;
            }
        }
        return nullptr;
    }

    // If the hero's middle is on a door, start going through it. After arriving on a door, doors wait
    // until the hero has stepped off it, so they don't go straight back.
    void useDoor()
    {
        const Door* door = doorAt(hero_.getCenter());
        if (door == nullptr)
        {
            doorsAsleep_ = false;
            return;
        }
        if (!doorsAsleep_)
        {
            door_ = *door;
            progress_ = 0.f;
            mode_ = Mode::FadingOut;
        }
    }

    // Put the hero on the door's arrival cell, in the middle of it, facing the door's way.
    void goThrough(const Door& door)
    {
        const std::string target = door.toMap.empty() ? current_->name : door.toMap;
        const Map* map = load(target);
        if (map == nullptr || !map->tiles.inBounds(door.toCell.x, door.toCell.y))
        {
            std::cerr << "Door \"" << door.name << "\" on " << current_->name << " leads to " << target << " cell ("
                      << door.toCell.x << ", " << door.toCell.y << "), which "
                      << (map == nullptr ? "can't be loaded" : "is outside that map") << '\n';
            doorsAsleep_ = true; // the hero is still on it: don't try again until they step off
            return;
        }

        enter(target);
        const sf::Vector2f tile(current_->tiles.tileSize());
        const sf::Vector2f cell(door.toCell);
        hero_.setCenter(current_->tiles.getPosition() + sf::Vector2f{(cell.x + 0.5f) * tile.x, (cell.y + 0.5f) * tile.y});
        if (door.facing)
        {
            hero_.setDirection(*door.facing);
        }
        doorsAsleep_ = doorAt(hero_.getCenter()) != nullptr;
    }

    // Where the camera looks now.
    sf::Vector2f cameraNow() const
    {
        if (mode_ == Mode::Scrolling)
        {
            const float t = std::clamp(progress_, 0.f, 1.f);
            const sf::Vector2f at = scrollFrom_ + (scrollTo_ - scrollFrom_) * t;
            return {std::round(at.x), std::round(at.y)};
        }
        return cameraCenter(hero_.getCenter(), current_->tiles.bounds());
    }

    std::filesystem::path assets_;
    Actor& hero_;
    WorldLayout world_;

    std::unordered_map<std::string, std::unique_ptr<Map>> maps_; // loaded maps: current_ and its neighbours
    Map* current_ = nullptr;
    std::vector<Map*> nearby_; // current_ first, then its neighbours

    Mode mode_ = Mode::Playing;
    float progress_ = 0.f;        // 0 to 1 through the current transition
    const Map* previous_ = nullptr; // while scrolling: the map just left
    sf::Vector2f scrollFrom_;
    sf::Vector2f scrollTo_;
    Door door_;                   // while fading: the door being gone through
    bool doorsAsleep_ = false;    // arrived on a door: doors do nothing until the hero steps off it
};
