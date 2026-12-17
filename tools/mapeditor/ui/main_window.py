"""The main window: menus, toolbars, docks, tabs and file handling.

The centre is a tab bar over either the map view or the World view. The first tab is always
World (every map in the project, stitched together); the others are open maps. Each map tab has
its own undo history. A project is a maps folder (see model/project.py); opening a map when no
project is open makes the map's folder the project.
"""
from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import QPointF, QSettings, QSize, Qt, QTimer
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (QAction, QActionGroup, QComboBox, QDialog, QDockWidget, QFileDialog, QLabel, QMainWindow,
                             QMenu, QMessageBox, QStackedWidget, QTabBar, QUndoView, QVBoxLayout, QWidget)

from .. import __version__
from ..model import LayerKind, MapDocument, MapFormatError, MapObject, load_map, save_map
from ..model.doors import (DOOR_TYPE, DoorLink, Issue, back_zone_issues, check_doors, describe, fit_zone, is_door,
                           link_of, pair_links, unique_door_name, with_link, zone_size)
from ..model.clip import copy_cells, missing_layers, tileset_note
from ..model.flags import describe as describe_flags
from ..model.project import WorldFormatError
from .animation_dialog import AnimationDialog
from .collision_panel import CollisionPanel
from .commands import (AddObjectsCommand, ChangeObjectCommand, MapProperties, MapPropertiesCommand, RemoveObjectsCommand,
                       SetTileNamesCommand, push_linked)
from .dialogs import CppExportDialog, MapSettingsDialog, ShortcutsDialog
from .door_dialog import CheckRow, DoorCheckDialog, DoorDialog
from .icons import icon
from .layers_panel import LayersPanel
from .map_canvas import ZOOM_LEVELS, MapView
from .project_panel import ProjectPanel
from .properties_panel import PropertiesPanel
from .session import EditorSession, MapTab
from .tileset_panel import TilesetPanel
from .tools import ALL_TOOLS, GRID_KINDS, PasteTool
from .workspace import Workspace
from .world_view import WorldView

APP_NAME = 'ClassClass Map Editor'
MAP_FILTER = 'Maps (*.json);;All files (*)'
MAX_RECENT = 8
VIEW_OPTIONS = ('show_grid', 'show_markers', 'play_animations', 'highlight_active', 'snap_objects', 'show_links',
                'show_neighbours', 'show_tile_flags')


class MainWindow(QMainWindow):
    def __init__(self, project_root: Path) -> None:
        super().__init__()
        self.project_root = project_root
        self.settings = QSettings('ClassClass', 'MapEditor')
        self.session = EditorSession(self)
        self.workspace = Workspace(self.session)
        self.session.workspace = self.workspace          # the canvas and panels ask it about doors
        self.view = MapView(self.session)
        self.canvas = self.view.canvas
        self.world = WorldView(self.session, self.workspace)
        self.tab_bar = QTabBar()
        self.tab_bar.setTabsClosable(True)
        self.tab_bar.setDocumentMode(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setElideMode(Qt.ElideNone)
        self.tab_bar.setUsesScrollButtons(True)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.world)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.tab_bar)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.setWindowIcon(icon('map'))
        self.tools = {cls.key: cls(self.session, self.canvas) for cls in ALL_TOOLS}
        self.paste_tool = PasteTool(self.session, self.canvas)   # Edit > Paste; not on the toolbar
        self.paste_tool.on_done = self.end_paste
        self.current_tool = 'brush'
        self.animation_dialog: AnimationDialog | None = None
        self.in_world = False

        self._build_docks()
        self._build_actions()
        self._build_menus()
        self._build_toolbars()
        self._build_status_bar()
        self._connect()
        self._restore_settings()
        self._sync_tabs()
        self._on_active_layer_changed()
        self._update_title()

    # --- construction -----------------------------------------------------------------------
    def _dock(self, title: str, name: str, widget, area) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setObjectName(name)
        dock.setWidget(widget)
        dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable | QDockWidget.DockWidgetClosable)
        self.addDockWidget(area, dock)
        return dock

    def _build_docks(self) -> None:
        s = self.session
        self.project_panel = ProjectPanel(s, self.workspace, self.new_map, self.show_world)
        self.tileset_panel = TilesetPanel(s, self.open_animation_editor)
        self.collision_panel = CollisionPanel(s, lambda: s.set_active_layer(s.doc.collision))
        self.layers_panel = LayersPanel(s)
        self.properties_panel = PropertiesPanel(s, self.edit_map_properties, self.edit_door)
        self.history = QUndoView(s.undo_group)
        self.history.setEmptyLabel('<opened>')
        self.project_dock = self._dock('Project', 'project', self.project_panel, Qt.LeftDockWidgetArea)
        self.tileset_dock = self._dock('Tileset', 'tileset', self.tileset_panel, Qt.LeftDockWidgetArea)
        self.collision_dock = self._dock('Collision', 'collision', self.collision_panel, Qt.LeftDockWidgetArea)
        self.layers_dock = self._dock('Layers', 'layers', self.layers_panel, Qt.RightDockWidgetArea)
        self.properties_dock = self._dock('Properties', 'properties', self.properties_panel, Qt.RightDockWidgetArea)
        self.history_dock = self._dock('History', 'history', self.history, Qt.RightDockWidgetArea)
        self.tabifyDockWidget(self.properties_dock, self.history_dock)
        self.properties_dock.raise_()
        self.resizeDocks([self.tileset_dock, self.layers_dock], [330, 300], Qt.Horizontal)
        self.resizeDocks([self.project_dock, self.tileset_dock, self.collision_dock], [170, 420, 260], Qt.Vertical)
        self.resizeDocks([self.layers_dock, self.properties_dock], [300, 400], Qt.Vertical)
        self.map_docks = (self.tileset_dock, self.collision_dock, self.layers_dock, self.properties_dock)

    def _action(self, text: str, slot=None, shortcut=None, icon_name: str | None = None, tip: str | None = None,
                checkable: bool = False, checked: bool = False) -> QAction:
        action = QAction(text, self)
        if icon_name:
            action.setIcon(icon(icon_name))
        if shortcut:
            action.setShortcuts([QKeySequence(k) for k in shortcut] if isinstance(shortcut, (list, tuple))
                                else [QKeySequence(shortcut)])
        tip = tip or text.replace('&', '').rstrip('.')
        first = action.shortcut().toString(QKeySequence.NativeText)
        action.setToolTip(f'{tip} ({first})' if first else tip)
        action.setStatusTip(tip)
        if checkable:
            action.setCheckable(True)
            action.setChecked(checked)
            if slot:
                action.toggled.connect(slot)
        elif slot:
            action.triggered.connect(slot)
        self.addAction(action)   # shortcuts work even when the toolbar/menu is hidden
        return action

    def _build_actions(self) -> None:
        s = self.session
        a = self._action
        self.act_new = a('&New Map...', self.new_map, QKeySequence.New, 'new', 'New map in the project')
        self.act_open = a('&Open Map...', self.open_dialog, QKeySequence.Open, 'open')
        self.act_open_project = a('Open &Project Folder...', self.open_project_dialog, None, 'world',
                                  'Open a maps folder as the project (an empty folder starts a new project)')
        self.act_save = a('&Save', self.save, QKeySequence.Save, 'save')
        self.act_save_as = a('Save &As...', self.save_as, QKeySequence.SaveAs)
        self.act_save_all = a('Save A&ll', self.save_all, 'Ctrl+Alt+S', 'save_all', 'Save every open map')
        self.act_close_tab = a('&Close Tab', self.close_tab, 'Ctrl+W')
        self.act_next_tab = a('Next Tab', lambda: self.cycle_tab(1), ['Ctrl+Tab', 'Ctrl+PgDown'])
        self.act_prev_tab = a('Previous Tab', lambda: self.cycle_tab(-1), ['Ctrl+Shift+Tab', 'Ctrl+PgUp'])
        self.act_world = a('&World', self.show_world, 'Ctrl+Shift+W', 'world',
                           'Every map in the project, in a grid of screen-sized cells')
        self.act_cell_size = a('Grid &Cell Size...', lambda: self._in_world(self.world.edit_cell_size), None, 'grid',
                               'How big one cell of the world grid is (one screen of the game)')
        self.act_snap_all = a('&Snap All Maps to Grid', lambda: self._in_world(self.world.snap_all), None, 'snap',
                              'Move every map that is off the grid into the nearest free cell')
        self.act_delete_map = a('&Delete Map...', lambda: self.delete_map(), None, 'remove',
                                'Delete the map selected in the World (or the map on screen): its file goes to the '
                                'trash')
        self.act_export = a('Export C++ snippet...', self.export_cpp)
        self.act_quit = a('&Quit', self.close, QKeySequence.Quit)
        self.act_undo = s.undo_group.createUndoAction(self, '&Undo')
        self.act_undo.setShortcut(QKeySequence.Undo)
        self.act_undo.setIcon(icon('undo'))
        self.act_redo = s.undo_group.createRedoAction(self, '&Redo')
        self.act_redo.setShortcuts([QKeySequence(QKeySequence.Redo), QKeySequence('Ctrl+Y')])
        self.act_redo.setIcon(icon('redo'))
        self.act_delete = a('&Delete Object', self.delete_selected, [QKeySequence.Delete, 'Backspace'])
        self.act_select_all = a('Select &All Cells', self.select_all_cells, QKeySequence.SelectAll, None,
                                'Select every cell of the map, to copy it')
        self.act_copy = a('&Copy Cells', self.copy_selected_cells, QKeySequence.Copy, None,
                          'Copy the selected cells of every visible tile layer and the Collision layer '
                          '(select cells with the Select tool on a tile layer)')
        self.act_paste = a('&Paste Cells', self.paste_cells, QKeySequence.Paste, None,
                           'Put the copied cells down on this map, or on another one: click where they go')

        self.act_grid = a('Show &Grid', lambda on: s.set_view_option('show_grid', on), 'G', 'grid', checkable=True,
                          checked=s.show_grid)
        self.act_markers = a('Animation &Markers', lambda on: s.set_view_option('show_markers', on), 'M', 'markers',
                             'Show a play badge on cells whose tile is animated', checkable=True, checked=s.show_markers)
        self.act_play = a('&Play Animations', lambda on: s.set_view_option('play_animations', on), None, 'play',
                          'Play tile animations on the map (off: show each animation\'s first frame)',
                          checkable=True, checked=s.play_animations)
        self.act_highlight = a('&Highlight Active Layer', lambda on: s.set_view_option('highlight_active', on), 'H',
                               'highlight', 'Fade every layer except the active one', checkable=True,
                               checked=s.highlight_active)
        self.act_links = a('Door &Links', lambda on: s.set_view_option('show_links', on), 'L', 'link',
                           'Show where doors lead, and where doors from other maps bring the player in',
                           checkable=True, checked=s.show_links)
        self.act_neighbours = a('&Neighbouring Maps', lambda on: s.set_view_option('show_neighbours', on), 'N',
                                'neighbours', 'Show the edges of the maps next to this one in the world, greyed out '
                                '(double-click one to open it)', checkable=True, checked=s.show_neighbours)
        self.act_snap = a('&Snap Objects to Grid', lambda on: s.set_view_option('snap_objects', on), None, 'snap',
                          'Snap new and moved objects to the tile grid (Shift while dragging inverts)',
                          checkable=True, checked=s.snap_objects)
        self.act_zoom_in = a('Zoom &In', lambda: self._zoom(1), ['Ctrl+=', 'Ctrl++'], 'zoom_in')
        self.act_zoom_out = a('Zoom &Out', lambda: self._zoom(-1), 'Ctrl+-', 'zoom_out')
        self.act_fit = a('Zoom to &Fit', self._fit, 'Ctrl+0', 'fit')

        self.act_map_props = a('&Map Properties...', self.edit_map_properties, None, 'map',
                               'Resize the map, change the tile size or the tileset image')
        self.act_animation = a('Edit Tile &Animation...', self.open_animation_editor, 'A', 'film',
                               'Edit the animation of the tile selected in the Tileset panel')
        self.act_check_doors = a('&Check Doors...', self.show_door_report, None, 'door',
                                 'List every door in this map and leading into it, and anything wrong with them')

        lp = self.layers_panel
        self.act_add_layer = a('&Add Tile Layer', lp.add_layer, 'Ctrl+Shift+N', 'add')
        self.act_dup_layer = a('&Duplicate Layer', lp.duplicate_layer, None, 'duplicate')
        self.act_remove_layer = a('&Remove Layer', lp.remove_layer, None, 'remove')
        self.act_raise_layer = a('Move Layer &Up', lambda: lp.move_layer(+1), 'Ctrl+Shift+Up', 'up')
        self.act_lower_layer = a('Move Layer Do&wn', lambda: lp.move_layer(-1), 'Ctrl+Shift+Down', 'down')
        self.act_goto = {
            kind: a(f'Select {kind.value.title()} Layer', lambda _=False, k=kind: s.set_active_layer(s.doc.layer_of(k)), key)
            for kind, key in ((LayerKind.BASE, 'Ctrl+1'), (LayerKind.DETAIL, 'Ctrl+4'), (LayerKind.OBJECTS, 'Ctrl+2'),
                              (LayerKind.COLLISION, 'Ctrl+3'))
        }

        self.tool_group = QActionGroup(self)
        self.tool_actions = {}
        for key, tool in self.tools.items():
            act = a(tool.label, lambda _=False, k=key: self.select_tool(k), tool.shortcut, tool.icon, tool.label)
            act.setCheckable(True)
            self.tool_group.addAction(act)
            self.tool_actions[key] = act

        self.act_shortcuts = a('&Keyboard Shortcuts', lambda: ShortcutsDialog(self).exec_(), 'F1')
        self.act_about = a('&About', self.about)
        # Actions that only make sense with a map on screen (not in the World tab).
        self.map_actions = [self.act_save_as, self.act_export, self.act_delete, self.act_map_props, self.act_animation,
                            self.act_check_doors, self.act_add_layer, self.act_dup_layer, self.act_remove_layer,
                            self.act_raise_layer, self.act_lower_layer, self.act_close_tab,
                            *self.act_goto.values(), *self.tool_actions.values()]

    def _build_menus(self) -> None:
        bar = self.menuBar()
        m = bar.addMenu('&File')
        m.addActions([self.act_new, self.act_open])
        self.recent_menu = m.addMenu('Open &Recent')
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        m.addAction(self.act_open_project)
        m.addSeparator()
        m.addActions([self.act_save, self.act_save_as, self.act_save_all])
        m.addSeparator()
        m.addAction(self.act_close_tab)
        m.addSeparator()
        m.addAction(self.act_export)
        m.addSeparator()
        m.addAction(self.act_quit)

        m = bar.addMenu('&Edit')
        m.addActions([self.act_undo, self.act_redo])
        m.addSeparator()
        m.addActions([self.act_select_all, self.act_copy, self.act_paste])
        m.addSeparator()
        m.addAction(self.act_delete)

        m = bar.addMenu('&View')
        m.addActions([self.act_world, self.act_next_tab, self.act_prev_tab])
        m.addSeparator()
        m.addActions([self.act_grid, self.act_markers, self.act_play, self.act_highlight, self.act_links,
                      self.act_neighbours])
        m.addSeparator()
        m.addActions([self.act_zoom_in, self.act_zoom_out, self.act_fit])
        m.addSeparator()
        panels = m.addMenu('Panels')
        for dock in (self.project_dock, self.tileset_dock, self.collision_dock, self.layers_dock, self.properties_dock,
                     self.history_dock):
            panels.addAction(dock.toggleViewAction())

        m = bar.addMenu('W&orld')
        m.addAction(self.act_world)
        m.addSeparator()
        m.addActions([self.act_cell_size, self.act_snap_all])
        m.addSeparator()
        m.addAction(self.act_delete_map)

        m = bar.addMenu('&Map')
        m.addActions([self.act_map_props, self.act_animation, self.act_check_doors])
        m.addSeparator()
        m.addAction(self.act_snap)

        m = bar.addMenu('&Layer')
        m.addActions([self.act_add_layer, self.act_dup_layer, self.act_remove_layer])
        m.addSeparator()
        m.addActions([self.act_raise_layer, self.act_lower_layer])
        m.addSeparator()
        m.addActions(list(self.act_goto.values()))

        m = bar.addMenu('&Tools')
        m.addActions(list(self.tool_actions.values()))

        m = bar.addMenu('&Help')
        m.addActions([self.act_shortcuts, self.act_about])

    def _build_toolbars(self) -> None:
        main = self.addToolBar('File')
        main.setObjectName('file_toolbar')
        main.setIconSize(QSize(22, 22))
        main.addActions([self.act_new, self.act_open, self.act_save, self.act_save_all])
        main.addSeparator()
        main.addActions([self.act_undo, self.act_redo])
        main.addSeparator()
        main.addAction(self.act_world)

        tools = self.addToolBar('Tools')
        tools.setObjectName('tools_toolbar')
        tools.setIconSize(QSize(22, 22))
        tools.addActions(list(self.tool_actions.values()))
        tools.addSeparator()
        tools.addAction(self.act_animation)

        view = self.addToolBar('View')
        view.setObjectName('view_toolbar')
        view.setIconSize(QSize(22, 22))
        view.addActions([self.act_grid, self.act_markers, self.act_play, self.act_highlight, self.act_links,
                         self.act_neighbours, self.act_snap])
        view.addSeparator()
        view.addActions([self.act_zoom_out])
        self.zoom_box = QComboBox()
        self.zoom_box.addItems([f'{round(z * 100)}%' for z in ZOOM_LEVELS])
        self.zoom_box.setToolTip('Zoom (Ctrl + wheel)')
        self.zoom_box.activated.connect(lambda i: self.view.set_zoom(ZOOM_LEVELS[i]))
        view.addWidget(self.zoom_box)
        view.addActions([self.act_zoom_in, self.act_fit])

    def _build_status_bar(self) -> None:
        bar = self.statusBar()
        self.cell_label, self.value_label, self.layer_label = QLabel(), QLabel(), QLabel()
        self.value_label.setMinimumWidth(220)
        self.cell_label.setMinimumWidth(170)
        for label in (self.value_label, self.cell_label, self.layer_label):
            bar.addPermanentWidget(label)

    def _connect(self) -> None:
        s = self.session
        s.activeLayerChanged.connect(self._on_active_layer_changed)
        s.layersChanged.connect(self._update_layer_actions)
        s.selectionChanged.connect(self._update_delete_action)
        s.cellSelectionChanged.connect(self._update_clip_actions)
        s.clipboardChanged.connect(self._update_clip_actions)
        s.pathChanged.connect(self._update_title)
        s.tabsChanged.connect(self._sync_tabs)
        s.tabsChanged.connect(self._update_title)
        s.message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        s.goToDoorRequested.connect(self.go_to_door)
        self.workspace.worldChanged.connect(self._update_title)
        self.workspace.worldChanged.connect(self.canvas.refresh_neighbours)   # maps moved, saved or added
        s.tabEdited.connect(lambda tab: tab is not s.tab and self.canvas.refresh_neighbours())
        self.canvas.neighbourActivated.connect(lambda path, cell: self.go_to_door(path, None, cell))
        self.workspace.linksChanged.connect(self.canvas.update)
        self.canvas.hoverChanged.connect(self._show_hover)
        self.canvas.zoomChanged.connect(self._sync_zoom_box)
        self.canvas.objectMenuRequested.connect(self._object_menu)
        self.canvas.objectActivated.connect(self._object_activated)
        s.editDoorRequested.connect(lambda obj, zone: self.edit_door(obj, zone))
        self.tab_bar.currentChanged.connect(self._on_tab_bar_changed)
        self.tab_bar.tabCloseRequested.connect(lambda i: i > 0 and self.close_tab(self.session.tabs[i - 1]))
        self.tab_bar.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tab_bar.customContextMenuRequested.connect(self._tab_menu)
        self.world.openRequested.connect(self.open_path)
        self.world.newMapRequested.connect(self.new_map_at)
        self.world.deleteRequested.connect(self.delete_map)
        self.project_panel.deleteRequested.connect(self.delete_map)
        self.project_panel.openRequested.connect(self.open_path)
        self._sync_zoom_box(self.canvas.zoom)
        self._update_delete_action()

    # --- tabs -------------------------------------------------------------------------------------
    def _sync_tabs(self) -> None:
        """Make the tab bar match the session's tabs: World first, then one per open map."""
        bar, tabs = self.tab_bar, self.session.tabs
        bar.blockSignals(True)
        while bar.count() < len(tabs) + 1:
            bar.addTab('')
        while bar.count() > len(tabs) + 1:
            bar.removeTab(bar.count() - 1)
        bar.setTabText(0, f'World ({self.workspace.name})' if self.workspace.name else 'World')
        bar.setTabIcon(0, icon('world'))
        bar.setTabToolTip(0, 'Every map in the project, stitched together. Drag maps to arrange them.')
        for side in (QTabBar.LeftSide, QTabBar.RightSide):
            bar.setTabButton(0, side, None)
        for i, tab in enumerate(tabs, 1):
            bar.setTabText(i, tab.title + (' *' if tab.dirty else ''))
            bar.setTabIcon(i, icon('map'))
            outside = tab.path is not None and self.workspace.folder is not None and not self.workspace.contains(tab.path)
            bar.setTabToolTip(i, (str(tab.path) if tab.path else 'Not saved yet')
                              + ('\n(outside the project folder)' if outside else ''))
        bar.setCurrentIndex(0 if self.in_world else 1 + tabs.index(self.session.tab))
        bar.blockSignals(False)

    def _on_tab_bar_changed(self, index: int) -> None:
        if index == 0:
            self.show_world()
        elif 0 < index <= len(self.session.tabs):
            self.show_tab(self.session.tabs[index - 1])

    def _remember_view(self) -> None:
        if not self.in_world:
            # Scrolled from the map's corner: the neighbours' margin may be different when the tab comes back.
            h, v = self.view.horizontalScrollBar().value(), self.view.verticalScrollBar().value()
            o = self.canvas.origin
            self.session.tab.view_state = (self.canvas.zoom, h - o.x(), v - o.y())

    def show_tab(self, tab: MapTab) -> None:
        """Put a map tab on screen."""
        s = self.session
        if tab is s.tab and not self.in_world:
            self._sync_tabs()
            return
        self._remember_view()
        if self.canvas.tool is not None:
            self.canvas.tool.cancel()
        self.in_world = False
        self.stack.setCurrentWidget(self.view)
        self._set_map_ui_enabled(True)
        if tab is not s.tab:
            s.activate(tab)
        else:
            s.undo_group.setActiveStack(tab.undo)
        state = tab.view_state
        if state is None:
            self.view.fit()
        else:
            self.view.set_zoom(state[0])
            QTimer.singleShot(0, lambda: (self.view.horizontalScrollBar().setValue(state[1] + self.canvas.origin.x()),
                                          self.view.verticalScrollBar().setValue(state[2] + self.canvas.origin.y())))
        self._sync_tabs()
        self._update_title()
        self.canvas.setFocus()

    def show_world(self) -> None:
        if self.in_world:
            return
        self._remember_view()
        if self.canvas.tool is not None:
            self.canvas.tool.cancel()
        self.in_world = True
        self.stack.setCurrentWidget(self.world)
        self.session.undo_group.setActiveStack(self.workspace.world_undo)
        self._set_map_ui_enabled(False)
        self._sync_tabs()
        self._update_title()
        self.statusBar().showMessage('World: each square is one screen. Drag maps between cells. Double-click a map '
                                     'to open it, or an empty cell to make a map there.', 12000)

    def _in_world(self, action) -> None:
        """Show the World tab, then do `action` there (so Ctrl+Z undoes it)."""
        if self.workspace.project is None:
            self.statusBar().showMessage('Open a project first (File > Open Project Folder).', 8000)
            return
        self.show_world()
        action()

    def _set_map_ui_enabled(self, on: bool) -> None:
        for dock in self.map_docks:
            dock.widget().setEnabled(on)
        for action in self.map_actions:
            action.setEnabled(on)
        self.zoom_box.setEnabled(on)
        if on:
            self._on_active_layer_changed()
        self._update_clip_actions()

    def cycle_tab(self, step: int) -> None:
        count = self.tab_bar.count()
        self.tab_bar.setCurrentIndex((self.tab_bar.currentIndex() + step) % count)

    def close_tab(self, tab: MapTab | None = None) -> bool:
        """Close a map tab (asking about unsaved changes). The last map tab becomes a new untitled map."""
        s = self.session
        if not isinstance(tab, MapTab):
            if self.in_world:
                return False
            tab = s.tab
        if not self.maybe_save(tab):
            return False
        if len(s.tabs) == 1:
            s.set_document(MapDocument.new(tileset=self.default_tileset()), None)
            if not self.in_world:
                self.view.fit()
            return True
        if tab is s.tab:
            index = s.tabs.index(tab)
            neighbour = s.tabs[index + 1] if index + 1 < len(s.tabs) else s.tabs[index - 1]
            if self.in_world:
                s.activate(neighbour)
                s.undo_group.setActiveStack(self.workspace.world_undo)
            else:
                self.show_tab(neighbour)
        s.remove_tab(tab)
        self._sync_tabs()
        return True

    def close_tabs(self, tabs: list[MapTab], keep: MapTab | None = None) -> bool:
        """Close several map tabs, asking once about their unsaved changes. If the map on screen closes, `keep`
        (or the first map left) takes its place. Closing every map leaves a new untitled one, as Close Tab does."""
        s = self.session
        tabs = [t for t in s.tabs if t in tabs]   # in tab order
        if not tabs:
            return True
        if not self.maybe_save_all(tabs):
            return False
        left = [t for t in s.tabs if t not in tabs]
        blank = not left
        if blank:
            left = [tabs.pop(0)]                  # becomes the new untitled map
        if s.tab not in left:
            target = keep if keep in left else left[0]
            if self.in_world:
                s.activate(target)
                s.undo_group.setActiveStack(self.workspace.world_undo)
            else:
                self.show_tab(target)
        for tab in tabs:
            s.remove_tab(tab)
        if blank:
            s.set_document(MapDocument.new(tileset=self.default_tileset()), None)
            if not self.in_world:
                self.view.fit()
        self._sync_tabs()
        return True

    def _tab_menu(self, pos) -> None:
        """Right-click on a tab: close it, the others, or the ones on one side. The World tab never closes."""
        index = self.tab_bar.tabAt(pos)
        if index < 0:
            return
        tabs = self.session.tabs
        tab = tabs[index - 1] if index > 0 else None   # None: the World tab
        others = [t for t in tabs if t is not tab]
        to_left, to_right = tabs[:max(index - 1, 0)], tabs[index:]
        menu = QMenu(self)
        menu.addAction('Close', lambda: self.close_tab(tab)).setEnabled(tab is not None)
        menu.addSeparator()
        for text, group in (('Close Others', others), ('Close All to the Left', to_left),
                            ('Close All to the Right', to_right)):
            menu.addAction(text, lambda group=group: self.close_tabs(group, tab)).setEnabled(bool(group))
        menu.exec_(self.tab_bar.mapToGlobal(pos))
        menu.setParent(None)   # Python owns it now, so it goes when this returns

    def _close_all_tabs(self) -> None:
        """Forget every open map (after maybe_save_all) and leave one untitled tab."""
        s = self.session
        keep = s.tabs[0]
        if s.tab is not keep:
            s.activate(keep)
        for tab in list(s.tabs[1:]):
            s.remove_tab(tab)
        s.set_document(MapDocument.new(tileset=self.default_tileset()), None)

    # --- tools & layers -----------------------------------------------------------------------
    def select_tool(self, key: str) -> None:
        tool = self.tools[key]
        if not tool.applies_to(self.session.active_layer):
            if tool.switches_to is None:
                return
            self.current_tool = key   # switching layers re-selects it (see _on_active_layer_changed)
            self.session.set_active_layer(self.session.doc.layer_of(tool.switches_to))
            return
        self.current_tool = key
        self.tool_actions[key].setChecked(True)
        self.canvas.set_tool(tool)
        self.statusBar().showMessage(f'{tool.label}: {tool.hint()}', 10000)

    def _on_active_layer_changed(self) -> None:
        if self.in_world:
            return
        layer = self.session.active_layer
        for key, act in self.tool_actions.items():
            act.setEnabled(self.tools[key].applies_to(layer) or self.tools[key].switches_to is not None)
        if not self.tools[self.current_tool].applies_to(layer):
            self.current_tool = 'select' if layer.kind is LayerKind.OBJECTS else 'brush'
        if self.canvas.tool is not self.paste_tool:   # pasting goes on across layers and tabs, until Esc
            self.select_tool(self.current_tool)
        kind_names = {LayerKind.BASE: 'ground tiles', LayerKind.DETAIL: 'tiles over the ground', LayerKind.TILES: 'tile layer',
                      LayerKind.OBJECTS: 'free objects', LayerKind.COLLISION: 'collision flags'}
        self.layer_label.setText(f'Layer: <b>{layer.name}</b> ({kind_names[layer.kind]})')
        self._update_layer_actions()
        self._update_delete_action()

    def _update_layer_actions(self) -> None:
        if self.in_world:
            return
        doc, layer = self.session.doc, self.session.active_layer
        index = doc.layers.index(layer)
        self.act_remove_layer.setEnabled(layer.removable)
        self.act_dup_layer.setEnabled(layer.removable)
        self.act_raise_layer.setEnabled(doc.can_move(layer, index + 1))
        self.act_lower_layer.setEnabled(doc.can_move(layer, index - 1))

    # --- copying cells between maps --------------------------------------------------------
    def _update_clip_actions(self) -> None:
        on_map = not self.in_world
        self.act_select_all.setEnabled(on_map)
        self.act_copy.setEnabled(on_map and self.session.cell_selection is not None)
        self.act_paste.setEnabled(on_map and self.session.clipboard is not None)

    def select_all_cells(self) -> None:
        if self.in_world:
            return
        doc = self.session.doc
        self.session.set_cell_selection((0, 0, doc.width - 1, doc.height - 1))
        self.statusBar().showMessage(f'Selected all {doc.width} x {doc.height} cells. Ctrl+C copies them from every '
                                     'visible layer.', 8000)

    def copy_selected_cells(self) -> None:
        s = self.session
        if self.in_world or s.cell_selection is None:
            return
        clip = copy_cells(s.doc, s.cell_selection, s.tab.path.stem if s.tab.path is not None else 'an untitled map')
        if clip is None:
            self.statusBar().showMessage('Nothing to copy: every tile layer and the Collision layer are hidden.', 8000)
            return
        s.set_clipboard(clip)
        names = clip.layer_names
        layers = names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]
        self.statusBar().showMessage(f'Copied {clip.width} x {clip.height} cells from {layers}. Ctrl+V pastes them, '
                                     'on this map or another one.', 10000)

    def paste_cells(self) -> None:
        """Paste mode: the copied cells follow the cursor, and each click puts them down. Esc ends it."""
        s = self.session
        clip = s.clipboard
        if self.in_world or clip is None:
            return
        self.canvas.set_tool(self.paste_tool)
        parts = [f'Paste: click to put down the {clip.width} x {clip.height} cells copied from {clip.source} '
                 '(top-left corner at the cursor). Esc to stop.']
        missing = missing_layers(s.doc, clip)
        if missing:
            parts.append(f'This map has no layer called {", ".join(missing)}: those cells won\'t be pasted.')
        note = tileset_note(s.doc, clip)
        if note:
            parts.append(note)
        self.statusBar().showMessage(' '.join(parts), 20000)

    def end_paste(self) -> None:
        self.select_tool(self.current_tool)
        self.statusBar().showMessage('Stopped pasting.', 4000)

    def _update_delete_action(self) -> None:
        self.act_delete.setEnabled(self.session.selected is not None and not self.in_world)

    def delete_selected(self) -> None:
        s = self.session
        obj = s.selected
        if obj is None or not s.editable(s.doc.objects):
            return
        s.push(RemoveObjectsCommand(s, s.doc.objects, [obj]))   # a door's door back goes with it (Workspace.follow_up)

    def _object_menu(self, obj, pos) -> None:
        if obj is None:
            return
        s = self.session
        menu = QMenu(self)
        if obj.shape == 'rect':
            menu.addAction(icon('door'), 'Change where it leads...' if is_door(obj) else 'Make it a door...',
                           lambda: self.edit_door(obj))
        if is_door(obj):
            found = self.workspace.link_for(s.tab, obj)
            if found is not None and found.target_doc is not None:
                label = (f'Go to its door back ({found.target_label})' if found.partner is not None
                         else f'Go to where it leads ({found.target_label})')
                menu.addAction(icon('link'), label, lambda: self.follow_door(obj))
            if found is not None and found.status == 'no_back':
                menu.addAction(icon('add'), 'Add its door back', lambda: self.add_door_back(found))
        menu.addAction(icon('remove'), 'Delete', self.delete_selected)
        if obj.tile is not None:
            def animate(tile=obj.tile):
                s.select_tile(tile)
                self.open_animation_editor()
            menu.addAction(icon('picker'), f'Pick tile {obj.tile}', lambda t=obj.tile: s.select_tile(t))
            menu.addAction(icon('film'), f'Animate tile {obj.tile}...', animate)
        menu.addAction('Properties', lambda: (self.properties_dock.show(), self.properties_dock.raise_()))
        menu.exec_(pos)

    def _object_activated(self, obj) -> None:
        """Double-click: a door opens the door dialog, anything else the Properties panel."""
        if is_door(obj):
            self.edit_door(obj)
        else:
            self.properties_dock.show()
            self.properties_dock.raise_()
            self.properties_panel.name.setFocus()

    # --- doors ----------------------------------------------------------------------------------
    def maps_dir(self) -> Path:
        """Door targets are named relative to this folder, which is where the game loads maps from."""
        return self.workspace.maps_dir(self.session.tab) or self.project_root / 'assets'

    def edit_door(self, obj: MapObject | None = None, zone: tuple[int, int, int, int] | None = None) -> None:
        """Open the door dialog for an existing zone `obj`, or for a new door covering `zone` (x, y, w, h).

        Two-way doors also add (or move) the door back on the target map, opening that map in a
        background tab if it isn't open. Both edits are undone together."""
        s = self.session
        tab = s.tab
        if not s.editable(s.doc.objects):
            return
        if obj is not None:
            zone = (obj.x, obj.y, obj.width, obj.height)
        dialog = DoorDialog(s, self.workspace, self.maps_dir(), zone, obj, self)
        if dialog.exec_() != QDialog.Accepted:
            return
        link, name, back = dialog.result_link(), dialog.door_name(), dialog.result_back()
        target_label = 'this map' if link.same_map else link.map
        edits = []
        if obj is None:
            x, y, w, h = zone
            door = MapObject(s.doc.take_object_id(), x, y, w, h, name, DOOR_TYPE, properties=link.properties())
            s.set_active_layer(s.doc.objects)
            edits.append((tab, AddObjectsCommand(tab, s.doc.objects, [door], f'Add door to {target_label}')))
        else:
            door = obj
            before = obj.state()
            after = {**before, 'name': name, 'type': DOOR_TYPE, 'properties': with_link(obj.properties, link)}
            if after != before:
                edits.append((tab, ChangeObjectCommand(tab, obj, before, after, f'Door leads to {target_label}')))
        notes, kept = [], None
        if back is not None:
            target_tab = tab if link.same_map else self.workspace.open_in_background(dialog.target_path)
            if target_tab is None:
                QMessageBox.warning(self, 'Door back', f"Can't open {link.map} to add the door back.")
                return
            here = 'this map' if link.same_map else (self.workspace.name_of(tab) or 'here')
            x, y, w, h = back.zone
            if back.existing is not None:
                target_tab, existing = self.workspace.tab_and_object(target_tab, back.existing)
                kept = existing
                state = existing.state()
                new = {**state, 'x': x, 'y': y, 'width': w, 'height': h, 'name': state['name'] or back.name,
                       'type': DOOR_TYPE, 'properties': with_link(existing.properties, back.link)}
                if new != state:
                    edits.append((target_tab, ChangeObjectCommand(target_tab, existing, state, new,
                                                                  f'Door back leads to {here}')))
            else:
                new_back = MapObject(target_tab.doc.take_object_id(), x, y, w, h, back.name, DOOR_TYPE,
                                     properties=back.link.properties())
                edits.append((target_tab, AddObjectsCommand(target_tab, target_tab.doc.objects, [new_back],
                                                            f'Add door back to {here}')))
                if target_tab is not tab:
                    notes.append(f'added its door back in {target_tab.title}')
        old = dialog.old_partner
        if old is not None:
            old_tab, partner = self.workspace.tab_and_object(old[0], old[1])
            if old_tab is not None and partner is not None and partner is not kept:
                edits.append((old_tab, RemoveObjectsCommand(old_tab, old_tab.doc.objects, [partner],
                                                            'Delete old door back')))
                notes.append(f'removed the old door back in {old_tab.title if old_tab is not tab else "this map"}')
        if edits:
            push_linked(edits)
        s.select(door)
        unsaved = [t.title for t in s.tabs if t is not tab and t.dirty]
        if notes:
            text = '; '.join(notes) + '.'
            if unsaved:
                text += f' Unsaved: {", ".join(unsaved)} (File > Save All).'
            self.statusBar().showMessage(text[0].upper() + text[1:], 12000)

    def follow_door(self, door: MapObject) -> None:
        """Show where a door leads: its door back (or its arrival cell) on the other map."""
        found = self.workspace.link_for(self.session.tab, door)
        if found is None or found.target is None:
            return
        if found.partner is not None:
            self.go_to_door(found.target, found.partner.id)
        else:
            self.go_to_door(found.target, None, (found.link.x, found.link.y))

    def go_to_door(self, where, door_id: int | None, cell: tuple[int, int] | None = None) -> None:
        """Open map `where` (a MapTab or a path) and show a door on it (or a cell)."""
        if isinstance(where, MapTab):
            self.show_tab(where)
        elif not self.open_path(Path(where)):
            return
        s = self.session
        obj = next((o for o in s.doc.objects.objects if o.id == door_id), None) if door_id is not None else None
        if obj is not None:
            s.set_active_layer(s.doc.objects)
            s.select(obj)
            centre = self.canvas.object_rect(obj).center()
        elif cell is not None:
            centre = self.canvas.cell_rect(*cell).center()
        else:
            return
        centre = QPointF(centre) + QPointF(self.canvas.origin)   # cell_rect() and object_rect() are from the map's corner
        QTimer.singleShot(0, lambda: self.view.ensureVisible(int(centre.x()), int(centre.y()), 150, 150))

    def door_rows(self, tab: MapTab | None = None) -> list[CheckRow]:
        """Every door on the map and every door from another map leading into it, with their problems."""
        tab = tab or self.session.tab
        rows = []
        maps_dir = self.workspace.maps_dir(tab) or self.maps_dir()
        for door, issues in check_doors(tab.doc, maps_dir, tab.path, self.workspace.load):
            found = self.workspace.link_for(tab, door)
            rows.append(CheckRow(door, door.name or f'#{door.id}', '→ ' + describe(link_of(door)), issues, found))
        for found in self.workspace.incoming(tab):
            if found.source_doc is tab.doc or found.status != 'no_back':
                continue
            name = found.door.name or f'#{found.door.id}'
            rows.append(CheckRow(found.door, name, f'← from {found.source_name}',
                                 [Issue('warning', f'Leads here from {found.source_name}, but there is no door back '
                                                   'to it next to where the player arrives.')], found, incoming=True))
        return rows

    def door_problems(self) -> list:
        return [(row.door, row.issues) for row in self.door_rows()]

    def show_door_report(self) -> None:
        rows = self.door_rows()
        if not rows:
            QMessageBox.information(self, 'Check Doors', 'This map has no doors yet, and no doors lead here.\n\n'
                                    'Use the Door tool (D): drag over a doorway, then pick where it leads.')
            return
        dialog = DoorCheckDialog(rows, self)
        dialog.exec_()
        if dialog.action is None:
            return
        kind, row = dialog.action
        if kind == 'edit':
            self.session.set_active_layer(self.session.doc.objects)
            self.session.select(row.door)
            self.edit_door(row.door)
        elif kind == 'go':
            self.go_to_door(row.link.source, row.door.id)
        elif kind == 'add_back':
            self.add_door_back(row.link)
        elif kind == 'add_all':
            added = sum(1 for r in dialog.rows if r.missing_back and self.add_door_back(r.link, quiet=True))
            self.statusBar().showMessage(f'Added {added} door back{"s" if added != 1 else ""}.', 10000)

    def add_door_back(self, found, quiet: bool = False) -> bool:
        """Give a door without a door back one: on its arrival cell, with the arrival moved in front of it."""
        if found is None or found.target_doc is None:
            return False
        source_tab, door = self.workspace.tab_and_object(found.source, found.door)
        if source_tab is None:
            return False
        same = found.target_doc is found.source_doc
        target_tab = source_tab if same else self.workspace.open_in_background(found.target) \
            if isinstance(found.target, Path) else found.target
        if target_tab is None:
            return False
        doc, target = source_tab.doc, target_tab.doc
        link = link_of(door)
        zone = (door.x, door.y, door.width, door.height)
        back_zone = fit_zone(target, link.x, link.y, *zone_size(doc, door))
        problems = [i for i in back_zone_issues(target, back_zone, same_map=same, zone=zone, door=door) if i.is_error]
        if problems:
            if not quiet:
                QMessageBox.information(self, 'Add door back', f'{problems[0].text}\n\nOpen the door ("Change where it '
                                        'leads...") and click where its door back should go.')
            return False
        here = self.workspace.name_of(source_tab)
        there = None if same else self.workspace.name_of(target_tab)
        out, back = pair_links(doc, zone, here, target, back_zone, there, door=door)
        new_link = DoorLink(link.map, out.x, out.y, out.facing)
        state = door.state()
        x, y, w, h = back_zone
        back_door = MapObject(target.take_object_id(), x, y, w, h,
                              unique_door_name(target, '' if same else (here or '')), DOOR_TYPE,
                              properties=back.properties())
        push_linked([(source_tab, ChangeObjectCommand(source_tab, door, state,
                                                      {**state, 'properties': with_link(door.properties, new_link)},
                                                      'Arrive in front of the door back')),
                     (target_tab, AddObjectsCommand(target_tab, target.objects, [back_door],
                                                    f'Add door back to {here or "this map"}'))])
        if not quiet:
            where = 'this map' if target_tab is self.session.tab else target_tab.title
            self.statusBar().showMessage(f'Added the door back in {where}; the player now arrives in front of it.', 10000)
        return True

    # --- view ---------------------------------------------------------------------------------
    def _zoom(self, step: int) -> None:
        (self.world if self.in_world else self.view).zoom_step(step)

    def _fit(self) -> None:
        (self.world if self.in_world else self.view).fit()

    def _sync_zoom_box(self, zoom: float) -> None:
        if zoom in ZOOM_LEVELS:
            self.zoom_box.setCurrentIndex(ZOOM_LEVELS.index(zoom))

    def _neighbour_hint(self, e) -> str:
        """Status bar text over a greyed-out neighbouring map: what a click there would pick."""
        pick = self.canvas.picker.neighbour_pick(e)
        if pick is None:
            return ''
        if pick.tile is None:
            return pick.note
        click = 'click' if self.canvas.picks_from_neighbour(e) else 'right-click'
        return f'Tile {pick.tile} on {pick.source.name}  ·  {click} to pick it'

    def _show_hover(self, e) -> None:
        s = self.session
        doc, layer = s.doc, s.active_layer
        if e is None or not doc.in_bounds(e.cx, e.cy):
            found = self.canvas.neighbour_at(e.px, e.py) if e is not None else None
            self.cell_label.setText(f'{found[0].name}: cell {found[1][0]}, {found[1][1]} (double-click to open)'
                                    if found else '')
            self.value_label.setText(self._neighbour_hint(e) if found else '')
            return
        self.cell_label.setText(f'Cell {e.cx}, {e.cy}  ·  px {int(e.px)}, {int(e.py)}')
        if layer.kind in GRID_KINDS:
            value = layer.data[doc.index(e.cx, e.cy)]
            if layer.kind is LayerKind.COLLISION:
                i = doc.index(e.cx, e.cy)
                from_tile = doc.tile_flags_at(i)
                text = f'Flags: {describe_flags(value | from_tile)}'
                if from_tile:
                    tiles = [str(t) for t in doc.colliding_tiles(i) if doc.tile_flags(t)]
                    text += f'  ·  from tile{"s" if len(tiles) > 1 else ""} {" and ".join(tiles)}: {describe_flags(from_tile)}'
            elif value < 0:
                text = 'Empty'
            else:
                frames = doc.tile_animations.get(value)
                flags = doc.tile_flags(value)
                text = (f'Tile {value}' + (f'  ·  {describe_flags(flags)}' if flags else '')
                        + (f'  ▶ animated ({len(frames)} frames)' if frames else ''))
        else:
            obj = self.canvas.object_at(e.px, e.py)
            if obj is None:
                text = ''
            else:
                kind = {'tile': f'Tile object ({obj.tile})', 'rect': 'Zone', 'point': 'Point'}[obj.shape]
                label = f" '{obj.name}'" if obj.name else ''
                text = f'{kind}{label}' + (f' [{obj.type}]' if obj.type else '')
        self.value_label.setText(text)

    # --- map ------------------------------------------------------------------------------------
    def open_animation_editor(self) -> None:
        if self.animation_dialog is None:
            self.animation_dialog = AnimationDialog(self.session, self)
        self.animation_dialog.show()
        self.animation_dialog.raise_()
        self.animation_dialog.activateWindow()

    def edit_map_properties(self) -> None:
        s = self.session
        props = MapProperties.of(s.doc)
        dialog = MapSettingsDialog('Map Properties', props, self._start_dir(), self, False,
                                   'The map grows or shrinks from the bottom-right; objects keep their positions.')
        if dialog.exec_():
            new = dialog.result_properties()
            if new != props:
                s.push(MapPropertiesCommand(s, new))

    def export_cpp(self) -> None:
        dialog = CppExportDialog(self.session, self.project_root, self)
        dialog.exec_()
        names = dialog.changed_names()
        if names is not None:
            self.session.push(SetTileNamesCommand(self.session, names))

    # --- projects -------------------------------------------------------------------------------
    def open_project(self, folder: Path, close_others: bool = True) -> bool:
        """Make `folder` the project. Maps from another project are closed first (asking to save them)."""
        folder = Path(folder).resolve()
        if self.workspace.folder == folder:
            return True
        if close_others and self.workspace.project is not None:
            if not self.maybe_save_all():
                return False
            self._close_all_tabs()
        try:
            self.workspace.open(folder)
        except (WorldFormatError, OSError) as e:
            QMessageBox.warning(self, 'Open project', f'Could not open the project in {folder}:\n\n{e}')
            return False
        self.settings.setValue('last_project', str(folder))
        self._sync_tabs()
        self._update_title()
        return True

    def open_project_dialog(self) -> None:
        start = str(self.workspace.folder or self.project_root / 'assets')
        folder = QFileDialog.getExistingDirectory(self, 'Open a maps folder as the project', start)
        if folder and self.open_project(Path(folder)):
            self.show_world()
            moved = self.workspace.take_notes()
            self.statusBar().showMessage(f'Project: {self.workspace.name} ({len(self.workspace.maps())} maps).'
                                         + (f' {moved}' if moved else ''), 20000 if moved else 8000)

    def restore_last_session(self, argv_path: Path | None = None) -> None:
        """Startup: the map given on the command line, or the last project with the tabs that were open."""
        if argv_path is not None and self.open_path(argv_path):
            return
        project = self.settings.value('last_project', '')
        if project and Path(project).is_dir() and self.open_project(Path(project), close_others=False):
            current = int(self.settings.value('current_tab', 0) or 0)
            paths = [Path(p) for p in self.settings.value('open_tabs', [], type=list) or [] if Path(p).is_file()]
            opened = [p for p in paths if self.open_path(p, activate=False)]
            for tab in [t for t in self.session.tabs if t.pristine]:
                if len(self.session.tabs) > 1:
                    self.session.remove_tab(tab)
            if opened and current >= 0:
                self.show_tab(self.session.tab_for(opened[min(current, len(opened) - 1)]))
            elif self.workspace.maps():
                self.show_world()
            else:
                self.view.fit()
            moved = self.workspace.take_notes()
            if moved:
                self.statusBar().showMessage(moved, 20000)
            return
        last = self.settings.value('last_file', '')
        if last and Path(last).is_file() and self.open_path(Path(last)):
            return
        default = self.project_root / 'assets'
        if default.is_dir():
            self.open_project(default, close_others=False)
        self.view.fit()
        moved = self.workspace.take_notes()
        if moved:
            self.statusBar().showMessage(moved, 20000)

    # --- files ----------------------------------------------------------------------------------
    def _start_dir(self) -> Path:
        if self.session.path:
            return self.session.path.parent
        if self.workspace.folder:
            return self.workspace.folder
        last = self.settings.value('last_dir', '')
        if last and Path(last).is_dir():
            return Path(last)
        return self.project_root / 'assets'

    def default_tileset(self) -> Path | None:
        for folder in (self.workspace.folder, self.project_root / 'assets'):
            if folder is not None and (folder / 'tileset.gif').is_file():
                return folder / 'tileset.gif'
        return None

    def new_untitled(self) -> None:
        """A new untitled map in its own tab (the current tab is reused if it's an untouched untitled map)."""
        if self.session.tab.pristine:
            self.session.set_document(MapDocument.new(tileset=self.default_tileset()), None)
            tab = self.session.tab
        else:
            tab = self.session.add_tab(MapDocument.new(tileset=self.default_tileset()), None)
        self.show_tab(tab)
        self.view.fit()

    def new_map(self) -> None:
        """A new map. In a project it gets a name and is saved in the project folder straight away."""
        self._create_map()

    def new_map_at(self, col: int, row: int) -> None:
        """A new map that fills cell (col, row) of the world grid."""
        if self.workspace.folder is not None:
            self._create_map((col, row))

    def _create_map(self, cell: tuple[int, int] | None = None) -> None:
        folder = self.workspace.folder
        base = self.session.doc
        tw, th = base.tile_width or 16, base.tile_height or 16
        width, height = 20, 15
        if cell is not None:
            cw, ch = self.workspace.cell()
            width, height = max(1, cw // tw), max(1, ch // th)
        props = MapProperties(width, height, tw, th, base.tileset or self.default_tileset())
        name = None
        if folder is not None:
            n = 1
            while (folder / f'map{n}.json').exists():
                n += 1
            name = f'map{n}'
        title = 'New Map' if cell is None else f'New Map in Cell ({cell[0]}, {cell[1]})'
        dialog = MapSettingsDialog(title, props, self._start_dir(), self, True, name=name, folder=folder)
        if not dialog.exec_():
            return
        p = dialog.result_properties()
        doc = MapDocument.new(p.width, p.height, p.tile_width, p.tile_height, p.tileset)
        doc.music = p.music
        if folder is None:
            tab = self.session.add_tab(doc, None)
            self.show_tab(tab)
            return
        path = folder / f'{dialog.map_name()}.json'
        if cell is not None:
            cw, ch = self.workspace.cell()
            self.workspace.reserve(self.workspace.name_of(path), cell[0] * cw, cell[1] * ch)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            save_map(doc, path)
        except OSError as e:
            QMessageBox.critical(self, 'New map', f'Could not create {path.name}:\n\n{e}')
            return
        self.workspace.saved(path)
        self.open_path(path)
        where = f'in cell ({cell[0]}, {cell[1]}) of the World' if cell is not None else 'in the World tab too'
        self.statusBar().showMessage(f'Created {dialog.map_name()}. It is {where}.', 8000)

    def delete_map(self, path: Path | None = None) -> bool:
        """Delete a map of the project, after asking: its tab closes, its file goes to the system trash
        and it leaves the World. Ctrl+Z in the World tab brings it back. Doors on other maps that
        lead to it are left alone; they show up as broken until you change them."""
        ws = self.workspace
        if path is None:
            path = self.world.selected_path() if self.in_world else self.session.path
        if path is None or ws.name_of(path) is None or not ws.contains(path):
            self.statusBar().showMessage('Select a map in the World tab (or right-click one there or in the Project '
                                         'panel) to delete it.', 8000)
            return False
        path = Path(path).resolve()
        name = ws.name_of(path)
        if not self._confirm_delete(path, name):
            return False
        tab = self.session.tab_for(path)
        if tab is not None:
            tab.undo.setClean()          # its unsaved changes go with it; the question said so
            self.close_tab(tab)
        self.show_world()                # so Ctrl+Z undoes the delete
        outcome = ws.delete_map(path)
        if outcome == 'no trash':
            answer = QMessageBox.question(
                self, 'Delete Map', f'{path.name} could not be moved to the trash. Delete it for good?\n\n'
                'Ctrl+Z in the World tab still brings it back until you close the editor.',
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Yes:
                return False
            outcome = ws.delete_map(path, permanent=True)
        if outcome == 'trash':
            self.statusBar().showMessage(f'Deleted {name}: {path.name} is in the trash. Ctrl+Z brings it back.', 10000)
        elif outcome == 'deleted':
            self.statusBar().showMessage(f'Deleted {name}. Ctrl+Z brings it back until you close the editor.', 10000)
        else:
            QMessageBox.warning(self, 'Delete Map', outcome)
            return False
        return True

    def _confirm_delete(self, path: Path, name: str) -> bool:
        tab = self.session.tab_for(path)
        lines = [f'{path.name} goes to the trash, and {name} leaves the World. Ctrl+Z in the World tab brings it back.']
        if tab is not None and tab.dirty:
            lines.append('Its unsaved changes are lost.')
        doors = self.workspace.doors_into(path)
        if doors:
            listed = [f'  {link.source_name or "an untitled map"}: {link.door.name or "unnamed door"}'
                      for link in doors[:10]] + ([f'  ... and {len(doors) - 10} more'] if len(doors) > 10 else [])
            one = len(doors) == 1
            lines.append(f'{len(doors)} door{"" if one else "s"} on other maps lead{"s" if one else ""} here. '
                         f'{"It" if one else "They"} will lead nowhere (a red dot in the World) until you delete '
                         f'{"it" if one else "them"} or point {"it" if one else "them"} at another map:\n'
                         + '\n'.join(listed))
        box = QMessageBox(QMessageBox.Warning, 'Delete Map', f'Delete the map {name}?', QMessageBox.Cancel, self)
        box.setInformativeText('\n\n'.join(lines))
        delete = box.addButton('Delete Map', QMessageBox.DestructiveRole)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec_()
        return box.clickedButton() is delete

    def open_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, 'Open map', str(self._start_dir()), MAP_FILTER)
        if path:
            self.open_path(Path(path))

    def open_path(self, path: Path, activate: bool = True) -> bool:
        """Open a map in a tab, or show its tab if it's open already."""
        path = Path(path).resolve()
        tab = self.session.tab_for(path)
        if tab is not None:
            if activate:
                self.show_tab(tab)
            return True
        try:
            doc = load_map(path)
        except (OSError, MapFormatError) as e:
            QMessageBox.critical(self, 'Open map', f'Could not open {path.name}:\n\n{e}')
            return False
        relinked = False
        if doc.tileset is not None and not doc.tileset.is_file():
            answer = QMessageBox.question(self, 'Tileset not found',
                                          f'{path.name} uses {doc.tileset.name}, which was not found at\n{doc.tileset}\n\n'
                                          'Locate the tileset image now?')
            if answer == QMessageBox.Yes:
                found, _ = QFileDialog.getOpenFileName(self, f'Locate {doc.tileset.name}', str(path.parent),
                                                       'Images (*.png *.gif *.bmp *.jpg);;All files (*)')
                if found:
                    doc.tileset = Path(found).resolve()
                    relinked = True
        if self.workspace.project is None:
            self.open_project(path.parent, close_others=False)
        if activate and self.session.tab.pristine:
            self.session.set_document(doc, path)     # reuse an untouched untitled tab
            tab = self.session.tab
        else:
            tab = self.session.add_tab(doc, path)
        if relinked:
            tab.undo.resetClean()   # the new tileset path still needs saving
        self._remember(path)
        if activate:
            self.show_tab(tab)
            self.view.fit()
            note = (' Converted from the old single-layer format; saving writes the layered format.'
                    if doc.format_version < 2 else '')
            outside = '' if self.workspace.contains(path) else ' It is outside the project folder.'
            moved = ' '.join(filter(None, (tab.tiles_note, self.workspace.take_notes())))
            self.statusBar().showMessage(f'Opened {path.name}.{note}{outside}' + (f' {moved}' if moved else ''),
                                         20000 if moved else 10000)
        self._sync_tabs()
        return True

    def save(self, tab: MapTab | None = None) -> bool:
        if not isinstance(tab, MapTab):
            if self.in_world:
                return self.save_all()
            tab = self.session.tab
        if tab.path is None:
            return self.save_as(tab)
        return self._write(tab, tab.path)

    def save_as(self, tab: MapTab | None = None) -> bool:
        tab = tab if isinstance(tab, MapTab) else self.session.tab
        start = str(tab.path or (self._start_dir() / 'untitled.json'))
        path, _ = QFileDialog.getSaveFileName(self, f'Save {tab.title} as', start, MAP_FILTER)
        if not path:
            return False
        path = Path(path)
        if path.suffix.lower() != '.json':
            path = path.with_suffix('.json')
        return self._write(tab, path)

    def save_all(self) -> bool:
        """Save every open map with unsaved changes. False if one couldn't be saved (or Save As was cancelled)."""
        ok = True
        for tab in list(self.session.tabs):
            if tab.dirty:
                ok = self.save(tab) and ok
        if ok:
            self.statusBar().showMessage('Saved every open map.', 5000)
        return ok

    def _write(self, tab: MapTab, path: Path) -> bool:
        try:
            save_map(tab.doc, path)
        except OSError as e:
            QMessageBox.critical(self, 'Save map', f'Could not save {path.name}:\n\n{e}')
            return False
        tab.undo.setClean()
        if path.resolve() != tab.path:
            tab.set_path(path.resolve())
        self.workspace.saved(path)
        self._remember(path)
        broken = sum(1 for row in self.door_rows(tab) if row.issues)
        unsaved = [t.title for t in self.session.tabs if t.dirty and t is not tab]
        text = f'Saved {path.name}'
        if broken:
            text += (f'. {broken} door{"s" if broken > 1 else ""} need{"" if broken > 1 else "s"} attention: '
                     'Map > Check Doors.')
        if unsaved:
            text += f'{"" if broken else "."} Still unsaved: {", ".join(unsaved)} (File > Save All).'
        self.statusBar().showMessage(text, 15000 if broken or unsaved else 5000)
        self._sync_tabs()
        return True

    def maybe_save(self, tab: MapTab | None = None) -> bool:
        """False if the user cancelled."""
        tab = tab if isinstance(tab, MapTab) else self.session.tab
        if not tab.dirty:
            return True
        name = tab.path.name if tab.path else 'this map'
        answer = QMessageBox.question(self, 'Unsaved changes', f'Save the changes to {name}?',
                                      QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            return self.save(tab)
        return answer == QMessageBox.Discard

    def maybe_save_all(self, tabs: list[MapTab] | None = None) -> bool:
        """Before quitting, switching projects or closing several tabs (`tabs`; every open map by default).
        False if the user cancelled."""
        dirty = [t for t in (self.session.tabs if tabs is None else tabs) if t.dirty]
        if not dirty:
            return True
        if len(dirty) == 1:
            return self.maybe_save(dirty[0])
        names = '\n'.join(f'  • {t.path.name if t.path else t.title}' for t in dirty)
        answer = QMessageBox.question(self, 'Unsaved changes', f'These maps have unsaved changes:\n\n{names}\n\nSave them?',
                                      QMessageBox.SaveAll | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.SaveAll)
        if answer == QMessageBox.SaveAll:
            # A list, not a generator: try to save every map even if one fails.
            return self.save_all() if tabs is None else all([self.save(t) for t in dirty])
        return answer == QMessageBox.Discard

    def _remember(self, path: Path) -> None:
        path = str(Path(path).resolve())
        recent = [p for p in self._recent() if p != path]
        self.settings.setValue('recent', [path] + recent[:MAX_RECENT - 1])
        self.settings.setValue('last_file', path)
        self.settings.setValue('last_dir', str(Path(path).parent))

    def _recent(self) -> list[str]:
        # type=list matters: without it PyQt returns a one-item list as a plain string.
        return self.settings.value('recent', [], type=list) or []

    def _fill_recent_menu(self) -> None:
        self.recent_menu.clear()
        recent = [p for p in self._recent() if Path(p).is_file()]
        if not recent:
            self.recent_menu.addAction('(none)').setEnabled(False)
        for path in recent:
            self.recent_menu.addAction(Path(path).name, lambda p=path: self.open_path(Path(p))).setToolTip(path)

    def _update_title(self) -> None:
        project = f' — {self.workspace.name}' if self.workspace.name else ''
        if self.in_world:
            self.setWindowTitle(f'World{project} — {APP_NAME}')
            return
        tab = self.session.tab
        self.setWindowTitle(f'{tab.path.name if tab.path else "Untitled"}{"*" if tab.dirty else ""}{project} — {APP_NAME}')

    def about(self) -> None:
        QMessageBox.about(self, APP_NAME, f'<b>{APP_NAME}</b> {__version__}<br><br>Tile map editor for the ClassClass '
                                          'SFML game.<br>Layers: Base, custom tile layers, Objects, Collision.<br>'
                                          'Projects, tabs, a World grid and two-way doors.<br>'
                                          'Press F1 for keyboard shortcuts.')

    # --- settings & closing ---------------------------------------------------------------------
    def _restore_settings(self) -> None:
        st = self.settings
        geometry = st.value('geometry')
        if geometry is not None:
            self.restoreGeometry(geometry)
        else:
            self.resize(1500, 900)
        state = st.value('window_state')
        if state is not None:
            self.restoreState(state)
        for action, key in ((self.act_grid, 'show_grid'), (self.act_markers, 'show_markers'), (self.act_play, 'play_animations'),
                            (self.act_highlight, 'highlight_active'), (self.act_snap, 'snap_objects'),
                            (self.act_links, 'show_links'), (self.act_neighbours, 'show_neighbours')):
            value = st.value(key)
            if value is not None:
                action.setChecked(str(value).lower() == 'true')
        zoom = st.value('tileset_zoom')
        if zoom is not None:
            self.tileset_panel.zoom.setCurrentIndex(int(zoom))
        value = st.value('show_tile_flags')
        if value is not None:
            self.tileset_panel.show_flags.setChecked(str(value).lower() == 'true')

    def closeEvent(self, ev) -> None:
        if not self.maybe_save_all():
            ev.ignore()
            return
        st = self.settings
        st.setValue('geometry', self.saveGeometry())
        st.setValue('window_state', self.saveState())
        s = self.session
        for key in VIEW_OPTIONS:
            st.setValue(key, getattr(s, key))
        st.setValue('tileset_zoom', self.tileset_panel.zoom.currentIndex())
        saved_tabs = [t for t in s.tabs if t.path is not None]
        st.setValue('open_tabs', [str(t.path) for t in saved_tabs])
        st.setValue('current_tab', -1 if self.in_world or s.tab not in saved_tabs else saved_tabs.index(s.tab))
        if self.workspace.folder is not None:
            st.setValue('last_project', str(self.workspace.folder))
        if self.animation_dialog is not None:
            self.animation_dialog.close()
        self.workspace.close()
        ev.accept()
