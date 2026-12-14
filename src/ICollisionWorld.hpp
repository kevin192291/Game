// Anything an actor can bump into: one map (TileMap), or the maps around the player (Scene).
// Actor::moveCharacter() asks it before every step.
#pragma once

#include <SFML/Graphics/Rect.hpp>

class ICollisionWorld
{
public:
    virtual ~ICollisionWorld() = default;

    // True if a body covering `bounds` (world pixels) would overlap something solid.
    virtual bool collides(const sf::FloatRect& bounds) const = 0;
};
