cmake_minimum_required(VERSION 3.20)
project(classclass LANGUAGES C CXX)

set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# >>> Kev-C++ managed - edits inside this block are overwritten
find_package(PkgConfig REQUIRED)
pkg_check_modules(KEVC_PKG_NLOHMANN_JSON REQUIRED IMPORTED_TARGET nlohmann_json)

find_package(SFML 3 REQUIRED COMPONENTS Graphics Audio Network Window System)

add_executable(classclass)
target_sources(classclass PRIVATE
    src/Camera.hpp
    src/Door.hpp
    src/ICollisionWorld.hpp
    src/IMovementSource.hpp
    src/KeyboardMovement.hpp
    src/MapData.hpp
    src/MapLoader.hpp
    src/Scene.hpp
    src/TileFlags.hpp
    src/TileMap.hpp
    src/World.hpp
    src/actor.hpp
    src/direction.hpp
    src/hero.hpp
    src/main.cpp
    src/monster.hpp
    src/tile.hpp
)
set_target_properties(classclass PROPERTIES
    CXX_STANDARD 20
    CXX_STANDARD_REQUIRED ON
    CXX_EXTENSIONS OFF
)
target_compile_options(classclass PRIVATE
    -Wall
    -Wextra
    $<$<CONFIG:Debug>:-O0>
    $<$<CONFIG:Release>:-O2>
)
target_link_libraries(classclass PRIVATE
    PkgConfig::KEVC_PKG_NLOHMANN_JSON
    SFML::Graphics
    SFML::Audio
    SFML::Network
    SFML::Window
    SFML::System
)
# <<< Kev-C++ managed

# Your own CMake code goes below. Kev-C++ never edits anything outside the managed block.
