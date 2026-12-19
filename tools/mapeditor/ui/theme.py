"""Dark Fusion theme and the colours the editor draws with."""
from __future__ import annotations

from PyQt5.QtGui import QColor, QPalette
from PyQt5.QtWidgets import QApplication

ACCENT = '#4fc3f7'           # UI accent: selection, focus, animation markers
TILE_SELECTION = '#ffd54f'   # tiles picked in the tileset / the brush outline
ERASE = '#ff5252'
CANVAS_BG = '#1b1c1f'
CHECKER_A, CHECKER_B = '#2c2f34', '#31343a'   # behind empty cells
GRID = QColor(255, 255, 255, 34)
ARRIVAL = '#66bb6a'          # where a door puts the player
DOOR_SOURCE = '#ff9800'      # the door being edited, in the door dialog's preview

# Rectangle/point objects are coloured by their type, so doors and spawns stand out.
OBJECT_TYPE_COLORS = {
    'door': '#4fc3f7', 'warp': '#4fc3f7', 'exit': '#4fc3f7',
    'spawn': '#66bb6a', 'start': '#66bb6a',
    'trigger': '#ff9800', 'event': '#ff9800',
    'npc': '#f06292', 'chest': '#ffd54f', 'sign': '#ffd54f',
    'monster_spawn': '#e040fb',   # drawn as a skull; the colour is for its name tag
}
OBJECT_DEFAULT_COLOR = '#ba68c8'
OBJECT_TYPE_SUGGESTIONS = ['door', 'spawn', 'monster_spawn', 'trigger', 'warp', 'npc', 'chest', 'sign']


def object_color(type_name: str) -> QColor:
    return QColor(OBJECT_TYPE_COLORS.get(type_name.strip().lower(), OBJECT_DEFAULT_COLOR))


_STYLE = f"""
QMainWindow::separator {{ background: #1e1f22; width: 4px; height: 4px; }}
QDockWidget {{ titlebar-close-icon: none; }}
QDockWidget::title {{ background: #25272b; padding: 5px 8px; border-bottom: 1px solid #1b1c1f; }}
QToolBar {{ background: #2b2d31; border: none; spacing: 2px; padding: 3px; }}
QToolBar::separator {{ background: #3c3f45; width: 1px; margin: 4px 6px; }}
QToolButton {{ border: 1px solid transparent; border-radius: 4px; padding: 3px; }}
QToolButton:hover {{ background: #393c42; border-color: #45484f; }}
QToolButton:checked {{ background: #1f4e66; border-color: {ACCENT}; }}
QToolButton:disabled {{ color: #6b6f76; }}
QStatusBar {{ background: #25272b; }}
QStatusBar QLabel {{ color: #aeb3bb; padding: 0 6px; }}
QTreeWidget, QTableWidget, QListWidget {{ background: #1e1f22; alternate-background-color: #232428;
    border: 1px solid #1b1c1f; }}
QTreeWidget::item, QTableWidget::item {{ padding: 2px; }}
QTreeWidget::item:selected, QTableWidget::item:selected {{ background: #1f4e66; color: white; }}
QHeaderView::section {{ background: #2b2d31; border: none; border-right: 1px solid #1b1c1f; padding: 4px; }}
QGroupBox {{ border: 1px solid #3a3d43; border-radius: 4px; margin-top: 10px; padding-top: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #aeb3bb; }}
QLabel#hint {{ color: #8d929a; }}
QLabel#heading {{ font-weight: bold; font-size: 11pt; }}
QScrollArea {{ border: none; }}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle('Fusion')
    p = QPalette()
    roles = {
        QPalette.Window: '#2b2d31', QPalette.WindowText: '#dcdfe4',
        QPalette.Base: '#1e1f22', QPalette.AlternateBase: '#232428',
        QPalette.ToolTipBase: '#1e1f22', QPalette.ToolTipText: '#dcdfe4',
        QPalette.Text: '#dcdfe4', QPalette.Button: '#34373c', QPalette.ButtonText: '#dcdfe4',
        QPalette.BrightText: '#ff5252', QPalette.Link: ACCENT,
        QPalette.Highlight: '#2d7fb0', QPalette.HighlightedText: '#ffffff',
        QPalette.PlaceholderText: '#7c818a',
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor('#6b6f76'))
    app.setPalette(p)
    app.setStyleSheet(_STYLE)
