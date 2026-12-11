#pragma once

#include "IMovementSource.hpp"
#include "direction.hpp"
#include <SFML/Window/Keyboard.hpp>

class KeyboardMovementSource : public IMovementSource
{
private:
    bool jumping = false;
    bool spaceWasPressed = false;

    float jumpVelocity = 0.0f;

    const float gravity = 0.4f;
    const float jumpStrength = 6.0f;
public:
    void getMovementInput(Direction& dir, float& speed, float& jumpOffset) override
    {
        const bool spacePressed = sf::Keyboard::isKeyPressed(sf::Keyboard::Key::Space);

        // Start a new jump.
        if (spacePressed && !spaceWasPressed && !jumping)
        {
            jumping = true;
            jumpVelocity = -jumpStrength;
        }

        spaceWasPressed = spacePressed;

        // Process an ongoing jump.
        if (jumping)
        {
            jumpOffset += jumpVelocity;
            jumpVelocity += gravity;

            if (jumpOffset >= 0.0f)
            {
                jumpOffset = 0.0f;
                jumpVelocity = 0.0f;
                jumping = false;
            }
        }

        speed = 2.0f;

        if (sf::Keyboard::isKeyPressed(sf::Keyboard::Key::W))
        {
            dir = Direction::up;
        }
        else if (sf::Keyboard::isKeyPressed(sf::Keyboard::Key::S))
        {
            dir = Direction::down;
        }
        else if (sf::Keyboard::isKeyPressed(sf::Keyboard::Key::A))
        {
            dir = Direction::left;
        }
        else if (sf::Keyboard::isKeyPressed(sf::Keyboard::Key::D))
        {
            dir = Direction::right;
        }
        else if (sf::Keyboard::isKeyPressed(sf::Keyboard::Key::Space))
        {
            spaceWasPressed = true;
        }
        else
        {
            speed = 0.0f;
        }
    }
};
