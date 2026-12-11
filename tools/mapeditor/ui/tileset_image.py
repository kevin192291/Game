"""The tileset image, cut into tiles, with a cache of scaled tile pixmaps."""
from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QImage, QPixmap


class TilesetImage:
    """Tile n is the n-th tile_width x tile_height square, left to right then top to bottom,
    the same numbering TileMap.hpp uses."""

    def __init__(self) -> None:
        self.path: Path | None = None
        self.error: str | None = None
        self.tile_width = self.tile_height = 16
        self.columns = self.rows = 0
        self._tiles: list[QPixmap] = []
        self._scaled: dict[tuple[int, int, int], QPixmap] = {}

    def load(self, path: Path | None, tile_width: int, tile_height: int) -> None:
        self.path, self.tile_width, self.tile_height = path, tile_width, tile_height
        self._tiles, self._scaled = [], {}
        self.columns = self.rows = 0
        self.error = None
        if path is None:
            self.error = 'No tileset'
            return
        image = QImage(str(path))
        if image.isNull():
            self.error = f'Cannot read {path.name}' if path.is_file() else f'{path.name} not found'
            return
        image = image.convertToFormat(QImage.Format_ARGB32)
        self.columns = image.width() // tile_width
        self.rows = image.height() // tile_height
        if not self.columns or not self.rows:
            self.error = f'{path.name} is smaller than one {tile_width}x{tile_height} tile'
            self.columns = self.rows = 0
            return
        self._tiles = [QPixmap.fromImage(image.copy(c * tile_width, r * tile_height, tile_width, tile_height))
                       for r in range(self.rows) for c in range(self.columns)]

    @property
    def count(self) -> int:
        return len(self._tiles)

    @property
    def ok(self) -> bool:
        return bool(self._tiles)

    def has(self, tile: int) -> bool:
        return 0 <= tile < len(self._tiles)

    def pixmap(self, tile: int) -> QPixmap | None:
        return self._tiles[tile] if 0 <= tile < len(self._tiles) else None

    def scaled(self, tile: int, width: int, height: int) -> QPixmap | None:
        """Tile scaled to width x height with nearest-neighbour sampling (sharp pixel art)."""
        if not 0 <= tile < len(self._tiles):
            return None
        key = (tile, width, height)
        pm = self._scaled.get(key)
        if pm is None:
            src = self._tiles[tile]
            pm = src if (src.width(), src.height()) == (width, height) else \
                src.scaled(width, height, Qt.IgnoreAspectRatio, Qt.FastTransformation)
            self._scaled[key] = pm
        return pm

    def cell_of(self, tile: int) -> tuple[int, int]:
        return (tile % self.columns, tile // self.columns) if self.columns else (0, 0)

    def tile_at(self, column: int, row: int) -> int | None:
        if 0 <= column < self.columns and 0 <= row < self.rows:
            return row * self.columns + column
        return None
