#pragma once
#include "actor.hpp"
#include <memory>

class Hero : public Actor
{
private:

public:
    Hero(float x, float y, std::unique_ptr<IMovementSource> source) : Actor(x, y, std::move(source))
    {
        x = 0;
        y = 0;
        hp = 100;
        ap = 5;
    }
};
