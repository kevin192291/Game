#pragma once
#include <SFML/System/Vector2.hpp>
#include "direction.hpp"

class IMovementSource
{
public:
    virtual void getMovementInput(
        Direction& dir,
        float& speed,
        float& jumpOffset
    ) = 0;
};
