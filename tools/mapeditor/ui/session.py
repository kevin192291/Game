"""EditorSession: the shared state of one editor window, and MapTab: one open map.

Panels never talk to each other directly. They read from the session, change the map only by
pushing undo commands, and react to the session's signals. That keeps each panel
independent and makes every edit undoable.

Several maps can be open at once, one per tab. Each MapTab has its own document, undo stack,
selection and active layer. The session always shows one of them (session.tab): session.doc,
session.undo, session.selected and so on are that tab's, and switching tabs emits
documentReplaced so every panel refreshes. Undo commands belong to the tab they were made on,
so an edit to a map in the background (a door back, for example) never touches the map on screen.

Tile properties (collision flags and animations of a tileset's tiles, model/tiles.py) are shared by
every map that uses the tileset: session.library hands each map the same TileProperties. Edits to
them go on the undo stack of the map on screen (push_tiles), are saved to the tileset's .tiles.json
straight away, and show on every map that uses it.
"""
from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import QElapsedTimer, QObject, QTimer, pyqtSignal
from PyQt5.QtWidgets import QUndoCommand, QUndoGroup, QUndoStack

from ..model import Layer, LayerKind, MapDocument, MapObject, Stamp, frame_at, save_map
from ..model.flags import FLAGS
from ..model.tiles import TileLibrary, TileProperties, write_tile_properties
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
        self.undo.indexChanged.connect(self._skip_tile_edits)
        self.tileset = TilesetImage()
        self.view_state: tuple | None = None   # (zoom, scroll x, scroll y) while another tab is shown
        self.closed = False
        self.tiles_note: str | None = None      # animations moved out of the map when it was opened
        self.reset(doc, path)

    def _on_clean_changed(self, _clean: bool) -> None:
        self.stateChanged.emit()

    def _skip_tile_edits(self, index: int) -> None:
        """Tile property edits are saved to the tileset's file, not the map's. If only they lie between
        the saved state and now, the map file is still up to date: move the saved state here."""
        clean = self.undo.cleanIndex()
        if clean < 0 or clean == index:
            return
        if all(getattr(self.undo.command(i), 'keeps_map_clean', False) for i in range(min(index, clean), max(index, clean))):
            self.undo.setClean()

    def reset(self, doc: MapDocument, path: Path | None) -> None:
        self.doc, self.path = doc, path
        self.undo.clear()
        self.active_layer: Layer = doc.base
        self.selected: MapObject | None = None
        self.cell_selection: tuple[int, int, int, int] | None = None   # selected cells: left, top, right, bottom
        self.view_state = None
        self.tileset.load(doc.tileset, doc.tile_width, doc.tile_height)
        self.tiles_note = self.session.attach_tiles(doc, path)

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
            self.session.library.attach(self.doc)
            if self.active:
                self.session._tick()
                self.session.tilesetChanged.emit()
                self.session.animationsChanged.emit()
        self._emit('mapChanged')

    def save_tiles(self, props: TileProperties) -> None:
        self.session.save_tiles(props)

    def notify_tile_names(self) -> None:
        self._edited()   # nothing displays them yet; the command still marks the map as modified


class EditorSession(QObject):
    documentReplaced = pyqtSignal()   # new map opened: refresh everything
    mapChanged = pyqtSignal()         # cells, objects or map size changed: repaint
    layersChanged = pyqtSignal()      # layer list, names, visibility or lock changed
    activeLayerChanged = pyqtSignal()
    selectionChanged = pyqtSignal()   # selected object
    cellSelectionChanged = pyqtSignal()   # selected rectangle of cells (Select tool on a tile layer)
    clipboardChanged = pyqtSignal()   # cells were copied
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
    tilesChanged = pyqtSignal()       # some tileset's tile properties (collision, animations) changed
    goToDoorRequested = pyqtSignal(object, int)   # (map path, door object id): show that door

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.undo_group = QUndoGroup(self)
        self.library = TileLibrary()
        self.tabs: list[MapTab] = []
        self.tab: MapTab = self.add_tab(MapDocument.new(), None)
        self.undo_group.setActiveStack(self.tab.undo)
        # Called with (tab, command) before session.push() pushes a command. Returns extra
        # (tab, command) edits that must go with it (the door back of a moved door, say).
        self.follow_up = None
        self.stamp = Stamp.single(0)
        self.brush_flags = FLAGS[0].mask
        self.clipboard = None   # the cells copied last (model.clip.CellClip), shared by every tab
        # View options shared by the canvas and the menus.
        self.show_grid = True
        self.show_markers = True
        self.play_animations = True
        self.highlight_active = False
        self.snap_objects = False
        self.show_links = True        # door links on the map, and entrances from other maps
        self.show_neighbours = True   # the edges of the maps around this one in the world, greyed out
        self.show_tile_flags = True   # tiles' collision on the Tileset panel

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
    def cell_selection(self) -> tuple[int, int, int, int] | None:
        return self.tab.cell_selection

    def set_cell_selection(self, rect: tuple[int, int, int, int] | None) -> None:
        """Select a rectangle of cells (left, top, right, bottom, inclusive), or nothing."""
        if rect != self.tab.cell_selection:
            self.tab.cell_selection = rect
            self.cellSelectionChanged.emit()

    def set_clipboard(self, clip) -> None:
        self.clipboard = clip
        self.clipboardChanged.emit()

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
                       self.selectionChanged, self.cellSelectionChanged, self.stampChanged, self.animationsChanged,
                       self.mapChanged, self.pathChanged):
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

    # --- tile properties (shared by every map using the tileset) ----------------------------
    def attach_tiles(self, doc: MapDocument, path: Path | None) -> str | None:
        """Give a map that was just read its tileset's tile properties (TileLibrary.attach). If that
        moved animations out of the map into the tileset's file, the map file is saved without them
        (it matched the document otherwise). Returns a status message about it, or None."""
        moved = self.library.attach(doc)
        if moved is None:
            return None
        text = moved.text(path.stem if path is not None else 'this map')
        if path is not None and doc.format_version >= 2:
            try:
                save_map(doc, path)
            except OSError as e:
                text += f' Could not save {path.name} without them: {e}.'
        return text or None

    def editable_tiles(self) -> TileProperties | None:
        """The tile properties of the map on screen, if they can be changed. Otherwise posts why."""
        doc = self.doc
        props = doc.tile_properties
        if props is None:
            if doc.tileset is None:
                self.message.emit('Tile collision and animations are saved next to the tileset image, and this map '
                                  'has none yet (Map > Map Properties).')
            else:
                self.message.emit(f'{doc.tileset.name} was not found, so its tiles\' collision and animations '
                                  'can\'t be changed.')
            return None
        if not props.usable:
            self.message.emit(props.error)
            return None
        return props

    def push_tiles(self, command: QUndoCommand) -> None:
        """Push a TilePropertiesCommand on the map on screen's undo stack. It saves the tileset's file
        itself; the map's own saved state is unaffected (MapTab._skip_tile_edits)."""
        self.tab.undo.push(command)

    def save_tiles(self, props: TileProperties) -> None:
        try:
            write_tile_properties(props)
        except (OSError, ValueError) as e:
            self.message.emit(f'Could not save {props.name}: {e}')
        self.notify_tiles(props)

    def notify_tiles(self, props: TileProperties) -> None:
        """`props` changed: every map that uses that tileset looks (and collides) differently."""
        for tab in self.tabs:
            if tab.doc.tile_properties is props:
                tab._edited()
        self.tilesChanged.emit()
        if self.doc.tile_properties is props:
            self._tick()
            self.animationsChanged.emit()
            self.mapChanged.emit()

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
        frames = self.doc.tile_animations.get(tile)
        if not frames:
            return tile
        return self._shown.get(tile, frames[0].tile)

    def animation_ms(self) -> int:
        return self._clock.elapsed()

    def _tick(self) -> None:
        ms = self._clock.elapsed()
        animations = self.doc.tile_animations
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

