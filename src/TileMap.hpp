// A grid of tiles from one tileset image, drawn with a single vertex array (one draw call for the map).
//   const std::vector<int> level = {0, 0, 1, 2,  0, 3, 3, 2};   // 4 wide, 2 high; -1 leaves a gap
//   TileMap map;
//   if (!map.load("assets/tileset.png", {32, 32}, level, {4, 2})) { return 1; }
//   In the loop:  window.draw(map);
// Animated tiles (from the map JSON's "animations") advance with map.update(dt) once per update step.
#pragma once

#include "MapLoader.hpp"
#include "TileFlags.hpp"
#include "tile.hpp"
#include <SFML/Graphics.hpp>

#include <SFML/Graphics/Rect.hpp>
#include <SFML/System/Time.hpp>
#include <SFML/System/Vector2.hpp>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <unordered_map>
#include <vector>

class TileMap : public sf::Drawable, public sf::Transformable
{
public:
    // tiles: size.x * size.y tile numbers, row by row. Tile n is the n-th tileSize square of the tileset,
    // counted left to right, then top to bottom. Returns false if the tileset can't be loaded.
    // animations: base tile id -> frames. Every cell using a base tile plays its frames in a loop.
    bool load(const std::filesystem::path& tileset, sf::Vector2u tileSize, const std::vector<Tile>& tiles,
              sf::Vector2u size, const std::unordered_map<int, std::vector<AnimationFrame>>& animations = {})
    {
        if (!tileset_.loadFromFile(tileset) || tiles.size() < std::size_t{size.x} * size.y)
        {
            return false;
        }

        // Animations start over on every load. Frames without a positive duration are dropped,
        // so update() can always find the current frame.
        animated_.clear();
        elapsed_ = sf::Time::Zero;
        for (const auto& [base, frames] : animations)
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
                animated_.emplace(base, std::move(anim));
            }
        }

        // initialize collision
        mapSize_ = size;
        tileSize_ = tileSize;
        collision_.assign(std::size_t(size.x) * size.y, TILE_NONE);

        // const unsigned columns = tileset_.getSize().x / tileSize.x;
        columns_ = tileset_.getSize().x / tileSize.x;
        const sf::Vector2f tile(tileSize);

        // SFML 3 has no quads: each tile is two triangles, six vertices, made from the square's 4 corners.
        const sf::Vector2f corners[4] = {{0.f, 0.f}, {tile.x, 0.f}, {0.f, tile.y}, {tile.x, tile.y}};

        vertices_.setPrimitiveType(sf::PrimitiveType::Triangles);
        vertices_.clear(); // so gaps don't keep tiles from an earlier load
        vertices_.resize(std::size_t{size.x} * size.y * 6);

        for (unsigned y = 0; y < size.y; ++y)
        {
            for (unsigned x = 0; x < size.x; ++x)
            {

                // Build out Collision:
                const std::size_t index = std::size_t{y} * size.x + x;

                const Tile& currentTile = tiles[index];

                const int number = currentTile.id;

                collision_[index] = currentTile.flags;

                // Build the Rendering (visual) data
                sf::Vertex* triangles = &vertices_[index * 6];
                if (number < 0 || columns_ == 0)
                {
                    continue; // all six vertices stay at (0, 0): nothing is drawn
                }
                const sf::Vector2f pos{x * tile.x, y * tile.y};
                for (int i = 0; i < 6; ++i)
                {
                    triangles[i].position = pos + corners[order_[i]];
                }
                setTileTexture(index, number);

                // Remember which cells show an animated tile, so update() only touches those.
                if (const auto it = animated_.find(number); it != animated_.end())
                {
                    it->second.cells.push_back(index);
                }
            }
        }

        // Animations nobody uses on this map cost nothing; the rest start on their first frame.
        std::erase_if(animated_, [](const auto& entry) { return entry.second.cells.empty(); });
        for (auto& entry : animated_)
        {
            showFrame(entry.second, 0);
        }
        return true;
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

    bool load(const std::string& name)
    {
        MapLoader loader("assets");

        const auto data = loader.load(name);

        if (!data)
            return false;

        return load(data->tileset, data->tileSize, data->tiles, data->mapSize, data->animations);
    }

    bool inBounds(int x, int y) const
    {
        return x >= 0 && y >= 0 && static_cast<unsigned>(x) < mapSize_.x && static_cast<unsigned>(y) < mapSize_.y;
    }

    std::uint8_t getTileFlags(int x, int y) const
    {
        if (!inBounds(x, y))
            return TILE_SOLID;
        return collision_[std::size_t{y} * mapSize_.x + x];
    }

    bool isSolid(int x, int y) const { return (getTileFlags(x, y) & TILE_SOLID) != 0; }

    bool collides(const sf::FloatRect& worldBounds) const
    {
        if (tileSize_.x == 0 || tileSize_.y == 0)
            return true;

        const sf::FloatRect bounds = getInverseTransform().transformRect(worldBounds);

        if (bounds.size.x <= 0.f || bounds.size.y <= 0.f)
            return false;

        const float tileWidth = static_cast<float>(tileSize_.x);
        const float tileHeight = static_cast<float>(tileSize_.y);

        const int left = static_cast<int>(std::floor(bounds.position.x / tileWidth));

        const int top = static_cast<int>(std::floor(bounds.position.y / tileHeight));

        const int right = static_cast<int>(std::ceil((bounds.position.x + bounds.size.x) / tileWidth)) - 1;

        const int bottom = static_cast<int>(std::ceil((bounds.position.y + bounds.size.y) / tileHeight)) - 1;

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

private:
    struct AnimatedTile
    {
        std::vector<AnimationFrame> frames;
        sf::Time length;                // all frame durations added up: one loop
        std::vector<std::size_t> cells; // every map cell showing this tile
        std::size_t current = 0;        // frame those cells show now
    };

    void showFrame(AnimatedTile& anim, std::size_t frame)
    {
        anim.current = frame;
        for (const std::size_t cell : anim.cells)
        {
            setTileTexture(cell, anim.frames[frame].tile);
        }
    }

    // Point one cell's six vertices at tile `number` in the tileset. Only touches texCoords;
    // positions are set once in load(), so an animation frame change only needs this.
    void setTileTexture(std::size_t cell, int number)
    {
        const unsigned rows = tileset_.getSize().y / tileSize_.y;
        if (number < 0 || columns_ == 0 || static_cast<unsigned>(number) >= columns_ * rows)
        {
            return; // not a real tile: leave the cell as it is
        }

        const sf::Vector2f tile(tileSize_);
        const sf::Vector2f corners[4] = {{0.f, 0.f}, {tile.x, 0.f}, {0.f, tile.y}, {tile.x, tile.y}};
        const sf::Vector2f tex{(number % columns_) * tile.x, (number / columns_) * tile.y};

        sf::Vertex* triangles = &vertices_[cell * 6];
        for (int i = 0; i < 6; ++i)
        {
            triangles[i].texCoords = tex + corners[order_[i]];
        }
    }

    void draw(sf::RenderTarget& target, sf::RenderStates states) const override
    {
        states.transform *= getTransform();
        states.texture = &tileset_;
        target.draw(vertices_, states);
    }

    sf::Texture tileset_;
    sf::VertexArray vertices_;

    sf::Vector2u mapSize_;
    sf::Vector2u tileSize_;

    std::vector<std::uint8_t> collision_;

    unsigned columns_ = 0;                               // tiles per row in the tileset
    static constexpr int order_[6] = {0, 1, 2, 2, 1, 3}; // corner order for the two triangles

    std::unordered_map<int, AnimatedTile> animated_; // keyed by the tile id placed on the map
    sf::Time elapsed_;                               // time since load, drives every animation
};
