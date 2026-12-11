"""Workspace: the open project, seen across all of its maps.

It knows every map in the project folder, reads the ones that aren't open (and re-reads them
when they change on disk), and answers questions that need more than one map:

* links():    every door in the project, where it leads and whether it has a door back
* incoming(): the doors that lead into a map (its entrances)
* placements(): where each map sits in the world (world.json)

It also keeps door pairs in step (follow_up): when a door is moved or deleted, its door back
on the other map gets the matching edit, on that map's own undo stack, linked so that undo
covers both. A map that isn't open is opened in a background tab for that, so the change is
visible and gets saved like any other edit.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from PyQt5.QtCore import QFileSystemWatcher, QObject, QTimer, pyqtSignal
from PyQt5.QtWidgets import QUndoCommand, QUndoStack

from ..model import MapDocument, MapFormatError, MapObject, load_map
from ..model.doors import (DoorLink, arrival_in_front, doors, find_maps, is_door, link_of, map_name, map_path,
                           partner_of, with_link)
from ..model.project import Placement, Project
from .tileset_image import TilesetImage

RESCAN_DELAY_MS = 300


@dataclass
class Link:
    """One door and where it leads."""
    source: object             # MapTab or Path: the map the door is on
    source_doc: MapDocument
    source_name: str | None    # None for an untitled map
    door: MapObject
    link: DoorLink
    target: object | None      # MapTab or Path it leads to; None if that map is missing or unreadable
    target_doc: MapDocument | None
    partner: MapObject | None  # its door back on the target map

    @property
    def status(self) -> str:
        """'paired', 'one_way' (on purpose), 'no_back' (a door back is missing) or 'broken' (no such map)."""
        if self.target_doc is None:
            return 'broken'
        if self.partner is not None:
            return 'paired'
        return 'one_way' if self.link.one_way else 'no_back'

    @property
    def target_label(self) -> str:
        return 'here' if self.link.same_map else self.link.map


class MoveMapCommand(QUndoCommand):
    """Move a map in the world. world.json is written straight away, so the game always sees the layout."""

    def __init__(self, workspace: Workspace, name: str, old: tuple[int, int], new: tuple[int, int]) -> None:
        super().__init__(f'Move {name} in the world')
        self.workspace, self.name, self.old, self.new = workspace, name, old, new

    def redo(self) -> None:
        self.workspace._place(self.name, self.new)

    def undo(self) -> None:
        self.workspace._place(self.name, self.old)


class Workspace(QObject):
    mapsChanged = pyqtSignal()     # maps were added to or removed from the project folder
    worldChanged = pyqtSignal()    # a map moved in the world, or the project changed
    linksChanged = pyqtSignal()    # some map's doors may have changed

    def __init__(self, session) -> None:
        super().__init__(session)
        self.session = session
        self.project: Project | None = None
        self.world_undo = QUndoStack(self)
        session.undo_group.addStack(self.world_undo)
        self._maps: list[tuple[str, Path]] | None = None
        self._maps_stamp: int | None = None
        self._disk: dict[Path, tuple[float, MapDocument | str]] = {}
        self._tilesets: dict[tuple, TilesetImage] = {}
        self._links: list[Link] | None = None
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._on_folder_changed)
        self._rescan_timer = QTimer(self)
        self._rescan_timer.setSingleShot(True)
        self._rescan_timer.setInterval(RESCAN_DELAY_MS)
        self._rescan_timer.timeout.connect(self.rescan)
        session.tabEdited.connect(self._on_tab_edited)
        session.tabsChanged.connect(self._forget_links)
        session.follow_up = self.follow_up

    # --- project ----------------------------------------------------------------------------
    def open(self, folder: Path) -> None:
        """Make `folder` the project. Raises WorldFormatError if its world.json is broken."""
        project = Project.load(folder)
        if self._watcher.directories():
            self._watcher.removePaths(self._watcher.directories())
        self.project = project
        self._watcher.addPath(str(project.folder))
        self.world_undo.clear()
        self._maps, self._disk, self._links = None, {}, None
        self.sync_world()
        self.mapsChanged.emit()
        self.worldChanged.emit()
        self._forget_links()

    @property
    def folder(self) -> Path | None:
        return self.project.folder if self.project else None

    @property
    def name(self) -> str:
        return self.project.name if self.project else ''

    def contains(self, path: Path | None) -> bool:
        if path is None or self.project is None:
            return False
        try:
            Path(path).resolve().relative_to(self.project.folder)
            return True
        except ValueError:
            return False

    def maps_dir(self, where=None) -> Path | None:
        """The folder door targets are named relative to: the project folder for maps in the project
        (and for untitled maps), otherwise the map's own folder."""
        path = self._path(where)
        if path is not None and not self.contains(path):
            return path.parent
        return self.folder

    def name_of(self, where) -> str | None:
        """The map's name as doors refer to it (what MapLoader::load takes). None if it's untitled."""
        path = self._path(where)
        return map_name(path, self.maps_dir(path)) if path is not None else None

    def target_path(self, where, name: str) -> Path | None:
        """The file that the map called `name` (as written on a door on `where`) is."""
        maps_dir = self.maps_dir(where)
        return map_path(name, maps_dir) if maps_dir is not None else None

    @staticmethod
    def _path(where) -> Path | None:
        if where is None:
            return None
        if isinstance(where, Path):
            return where.resolve()
        return where.path   # a MapTab

    # Bound methods, not lambdas: PyQt disconnects them when this object goes away.
    def _on_folder_changed(self, _path: str) -> None:
        self._rescan_timer.start()

    def _on_tab_edited(self, _tab) -> None:
        self._forget_links()

    def close(self) -> None:
        """Stop watching the project folder (the window is closing)."""
        self._rescan_timer.stop()
        folders = self._watcher.directories()
        if folders:
            self._watcher.removePaths(folders)

    def maps(self) -> list[tuple[str, Path]]:
        """(name, path) of every map in the project folder."""
        stamp = self._folder_stamp()
        if self._maps is None or stamp != self._maps_stamp:
            self._maps = find_maps(self.project.folder) if self.project else []
            self._maps_stamp = stamp
        return self._maps

    def _folder_stamp(self) -> int | None:
        """Changes when a file is added to or removed from the project folder (even before the watcher fires)."""
        try:
            return os.stat(self.project.folder).st_mtime_ns if self.project else None
        except OSError:
            return None

    def rescan(self) -> None:
        """Look at the project folder again (files added, removed or saved)."""
        old = self._maps
        self._maps = None
        self._forget_links()
        if self.maps() != old:
            self.mapsChanged.emit()
        self.sync_world()
        self.worldChanged.emit()

    def saved(self, path: Path) -> None:
        """A map was just saved (by us)."""
        self._disk.pop(Path(path).resolve(), None)
        self.rescan()

    # --- documents ----------------------------------------------------------------------------
    def doc(self, where) -> MapDocument | None:
        """A map's document: the open tab's (with unsaved edits) or the file's. None if it can't be read."""
        if where is None:
            return None
        if not isinstance(where, Path):
            return where.doc
        tab = self.session.tab_for(where)
        if tab is not None:
            return tab.doc
        loaded = self._read(where)
        return loaded if isinstance(loaded, MapDocument) else None

    def load(self, path: Path) -> MapDocument:
        """Like doc(), but raises the reason a map can't be read (for the door dialog and Check Doors)."""
        tab = self.session.tab_for(path)
        if tab is not None:
            return tab.doc
        loaded = self._read(Path(path).resolve())
        if isinstance(loaded, str):
            raise MapFormatError(loaded)
        return loaded

    def _read(self, path: Path) -> MapDocument | str:
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            return f'{path.name} not found'
        cached = self._disk.get(path)
        if cached is None or cached[0] != mtime:
            try:
                value: MapDocument | str = load_map(path)
            except (OSError, MapFormatError) as e:
                value = str(e)
            cached = self._disk[path] = (mtime, value)
        return cached[1]

    def saved_doc(self, path: Path) -> MapDocument | None:
        """The map as it is on disk, ignoring unsaved edits in its tab."""
        loaded = self._read(Path(path).resolve())
        return loaded if isinstance(loaded, MapDocument) else None

    def open_in_background(self, path: Path):
        """The map's tab, opened in the background if it isn't open yet. None if it can't be read."""
        path = Path(path).resolve()
        tab = self.session.tab_for(path)
        if tab is not None:
            return tab
        loaded = self._read(path)
        if isinstance(loaded, str):
            return None
        self._disk.pop(path, None)   # the tab owns this document now (objects keep their identity)
        return self.session.add_tab(loaded, path)

    def tileset_for(self, doc: MapDocument) -> TilesetImage:
        for tab in self.session.tabs:
            if tab.doc is doc:
                return tab.tileset
        key = (doc.tileset, doc.tile_width, doc.tile_height)
        if key not in self._tilesets:
            tileset = TilesetImage()
            tileset.load(doc.tileset, doc.tile_width, doc.tile_height)
            self._tilesets[key] = tileset
        return self._tilesets[key]

    # --- doors across maps ------------------------------------------------------------------------
    def _forget_links(self) -> None:
        self._links = None
        self.linksChanged.emit()

    def _sources(self) -> list:
        """Every map that can have doors: open tabs, then project maps that aren't open."""
        out = list(self.session.tabs)
        open_paths = {t.path for t in out if t.path is not None}
        out += [path for _, path in self.maps() if path not in open_paths]
        return out

    def links(self) -> list[Link]:
        if self._links is None:
            self._links = []
            for source in self._sources():
                doc = self.doc(source)
                if doc is None:
                    continue
                for door in doors(doc):
                    found = self.resolve(source, doc, door)
                    if found is not None:
                        self._links.append(found)
        return self._links

    def resolve(self, source, doc: MapDocument, door: MapObject, link: DoorLink | None = None) -> Link | None:
        """Where `door` (on map `source`, a MapTab or path) leads, and its door back."""
        link = link or link_of(door)
        if link is None:
            return None
        here = self.name_of(source)
        target, target_doc = None, None
        if link.same_map or (here is not None and link.map == here):
            target, target_doc = source, doc
        else:
            path = self.target_path(source, link.map)
            if path is not None:
                target_doc = self.doc(path)
                if target_doc is not None:
                    target = self.session.tab_for(path) or path
        partner = partner_of(doc, door, target_doc, here, link) if target_doc is not None else None
        return Link(source, doc, here, door, link, target, target_doc, partner)

    def link_for(self, tab, door: MapObject) -> Link | None:
        return next((l for l in self.links() if l.door is door), None) or self.resolve(tab, tab.doc, door)

    def incoming(self, tab) -> list[Link]:
        """Doors (on any map, this one included) that lead into `tab`'s map."""
        return [l for l in self.links() if l.target_doc is tab.doc]

    def tab_and_object(self, where, obj: MapObject):
        """(tab, object) for an object on map `where`, opening the map in the background if needed."""
        tab = where if not isinstance(where, Path) else self.open_in_background(where)
        if tab is None:
            return None, None
        if obj in tab.doc.objects.objects:
            return tab, obj
        same = next((o for o in tab.doc.objects.objects if o.id == obj.id), None)
        return (tab, same) if same is not None else (None, None)

    def follow_up(self, tab, command) -> list:
        """Edits that go with `command` (about to be pushed on `tab`) so door pairs stay in step:
        deleting a door deletes its door back, and moving a door moves its door back's arrival."""
        from .commands import ChangeObjectCommand, RemoveObjectsCommand
        out = []
        if isinstance(command, RemoveObjectsCommand):
            removed = [obj for _, obj in command.entries]
            gone: list[MapObject] = []
            for door in removed:
                if not is_door(door):
                    continue
                found = self.resolve(tab, tab.doc, door)
                if found is None or found.partner is None or found.partner in removed:
                    continue
                other_tab, partner = self.tab_and_object(found.target, found.partner)
                if other_tab is not None and partner not in gone:
                    gone.append(partner)
                    out.append((other_tab, RemoveObjectsCommand(other_tab, other_tab.doc.objects, [partner],
                                                                'Delete door back')))
                    where = 'this map' if other_tab is tab else other_tab.title
                    self.session.message.emit(f'Also deleted its door back in {where}.')
        elif isinstance(command, ChangeObjectCommand):
            before, after = command.before, command.after
            if all(before.get(k) == after.get(k) for k in ('x', 'y', 'width', 'height')):
                return out
            was = MapObject(command.obj.id, **before)
            if not is_door(was) or not is_door(command.obj):
                return out
            found = self.resolve(tab, tab.doc, was)
            if found is None or found.partner is None:
                return out
            partner, same = found.partner, found.target_doc is tab.doc
            zone = (after['x'], after['y'], after['width'], after['height'])
            x, y, facing = arrival_in_front(tab.doc, zone, [partner] if same else [], (command.obj, partner))
            old = link_of(partner)
            new = DoorLink(old.map, x, y, facing, old.one_way)
            if new == old:
                return out
            other_tab, partner = self.tab_and_object(found.target, partner)
            if other_tab is None:
                return out
            state = partner.state()
            out.append((other_tab, ChangeObjectCommand(other_tab, partner, state,
                                                       {**state, 'properties': with_link(partner.properties, new)},
                                                       'Move door back arrival', merge_key=f'door-back-{partner.id}')))
        return out

    # --- the world ------------------------------------------------------------------------------
    def sizes(self, saved: bool = False) -> dict[str, tuple[int, int]]:
        """{map name: (width, height) in pixels} for the project's maps. saved=True ignores unsaved edits."""
        out = {}
        for name, path in self.maps():
            doc = self.saved_doc(path) if saved else self.doc(path)
            if doc is not None:
                out[name] = (doc.width * doc.tile_width, doc.height * doc.tile_height)
        return out

    def placements(self) -> list[Placement]:
        return self.project.placements(self.sizes()) if self.project else []

    def sync_world(self) -> None:
        """Write world.json if it's missing or out of date (new, removed or resized maps)."""
        if self.project is None:
            return
        sizes = self.sizes(saved=True)
        if self.project.needs_saving(sizes):
            try:
                self.project.save(sizes)
            except OSError as e:
                self.session.message.emit(f'Could not write {self.project.path.name}: {e}')

    def move_map(self, name: str, x: int, y: int) -> None:
        if self.project is None:
            return
        old = self.project.positions.get(name)
        if old is not None and old != (x, y):
            self.world_undo.push(MoveMapCommand(self, name, old, (x, y)))

    def _place(self, name: str, position: tuple[int, int]) -> None:
        self.project.move(name, *position)
        try:
            self.project.save(self.sizes(saved=True))
        except OSError as e:
            self.session.message.emit(f'Could not write {self.project.path.name}: {e}')
        self.worldChanged.emit()
