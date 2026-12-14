// The map on screen: its tile layers, drawn from one tileset image, and its collision.
//   TileMap map;
//   if (!map.load("house1")) { return 1; }   // assets/house1.json, read by MapLoader
//   Each update step:  map.update(dt);       // tile animations
//   Each frame:        map.drawGround(window);     // Base, Detail and the tile layers under Objects
//                      window.draw(hero);
//                      map.drawOverhead(window);   // tile layers above Objects: roofs, tree tops
// window.draw(map) draws both parts at once, for when nothing goes in between.
// map.setPosition() moves the map in the world (Scene puts each map where world.json says); collision
// follows it.
//
// Every tile is a square of six vertices in one vertex list: the ground squares first, then the overhead
// ones, each layer's squares after the one below it. So each part is a single draw call, and a layer covers
// the ones under it except where its tiles are see-through. Empty cells get no square.
#pragma once

#include "ICollisionWorld.hpp"
#include "MapData.hpp"
#include "MapLoader.hpp"
#include "TileFlags.hpp"
#include "tile.hpp"
#include <SFML/Graphics.hpp>

#include <SFML/Graphics/Rect.hpp>
#include <SFML/System/Time.hpp>
#include <SFML/System/Vector2.hpp>
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <string>
#include <unordered_map>
#include <vector>

class TileMap : public sf::Drawable, public sf::Transformable, public ICollisionWorld
{
public:
    // assets/<name>.json. Returns false if the map or its tileset can't be loaded (MapLoader prints why).
    bool load(const std::string& name)
    {
        const auto data = MapLoader("assets").load(name);
        return data && load(*data);
    }

    // A map MapLoader has read. Returns false if the tileset can't be loaded or a grid has the wrong size.
    bool load(const MapData& data)
    {
        const std::size_t cellCount = std::size_t{data.mapSize.x} * data.mapSize.y;
        const auto rightSize = [cellCount](const std::vector<int>& grid) { return grid.size() == cellCount; };
        if (cellCount == 0 || data.tileSize.x == 0 || data.tileSize.y == 0 || data.collision.size() != cellCount ||
            !std::all_of(data.ground.begin(), data.ground.end(), rightSize) ||
            !std::all_of(data.overhead.begin(), data.overhead.end(), rightSize) || !tileset_.loadFromFile(data.tileset))
        {
            return false;
        }

        mapSize_ = data.mapSize;
        tileSize_ = data.tileSize;
        columns_ = tileset_.getSize().x / tileSize_.x;
        tileCount_ = columns_ * (tileset_.getSize().y / tileSize_.y);
        collision_ = data.collision;
        startAnimations(data.animations);

        // Room for exactly the squares there will be.
        std::size_t squares = 0;
        for (const auto* layers : {&data.ground, &data.overhead})
        {
            for (const auto& grid : *layers)
            {
                squares += std::count_if(grid.begin(), grid.end(), [this](int id) { return isTile(id); });
            }
        }
        vertices_.clear();
        vertices_.reserve(squares * 6);

        for (const auto& grid : data.ground)
        {
            placeLayer(grid);
        }
        groundEnd_ = vertices_.size();
        // Tile objects will go here, between the two parts (step 3).
        for (const auto& grid : data.overhead)
        {
            placeLayer(grid);
        }

        // Animations nobody uses on this map cost nothing; the rest start on their first frame.
        std::erase_if(animated_, [](const auto& entry) { return entry.second.squares.empty(); });
        for (auto& entry : animated_)
        {
            showFrame(entry.second, 0);
        }
        return true;
    }

    // A level written as code, as the map editor's C++ export writes it. tiles: size.x * size.y tiles (id and
    // collision flags), row by row. Tile n is the n-th tileSize square of the tileset, counted left to right,
    // then top to bottom; -1 leaves a gap. detail: tile ids drawn over them (-1: nothing), or empty.
    // animations: tile id -> frames; every cell showing that tile plays them in a loop.
    bool load(const std::filesystem::path& tileset, sf::Vector2u tileSize, const std::vector<Tile>& tiles,
              sf::Vector2u size, const std::unordered_map<int, std::vector<AnimationFrame>>& animations = {},
              const std::vector<int>& detail = {})
    {
        const std::size_t cellCount = std::size_t{size.x} * size.y;
        if (tiles.size() < cellCount || (!detail.empty() && detail.size() < cellCount))
        {
            return false;
        }

        MapData data;
        data.tileset = tileset;
        data.tileSize = tileSize;
        data.mapSize = size;
        data.animations = animations;
        std::vector<int> base(cellCount);
        data.collision.resize(cellCount);
        for (std::size_t i = 0; i < cellCount; ++i)
        {
            base[i] = tiles[i].id;
            data.collision[i] = tiles[i].flags;
        }
        data.ground.push_back(std::move(base));
        if (!detail.empty())
        {
            data.ground.emplace_back(detail.begin(), detail.begin() + static_cast<std::ptrdiff_t>(cellCount));
        }
        return load(data);
    }

    // Advance tile animations by dt. Call once per fixed update step.
    void update(sf::Time dt)
    {
        elapsed_ += dt;
        for (auto& entry : animated_)
        {
            AnimatedTile& anim = entry.second;

            // Where we are inside one loop of the animation, then which frame covers that moment.
            sf::Time t = elapsed_ % anim.length;
            std::size_t frame = 0;
            while (t >= anim.frames[frame].duration)
            {
                t -= anim.frames[frame].duration;
                ++frame;
            }

            if (frame != anim.current)
            {
                showFrame(anim, frame);
            }
        }
    }

    // Base, Detail and the tile layers under the Objects layer. Draw it before the hero.
    void drawGround(sf::RenderTarget& target, sf::RenderStates states = sf::RenderStates::Default) const
    {
        drawRange(target, states, 0, groundEnd_);
    }

    // The tile layers above the Objects layer (roofs, tree tops). Draw it after the hero, to cover them.
    void drawOverhead(sf::RenderTarget& target, sf::RenderStates states = sf::RenderStates::Default) const
    {
        drawRange(target, states, groundEnd_, vertices_.size());
    }

    // The map's size in pixels.
    sf::Vector2f pixelSize() const
    {
        return {static_cast<float>(mapSize_.x * tileSize_.x), static_cast<float>(mapSize_.y * tileSize_.y)};
    }

    // Where the map is in the world, in pixels.
    sf::FloatRect bounds() const { return {getPosition(), pixelSize()}; }

    sf::Vector2u tileSize() const { return tileSize_; }

    bool inBounds(int x, int y) const
    {
        return x >= 0 && y >= 0 && static_cast<unsigned>(x) < mapSize_.x && static_cast<unsigned>(y) < mapSize_.y;
    }

    // Cell (x, y)'s collision: what's painted plus its Base and Detail tiles' flags. Outside the map: solid.
    std::uint8_t getTileFlags(int x, int y) const
    {
        if (!inBounds(x, y))
            return TILE_SOLID;
        return collision_[static_cast<std::size_t>(y) * mapSize_.x + static_cast<std::size_t>(x)];
    }

    bool isSolid(int x, int y) const { return (getTileFlags(x, y) & TILE_SOLID) != 0; }

    // True if `worldBounds` overlaps a solid cell. Everything outside the map counts as solid.
    bool collides(const sf::FloatRect& worldBounds) const override { return collides(worldBounds, true); }

    // The same, but only for the part of `worldBounds` inside the map: outside it, another map decides.
    bool collidesInside(const sf::FloatRect& worldBounds) const { return collides(worldBounds, false); }

private:
    bool collides(const sf::FloatRect& worldBounds, bool outsideIsSolid) const
    {
        if (tileSize_.x == 0 || tileSize_.y == 0)
            return outsideIsSolid;

        const sf::FloatRect bounds = getInverseTransform().transformRect(worldBounds);

        if (bounds.size.x <= 0.f || bounds.size.y <= 0.f)
            return false;

        const float tileWidth = static_cast<float>(tileSize_.x);
        const float tileHeight = static_cast<float>(tileSize_.y);

        int left = static_cast<int>(std::floor(bounds.position.x / tileWidth));

        int top = static_cast<int>(std::floor(bounds.position.y / tileHeight));

        int right = static_cast<int>(std::ceil((bounds.position.x + bounds.size.x) / tileWidth)) - 1;

        int bottom = static_cast<int>(std::ceil((bounds.position.y + bounds.size.y) / tileHeight)) - 1;

        if (!outsideIsSolid)
        {
            left = std::max(left, 0);
            top = std::max(top, 0);
            right = std::min(right, static_cast<int>(mapSize_.x) - 1);
            bottom = std::min(bottom, static_cast<int>(mapSize_.y) - 1);
        }

        for (int y = top; y <= bottom; ++y)
        {
            for (int x = left; x <= right; ++x)
            {
                if (isSolid(x, y))
                    return true;
            }
        }

        return false;
    }

    struct AnimatedTile
    {
        std::vector<AnimationFrame> frames;
        sf::Time length;                  // all frame durations added up: one loop
        std::vector<std::size_t> squares; // every square showing this tile, on any layer
        std::size_t current = 0;          // frame those squares show now
    };

    // Animations start over on every load. Frames without a positive duration are dropped,
    // so update() can always find the current frame.
    void startAnimations(const std::unordered_map<int, std::vector<AnimationFrame>>& animations)
    {
        animated_.clear();
        elapsed_ = sf::Time::Zero;
        for (const auto& [tile, frames] : animations)
        {
            AnimatedTile anim;
            for (const AnimationFrame& frame : frames)
            {
                if (frame.duration > sf::Time::Zero)
                {
                    anim.frames.push_back(frame);
                    anim.length += frame.duration;
                }
            }
            if (!anim.frames.empty())
            {
                animated_.emplace(tile, std::move(anim));
            }
        }
    }

    void showFrame(AnimatedTile& anim, std::size_t frame)
    {
        anim.current = frame;
        for (const std::size_t square : anim.squares)
        {
            setTileTexture(square, anim.frames[frame].tile);
        }
    }

    // A tile the tileset has. Anything else (-1, or past the end of the image) is drawn as nothing.
    bool isTile(int number) const { return number >= 0 && static_cast<unsigned>(number) < tileCount_; }

    // One square for each tile of a layer, added after everything placed so far.
    void placeLayer(const std::vector<int>& grid)
    {
        for (std::size_t i = 0; i < grid.size(); ++i)
        {
            placeTile(static_cast<unsigned>(i % mapSize_.x), static_cast<unsigned>(i / mapSize_.x), grid[i]);
        }
    }

    // A new square showing tile `number` at cell (x, y).
    void placeTile(unsigned x, unsigned y, int number)
    {
        if (!isTile(number))
        {
            return;
        }
        const sf::Vector2f tile(tileSize_);
        // SFML 3 has no quads: each tile is two triangles, six vertices, made from the square's 4 corners.
        const sf::Vector2f corners[4] = {{0.f, 0.f}, {tile.x, 0.f}, {0.f, tile.y}, {tile.x, tile.y}};
        const sf::Vector2f pos{x * tile.x, y * tile.y};
        const std::size_t square = vertices_.size() / 6;
        vertices_.resize(vertices_.size() + 6);
        for (int i = 0; i < 6; ++i)
        {
            vertices_[square * 6 + i].position = pos + corners[order_[i]];
        }
        setTileTexture(square, number);

        // Remember which squares show an animated tile, so update() only touches those.
        if (const auto it = animated_.find(number); it != animated_.end())
        {
            it->second.squares.push_back(square);
        }
    }

    // Point one square's six vertices at tile `number` in the tileset. Only touches texCoords;
    // positions are set once in load(), so an animation frame change only needs this.
    void setTileTexture(std::size_t square, int number)
    {
        if (!isTile(number))
        {
            return; // not a real tile: leave the square as it is
        }

        const sf::Vector2f tile(tileSize_);
        const sf::Vector2f corners[4] = {{0.f, 0.f}, {tile.x, 0.f}, {0.f, tile.y}, {tile.x, tile.y}};
        const unsigned column = static_cast<unsigned>(number) % columns_;
        const unsigned row = static_cast<unsigned>(number) / columns_;   // whole rows above this tile
        const sf::Vector2f tex{static_cast<float>(column) * tile.x, static_cast<float>(row) * tile.y};

        for (int i = 0; i < 6; ++i)
        {
            vertices_[square * 6 + i].texCoords = tex + corners[order_[i]];
        }
    }

    void drawRange(sf::RenderTarget& target, sf::RenderStates states, std::size_t begin, std::size_t end) const
    {
        if (begin >= end)
        {
            return;
        }
        states.transform *= getTransform();
        states.texture = &tileset_;
        target.draw(vertices_.data() + begin, end - begin, sf::PrimitiveType::Triangles, states);
    }

    void draw(sf::RenderTarget& target, sf::RenderStates states) const override
    {
        drawRange(target, states, 0, vertices_.size());
    }

    sf::Texture tileset_;
    std::vector<sf::Vertex> vertices_; // ground squares, then overhead squares; six vertices each
    std::size_t groundEnd_ = 0;        // where the overhead squares start in vertices_

    sf::Vector2u mapSize_;
    sf::Vector2u tileSize_;

    std::vector<std::uint8_t> collision_;

    unsigned columns_ = 0;                               // tiles per row in the tileset
    unsigned tileCount_ = 0;                             // tiles in the tileset
    static constexpr int order_[6] = {0, 1, 2, 2, 1, 3}; // corner order for the two triangles

    std::unordered_map<int, AnimatedTile> animated_; // keyed by the tile id placed on the map
    sf::Time elapsed_;                               // time since load, drives every animation
};
