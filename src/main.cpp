// A fixed-timestep loop: the game always advances in steps of exactly 1/60 s, however fast frames are drawn,
// so movement and physics behave the same on every machine.
#include "hero.hpp"
#include <SFML/Graphics.hpp>

#include <algorithm>
#include <memory>
#include "KeyboardMovement.hpp"
#include "Scene.hpp"

namespace
{
    const sf::Time TimePerUpdate = sf::seconds(1.f / 60.f);
    const sf::Vector2f WindowSize = ScreenSize * 3.f;   // 960 x 720: every pixel of the art 3 x 3
}

int main()
{
    sf::RenderWindow window(sf::VideoMode(sf::Vector2u(WindowSize)), "Fixed Timestep");
    window.setVerticalSyncEnabled(true);

    sf::Clock clock;
    sf::Time accumulator = sf::Time::Zero;

    // Setup the player
    Hero* link = new Hero(42, 32, std::make_unique<KeyboardMovementSource>());

    // Setup the world: the maps in assets/, placed as world.json says. The hero starts on house1.
    Scene scene("assets", *link);
    if (!scene.start("house1", {42.f, 32.f}))
    {
        return 1;
    }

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
            scene.update(TimePerUpdate);

            accumulator -= TimePerUpdate;
        }

        window.clear();
        scene.draw(window);

        window.display();
    }
}
