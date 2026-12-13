"""Project panel: every map in the project folder. Double-click one to open it in a tab; right-click
to open or delete it."""
from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QMenu, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from .icons import icon


class ProjectPanel(QWidget):
    openRequested = pyqtSignal(object)      # Path
    deleteRequested = pyqtSignal(object)    # Path

    def __init__(self, session, workspace, new_map, show_world, parent=None) -> None:
        super().__init__(parent)
        self.session, self.workspace = session, workspace
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        top = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName('hint')
        top.addWidget(self.title, 1)
        for name, tip, slot in (('add', 'New map in this project', new_map), ('world', 'Show the World tab', show_world)):
            button = QToolButton()
            button.setIcon(icon(name))
            button.setToolTip(tip)
            button.setAutoRaise(True)
            button.clicked.connect(slot)
            top.addWidget(button)
        layout.addLayout(top)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnCount(2)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.itemActivated.connect(lambda item, _: self._open(item))
        self.tree.customContextMenuRequested.connect(self._menu)
        layout.addWidget(self.tree)
        workspace.mapsChanged.connect(self.refresh)
        workspace.worldChanged.connect(self.refresh)
        session.tabsChanged.connect(self.refresh)
        session.documentReplaced.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        ws = self.workspace
        folder = ws.folder
        self.title.setText(f'<b>{ws.name}</b> &nbsp;{folder}' if folder else 'No project open')
        self.title.setToolTip(str(folder) if folder else '')
        open_tabs = {t.path: t for t in self.session.tabs if t.path is not None}
        current = self.session.tab.path
        self.tree.clear()
        for name, path in ws.maps():
            tab = open_tabs.get(path)
            item = QTreeWidgetItem([name + (' *' if tab is not None and tab.dirty else ''), ''])
            item.setIcon(0, icon('map'))
            item.setData(0, Qt.UserRole, str(path))
            item.setToolTip(0, f'{path}\nDouble-click to open')
            if tab is not None:
                font = QFont(item.font(0))
                font.setBold(path == current)
                font.setItalic(path != current)
                item.setFont(0, font)
                item.setText(1, 'open')
            self.tree.addTopLevelItem(item)
        self.tree.resizeColumnToContents(0)
        if not ws.maps():
            item = QTreeWidgetItem(['(no maps yet)', ''])
            item.setFlags(Qt.NoItemFlags)
            self.tree.addTopLevelItem(item)

    def _open(self, item: QTreeWidgetItem) -> None:
        path = item.data(0, Qt.UserRole)
        if path:
            self.openRequested.emit(Path(path))

    def _menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None or not item.data(0, Qt.UserRole):
            return
        menu = QMenu(self)
        menu.addAction(icon('open'), 'Open', lambda: self._open(item))
        menu.addAction(icon('remove'), 'Delete...', lambda: self.deleteRequested.emit(Path(item.data(0, Qt.UserRole))))
        menu.exec_(self.tree.viewport().mapToGlobal(pos))
