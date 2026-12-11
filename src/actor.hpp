#pragma once

#include "direction.hpp"
#include "IMovementSource.hpp"

#include <SFML/System/Vector2.hpp>
#include <memory>
#include <SFML/Graphics.hpp>
#include <SFML/Graphics/Transformable.hpp>
#include <SFML/Graphics/Drawable.hpp>
#include "TileMap.hpp"

class Actor : public sf::Drawable, public sf::Transformable
{
private:
    std::unique_ptr<IMovementSource> movementSource;

    void draw(sf::RenderTarget& target, sf::RenderStates states) const override
    {
        // Adding this object's transform makes every part follow its position, rotation and scale.
        states.transform *= getTransform();
        target.draw(body_, states);
    }

    sf::FloatRect getCollisionBounds(float x, float y) const
    {
        const sf::Vector2f size = body_.getSize();
        return sf::FloatRect{{x - size.x / 2.f, y - size.y / 2.f}, size};
    }

    sf::RectangleShape body_;
protected:
    float pos_x;
    float pos_y;
    Direction direction;
    float speed;
    float jumpOffset = 0.0f;

    float hp;
    int ap;
public:
    Actor(float x, float y, std::unique_ptr<IMovementSource> source) : movementSource(std::move(source))
    {
        pos_x = x;
        pos_y = y;

        body_.setSize({16.f, 16.f});
        body_.setOrigin(body_.getSize() / 2.f);
        body_.setFillColor(sf::Color(80, 160, 255));
    }

    void update(sf::Time dt) { rotate(sf::degrees(45.f * dt.asSeconds())); }

    void setMovementSource(std::unique_ptr<IMovementSource> source) { movementSource = std::move(source); }

    void moveCharacter(const TileMap& map)
    {
        if (!movementSource)
            return;

        movementSource->getMovementInput(direction, speed, jumpOffset);

        // Calculate proposed movement.
        float dx = 0.f;
        float dy = 0.f;

        switch (direction)
        {
        case Direction::up:
            dy = -speed;
            break;

        case Direction::down:
            dy = speed;
            break;

        case Direction::left:
            dx = -speed;
            break;

        case Direction::right:
            dx = speed;
            break;

        default:
            break;
        }

        // Check horizontal movement.
        if (!map.collides(getCollisionBounds(pos_x + dx, pos_y)))
        {
            pos_x += dx;
        }

        // Check vertical movement.
        if (!map.collides(getCollisionBounds(pos_x, pos_y + dy)))
        {
            pos_y += dy;
        }

        // Update visual position.
        body_.setPosition({pos_x, pos_y + jumpOffset});
    }

    void drawCollisionBounds(sf::RenderTarget& target) const
    {
        const auto bounds = getCollisionBounds(pos_x, pos_y);

        sf::RectangleShape hitbox(bounds.size);

        hitbox.setPosition(bounds.position);
        hitbox.setFillColor(sf::Color::Transparent);
        hitbox.setOutlineColor(sf::Color::Red);
        hitbox.setOutlineThickness(1.f);

        target.draw(hitbox);
    }
};
