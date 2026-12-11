"""EditorSession: the shared state of one editor window, and MapTab: one open map.

Panels never talk to each other directly. They read from the session, change the map only by
pushing undo commands, and react to the session's signals. That keeps each panel
independent and makes every edit undoable.

Several maps can be open at once, one per tab. Each MapTab has its own document, undo stack,
selection and active layer. The session always shows one of them (session.tab): session.doc,
session.undo, session.selected and so on are that tab's, and switching tabs emits
documentReplaced so every panel refreshes. Undo commands belong to the tab they were made on,
so an edit to a map in the background (a door back, for example) never touches the map on screen.
"""
from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import QElapsedTimer, QObject, QTimer, pyqtSignal
from PyQt5.QtWidgets import QUndoCommand, QUndoGroup, QUndoStack

from ..model import Layer, LayerKind, MapDocument, MapObject, Stamp, frame_at
from ..model.flags import FLAGS
from .tileset_image import TilesetImage

ANIMATION_TICK_MS = 25


class MapTab(QObject):
    """One open map: its document, file, undo history, and where the user was in it.

    Undo commands call the notify_* methods after they change the document. When this tab is
    the one on screen they re-emit the session's signals; in the background they just keep
    the tab's own state (selection, active layer) valid and emit `edited`."""
    edited = pyqtSignal()          # the document changed, on screen or not
    stateChanged = pyqtSignal()    # file name or saved/unsaved state changed

    def __init__(self, session: EditorSession, doc: MapDocument, path: Path | None) -> None:
        super().__init__(session)
        self.session = session
        self.undo = QUndoStack(self)
        self.undo.cleanChanged.connect(self._on_clean_changed)
        self.tileset = TilesetImage()
        self.view_state: tuple | None = None   # (zoom, scroll x, scroll y) while another tab is shown
        self.closed = False
        self.reset(doc, path)

    def _on_clean_changed(self, _clean: bool) -> None:
        self.stateChanged.emit()

    def reset(self, doc: MapDocument, path: Path | None) -> None:
        self.doc, self.path = doc, path
        self.undo.clear()
        self.active_layer: Layer = doc.base
        self.selected: MapObject | None = None
        self.view_state = None
        self.tileset.load(doc.tileset, doc.tile_width, doc.tile_height)

    @property
    def active(self) -> bool:
        return self.session.tab is self

    @property
    def dirty(self) -> bool:
        return not self.undo.isClean()

    @property
    def title(self) -> str:
        return self.path.stem if self.path else 'Untitled'

    @property
    def pristine(self) -> bool:
        """An untitled map nobody has touched (opening a map can reuse its tab)."""
        return self.path is None and self.undo.count() == 0

    def set_path(self, path: Path) -> None:
        self.path = path
        self.stateChanged.emit()
        if self.active:
            self.session.pathChanged.emit()

    # --- state that commands change -------------------------------------------------------
    def select(self, obj: MapObject | None) -> None:
        if self.active:
            self.session.select(obj)
        else:
            self.selected = obj

    def set_active_layer(self, layer: Layer) -> None:
        if self.active:
            self.session.set_active_layer(layer)
        elif layer in self.doc.layers:
            self.active_layer = layer
            if layer.kind is not LayerKind.OBJECTS:
                self.selected = None

    def _edited(self) -> None:
        self.edited.emit()
        self.session.tabEdited.emit(self)

    def _emit(self, *names: str) -> None:
        self._edited()
        if self.active:
            for name in names:
                getattr(self.session, name).emit()

    # --- called by undo commands after they change the document -----------------------------
    def notify_cells(self) -> None:
        self._emit('mapChanged')

    def notify_objects(self) -> None:
        if self.selected is not None and self.selected not in self.doc.objects.objects:
            self.select(None)
        self._emit('mapChanged')

    def notify_object(self, obj: MapObject) -> None:
        if self.active:
            self.session.objectChanged.emit(obj)
        self._emit('mapChanged')

    def notify_layers(self) -> None:
        if self.active_layer not in self.doc.layers:
            self.active_layer = self.doc.base
            if self.active:
                self.session.activeLayerChanged.emit()
        self._emit('layersChanged', 'mapChanged')

    def notify_animations(self) -> None:
        if self.active:
            self.session._tick()
        self._emit('animationsChanged', 'mapChanged')

    def notify_map_properties(self, tileset_changed: bool) -> None:
        if tileset_changed:
            self.tileset.load(self.doc.tileset, self.doc.tile_width, self.doc.tile_height)
            if self.active:
                self.session.tilesetChanged.emit()
        self._emit('mapChanged')

    def notify_tile_names(self) -> None:
        self._edited()   # nothing displays them yet; the command still marks the map as modified


class EditorSession(QObject):
    documentReplaced = pyqtSignal()   # new map opened: refresh everything
    mapChanged = pyqtSignal()         # cells, objects or map size changed: repaint
    layersChanged = pyqtSignal()      # layer list, names, visibility or lock changed
    activeLayerChanged = pyqtSignal()
    selectionChanged = pyqtSignal()   # selected object
    objectChanged = pyqtSignal(object)
    animationsChanged = pyqtSignal()  # an animation was added, edited or removed
    animationFrame = pyqtSignal()     # some animated tile is now showing a different frame
    tilesetChanged = pyqtSignal()
    stampChanged = pyqtSignal()       # tiles picked for painting
    brushFlagsChanged = pyqtSignal()  # flags picked for painting the Collision layer
    viewOptionsChanged = pyqtSignal()
    pathChanged = pyqtSignal()
    message = pyqtSignal(str)         # status bar hint
    editDoorRequested = pyqtSignal(object, object)   # (existing zone or None, new zone (x, y, w, h) or None)
    tabsChanged = pyqtSignal()        # a tab was opened or closed, or its name or saved state changed
    tabEdited = pyqtSignal(object)    # MapTab whose document changed (on screen or in the background)
    goToDoorRequested = pyqtSignal(object, int)   # (map path, door object id): show that door

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.undo_group = QUndoGroup(self)
        self.tabs: list[MapTab] = []
        self.tab: MapTab = self.add_tab(MapDocument.new(), None)
        self.undo_group.setActiveStack(self.tab.undo)
        # Called with (tab, command) before session.push() pushes a command. Returns extra
        # (tab, command) edits that must go with it (the door back of a moved door, say).
        self.follow_up = None
        self.stamp = Stamp.single(0)
        self.brush_flags = FLAGS[0].mask
        # View options shared by the canvas and the menus.
        self.show_grid = True
        self.show_markers = True
        self.play_animations = True
        self.highlight_active = False
        self.snap_objects = False
        self.show_links = True        # door links on the map, and entrances from other maps

        self._shown: dict[int, int] = {}   # animated tile -> tile it shows right now
        self._clock = QElapsedTimer()
        self._clock.start()
        self._timer = QTimer(self)
        self._timer.setInterval(ANIMATION_TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # --- the map on screen (all of these are the current tab's) ----------------------------
    @property
    def doc(self) -> MapDocument:
        return self.tab.doc

    @property
    def path(self) -> Path | None:
        return self.tab.path

    @property
    def undo(self) -> QUndoStack:
        return self.tab.undo

    @property
    def tileset(self) -> TilesetImage:
        return self.tab.tileset

    @property
    def active_layer(self) -> Layer:
        return self.tab.active_layer

    @active_layer.setter
    def active_layer(self, layer: Layer) -> None:
        self.tab.active_layer = layer

    @property
    def selected(self) -> MapObject | None:
        return self.tab.selected

    @selected.setter
    def selected(self, obj: MapObject | None) -> None:
        self.tab.selected = obj

    @property
    def dirty(self) -> bool:
        return self.tab.dirty

    # --- tabs -------------------------------------------------------------------------------
    def add_tab(self, doc: MapDocument, path: Path | None) -> MapTab:
        """Open `doc` in a new tab, in the background."""
        tab = MapTab(self, doc, path)
        self.undo_group.addStack(tab.undo)
        tab.stateChanged.connect(self.tabsChanged)
        self.tabs.append(tab)
        self.tabsChanged.emit()
        return tab

    def activate(self, tab: MapTab) -> None:
        """Show `tab`: every panel switches to its map."""
        if tab not in self.tabs:
            return
        self.tab = tab
        self.undo_group.setActiveStack(tab.undo)
        self._shown = {}
        self._tick()
        self._replaced()

    def remove_tab(self, tab: MapTab) -> None:
        """Forget a tab (the window asks about unsaved changes first). Another tab is shown if it was on screen."""
        if tab not in self.tabs or len(self.tabs) == 1:
            return
        index = self.tabs.index(tab)
        self.tabs.remove(tab)
        tab.closed = True
        self.undo_group.removeStack(tab.undo)
        if self.tab is tab:
            self.activate(self.tabs[min(index, len(self.tabs) - 1)])
        self.tabsChanged.emit()
        tab.deleteLater()

    def move_tab(self, old: int, new: int) -> None:
        self.tabs.insert(new, self.tabs.pop(old))

    def tab_for(self, path: Path | None) -> MapTab | None:
        if path is None:
            return None
        path = Path(path).resolve()
        return next((t for t in self.tabs if t.path is not None and t.path == path), None)

    def set_document(self, doc: MapDocument, path: Path | None) -> None:
        """Replace the map in the current tab."""
        self.tab.reset(doc, path)
        self.stamp = Stamp.single(0)
        self._shown = {}
        self._tick()
        self._replaced()
        self.tabsChanged.emit()

    def _replaced(self) -> None:
        for signal in (self.documentReplaced, self.tilesetChanged, self.layersChanged, self.activeLayerChanged,
                       self.selectionChanged, self.stampChanged, self.animationsChanged, self.mapChanged,
                       self.pathChanged):
            signal.emit()

    def set_path(self, path: Path) -> None:
        self.tab.set_path(path)

    # Live edits (a brush stroke in progress) report changes like undo commands do.
    def notify_cells(self) -> None:
        self.tab.notify_cells()

    def notify_objects(self) -> None:
        self.tab.notify_objects()

    def notify_object(self, obj: MapObject) -> None:
        self.tab.notify_object(obj)

    def push(self, command: QUndoCommand) -> None:
        """Push an edit of the map on screen, plus whatever must change with it on other maps."""
        follow = self.follow_up(self.tab, command) if self.follow_up is not None else []
        if not follow:
            self.tab.undo.push(command)
            return
        from .commands import GroupCommand, push_linked
        here = [c for t, c in follow if t is self.tab]
        if here:
            command = GroupCommand(self.tab, command.text(), [command] + here)
        push_linked([(self.tab, command)] + [(t, c) for t, c in follow if t is not self.tab])

    # --- painting state ---------------------------------------------------------------------
    @property
    def current_tile(self) -> int:
        return self.stamp.first

    def set_stamp(self, stamp: Stamp) -> None:
        if stamp != self.stamp:
            self.stamp = stamp
            self.stampChanged.emit()

    def select_tile(self, tile: int) -> None:
        self.set_stamp(Stamp.single(tile))

    def set_brush_flags(self, value: int) -> None:
        if value != self.brush_flags:
            self.brush_flags = value
            self.brushFlagsChanged.emit()

    def paint_stamp(self, layer: Layer) -> Stamp:
        """What the brush, rectangle and fill tools put down on `layer`."""
        return Stamp.single(self.brush_flags) if layer.kind is LayerKind.COLLISION else self.stamp

    def set_active_layer(self, layer: Layer) -> None:
        if layer is not self.active_layer and layer in self.doc.layers:
            self.active_layer = layer
            if layer.kind is not LayerKind.OBJECTS:
                self.select(None)
            self.activeLayerChanged.emit()

    def editable(self, layer: Layer) -> bool:
        """True if `layer` may be edited. Otherwise posts the reason to the status bar."""
        if layer.locked:
            self.message.emit(f"'{layer.name}' is locked. Unlock it in the Layers panel to edit it.")
            return False
        if not layer.visible:
            self.message.emit(f"'{layer.name}' is hidden. Show it in the Layers panel to edit it.")
            return False
        return True

    def select(self, obj: MapObject | None) -> None:
        if obj is not self.selected:
            self.selected = obj
            self.selectionChanged.emit()

    def set_view_option(self, name: str, value: bool) -> None:
        setattr(self, name, value)
        self.viewOptionsChanged.emit()
        if name == 'play_animations':
            self._tick()

    # --- animations -------------------------------------------------------------------------
    def shown_tile(self, tile: int) -> int:
        """The tile to draw for `tile` right now: its current frame if it's animated."""
        frames = self.doc.animations.get(tile)
        if not frames:
            return tile
        return self._shown.get(tile, frames[0].tile)

    def animation_ms(self) -> int:
        return self._clock.elapsed()

    def _tick(self) -> None:
        ms = self._clock.elapsed()
        animations = self.doc.animations
        changed = False
        for tile, frames in animations.items():
            shown = frame_at(frames, ms) if self.play_animations else frames[0].tile
            if self._shown.get(tile) != shown:
                self._shown[tile] = shown
                changed = True
        for tile in [t for t in self._shown if t not in animations]:
            del self._shown[tile]
            changed = True
        if changed:
            self.animationFrame.emit()

