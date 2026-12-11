"""Map data and file format. No GUI imports here, so everything in this package is unit-testable."""
from .document import (
    EMPTY_TILE, MAX_FRAME_MS, Frame, GridLayer, Layer, LayerKind, MapDocument, MapObject, ObjectLayer, frame_at,
)
from .edits import Stamp
from .fileio import MapFormatError, load_map, save_map

__all__ = [
    'EMPTY_TILE', 'MAX_FRAME_MS', 'Frame', 'GridLayer', 'Layer', 'LayerKind', 'MapDocument', 'MapObject',
    'ObjectLayer', 'frame_at', 'Stamp', 'MapFormatError', 'load_map', 'save_map',
]
