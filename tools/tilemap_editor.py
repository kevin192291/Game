#!/usr/bin/env python3
"""ClassClass map editor.

    python3 tools/tilemap_editor.py [map.json]

The editor lives in the mapeditor/ package next to this file (see mapeditor/README.md).
Needs PyQt5 (Ubuntu/Debian: sudo apt install python3-pyqt5).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mapeditor.app import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main(sys.argv))
