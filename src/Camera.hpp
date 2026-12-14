// What part of the world the window shows.
//   window.setView(screenView(cameraCenter(hero.getCenter(), map.bounds()), window.getSize()));
#pragma once

#include <SFML/Graphics/Rect.hpp>
#include <SFML/Graphics/View.hpp>
#include <SFML/System/Vector2.hpp>
#include <algorithm>
#include <cmath>

// One screen of the game: a cell of the world grid (cell_width x cell_height in assets/world.json).
inline constexpr sf::Vector2f ScreenSize{320.f, 240.f};

// Where the camera looks to show one screen around `focus` (the hero) without leaving `map` (the map's place
// in the world, in pixels). Along a side where the map is smaller than the screen, the map sits in the middle.
// Whole pixels, so the tiles don't shimmer while the camera moves.
inline sf::Vector2f cameraCenter(sf::Vector2f focus, const sf::FloatRect& map)
{
    const auto follow = [](float focus, float start, float length, float screen)
    {
        if (length <= screen)
        {
            return start + length / 2.f;
        }
        return std::clamp(focus, start + screen / 2.f, start + length - screen / 2.f);
    };
    return {std::round(follow(focus.x, map.position.x, map.size.x, ScreenSize.x)),
            std::round(follow(focus.y, map.position.y, map.size.y, ScreenSize.y))};
}

// A view of one screen centred on `center`. The screen is scaled up by the largest whole number that fits
// the window, so every pixel of the art comes out the same size, and sits in the middle of the window. The
// window's edges around it stay black.
inline sf::View screenView(sf::Vector2f center, sf::Vector2u windowSize)
{
    sf::View view(center, ScreenSize);

    const sf::Vector2f window(windowSize);
    const float scale = std::max(1.f, std::floor(std::min(window.x / ScreenSize.x, window.y / ScreenSize.y)));
    const sf::Vector2f shown = ScreenSize * scale;
    view.setViewport(sf::FloatRect({(window.x - shown.x) / 2.f / window.x, (window.y - shown.y) / 2.f / window.y},
                                   {shown.x / window.x, shown.y / window.y}));
    return view;
}
