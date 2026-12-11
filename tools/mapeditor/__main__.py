"""Run with `python3 -m mapeditor [map.json]` from the tools/ directory."""
import sys

from .app import main

sys.exit(main(sys.argv))
