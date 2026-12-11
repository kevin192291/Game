"""Application entry point."""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]   # tools/mapeditor/app.py -> project root


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    try:
        from PyQt5.QtCore import Qt, QTimer
        from PyQt5.QtWidgets import QApplication
    except ImportError:
        print('The map editor needs PyQt5. On Ubuntu/Debian: sudo apt install python3-pyqt5', file=sys.stderr)
        return 1
    from .ui.main_window import MainWindow
    from .ui.theme import apply_theme

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(argv)
    app.setApplicationName('ClassClass Map Editor')
    app.setOrganizationName('ClassClass')
    apply_theme(app)

    window = MainWindow(PROJECT_ROOT)
    window.show()
    argv_path = Path(argv[1]) if len(argv) > 1 else None

    def open_first_map() -> None:   # after the window is laid out, so zoom-to-fit sees the real size
        window.restore_last_session(argv_path)

    QTimer.singleShot(0, open_first_map)
    return app.exec_()
