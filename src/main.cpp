// A fixed-timestep loop: the game always advances in steps of exactly 1/60 s, however fast frames are drawn,
// so movement and physics behave the same on every machine.
#include "hero.hpp"
#include <SFML/Graphics.hpp>

#include <algorithm>
#include <memory>
#include "KeyboardMovement.hpp"
#include "TileMap.hpp"

namespace
{
    const sf::Time TimePerUpdate = sf::seconds(1.f / 60.f);
    const sf::Vector2f WindowSize{800.f, 600.f};
}

int main()
{
    sf::RenderWindow window(sf::VideoMode(sf::Vector2u(WindowSize)), "Fixed Timestep");
    window.setVerticalSyncEnabled(true);

    sf::Clock clock;
    sf::Time accumulator = sf::Time::Zero;

    // Setup the Map
    TileMap map;
    if(!map.load("house1"))
    {
        return 1;
    }
    



    // Setup the player
    Hero* link = new Hero(42, 32, std::make_unique<KeyboardMovementSource>());

    while (window.isOpen())
    {
        while (const std::optional event = window.pollEvent())
        {
            if (event->is<sf::Event::Closed>())
            {
                window.close();
            }
        }

        // Capped, so a long stall (dragging the window) doesn't run hundreds of catch-up steps.
        accumulator += std::min(clock.restart(), sf::seconds(0.25f));

        while (accumulator >= TimePerUpdate)
        {
            link->moveCharacter(map);
            map.update(TimePerUpdate);

            accumulator -= TimePerUpdate;
        }

        window.clear();
        window.draw(map);
        window.draw(*link);
        link->drawCollisionBounds(window);

        window.display();
    }
}
