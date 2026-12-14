"""Workspace: the open project, seen across all of its maps.

It knows every map in the project folder, reads the ones that aren't open (and re-reads them
when they change on disk), and answers questions that need more than one map:

* links():    every door in the project, where it leads and whether it has a door back
* incoming(): the doors that lead into a map (its entrances)
* placements(): where each map sits in the world grid (world.json)

Deleting a map (delete_map) sends its file to the system trash and takes it out of world.json, as
one step on the World's undo stack; undo writes the file back.

It also keeps door pairs in step (follow_up): when a door is moved or deleted, its door back
on the other map gets the matching edit, on that map's own undo stack, linked so that undo
covers both. A map that isn't open is opened in a background tab for that, so the change is
visible and gets saved like any other edit.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from PyQt5.QtCore import QFile, QFileSystemWatcher, QObject, QTimer, pyqtSignal
from PyQt5.QtWidgets import QUndoCommand, QUndoStack

from ..model import MapDocument, MapFormatError, MapObject, load_map
from ..model.doors import (DoorLink, arrival_in_front, doors, find_maps, is_door, link_of, map_name, map_path,
                           partner_of, with_link)
from ..model.project import DEFAULT_CELL, Placement, Project, align_to_grid, cell_at, neighbours, regrid
from .tileset_image import TilesetImage

RESCAN_DELAY_MS = 300


@dataclass(frozen=True)
class Neighbour:
    """A map next to the one on screen, in the world."""
    name: str
    path: Path
    doc: MapDocument
    dx: int   # where its top-left corner is, in pixels from the top-left corner of the map on screen
    dy: int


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


class WorldCommand(QUndoCommand):
    """Move maps in the world and/or change the grid's cell size. world.json is written straight
    away, so the game always sees the layout."""

    def __init__(self, workspace: Workspace, text: str, moves: dict[str, tuple[tuple[int, int], tuple[int, int]]],
                 cell: tuple[tuple[int, int], tuple[int, int]] | None = None) -> None:
        super().__init__(text)
        self.workspace, self.moves, self.cell = workspace, moves, cell

    def redo(self) -> None:
        self.workspace._apply({n: new for n, (_, new) in self.moves.items()}, self.cell and self.cell[1])

    def undo(self) -> None:
        self.workspace._apply({n: old for n, (old, _) in self.moves.items()}, self.cell and self.cell[0])


def move_to_trash(path: Path) -> bool:
    """Move a file to the system trash. False if it couldn't (no trash here): the file is left alone."""
    ok, _ = QFile.moveToTrash(str(path))
    return ok


class DeleteMapCommand(QUndoCommand):
    """Delete a map: its file goes to the system trash and it leaves world.json. Undo writes the
    file back (from memory, so it works even without a trash) and puts the map back in its cell.

    After redo(), `outcome` is 'trash', 'deleted' (no trash, and permanent was allowed), 'no trash'
    (nothing happened), or why it failed. Anything but 'trash' or 'deleted' makes the command
    obsolete, so QUndoStack.push() drops it."""

    def __init__(self, workspace: Workspace, name: str, path: Path, data: bytes, position: tuple[int, int] | None,
                 permanent: bool) -> None:
        super().__init__(f'Delete {name}')
        self.workspace, self.name, self.path, self.data, self.position = workspace, name, path, data, position
        self.permanent = permanent
        self.on_disk = True    # False while deleted, and if undo couldn't write the file back
        self.outcome = ''

    def redo(self) -> None:
        if not self.on_disk:
            return
        try:
            if move_to_trash(self.path):
                self.outcome = 'trash'
            elif self.permanent:
                self.path.unlink()
                self.outcome = 'deleted'
            else:
                self.outcome = 'no trash'
        except OSError as e:
            self.outcome = f'Could not delete {self.path.name}: {e}'
        if self.outcome not in ('trash', 'deleted'):
            self.setObsolete(True)
            return
        self.on_disk = False
        self.workspace._forget_map(self.name, self.path)

    def undo(self) -> None:
        if self.on_disk:
            return
        if self.path.exists():
            self.workspace.session.message.emit(f'Could not bring back {self.name}: there is a new {self.path.name}.')
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_bytes(self.data)
        except OSError as e:
            self.workspace.session.message.emit(f'Could not bring back {self.name}: {e}')
            return
        self.on_disk = True
        self.workspace._restore_map(self.name, self.path, self.position)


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
        self._notes: list[str] | None = None   # while open() reads every map: animations moved into tilesets
        self.notes: list[str] = []              # what open() moved, until the window shows it (take_notes)
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._on_folder_changed)
        self._rescan_timer = QTimer(self)
        self._rescan_timer.setSingleShot(True)
        self._rescan_timer.setInterval(RESCAN_DELAY_MS)
        self._rescan_timer.timeout.connect(self.rescan)
        session.tabEdited.connect(self._on_tab_edited)
        session.tabsChanged.connect(self._forget_links)
        session.tilesChanged.connect(self._forget_links)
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
        # Read every map now, so animations still saved in maps move into their tilesets' files
        # before anything is shown (a new map then plays them too).
        self._notes = []
        try:
            for _, path in self.maps():
                self._read(path)
        finally:
            self.notes, self._notes = self._notes, None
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
            if isinstance(value, MapDocument):
                note = self.session.attach_tiles(value, path)   # may save the map without its animations
                if note:
                    self._note(note)
                try:
                    mtime = os.stat(path).st_mtime
                except OSError:
                    pass
            cached = self._disk[path] = (mtime, value)
        return cached[1]

    def take_notes(self) -> str:
        """What opening the project moved into tilesets' files (for the status bar), once."""
        notes, self.notes = self.notes, []
        return ' '.join(notes)

    def _note(self, text: str) -> None:
        if self._notes is not None:
            self._notes.append(text)
        else:
            self.session.message.emit(text)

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

    def neighbours(self, tab, margin: tuple[int, int]) -> list[Neighbour]:
        """The maps within `margin` (x, y pixels) of this tab's map in the world, with their documents
        (a tab's, with its unsaved edits, or the file's). Nothing for a map outside the project."""
        if self.project is None or tab is None or tab.path is None or not self.contains(tab.path):
            return []
        name = self.name_of(tab.path)
        paths = dict(self.maps())
        placements = self.placements()
        me = next((p for p in placements if p.name == name), None)
        if me is None:
            return []
        out = []
        for p in neighbours(placements, name, margin):
            doc = self.doc(paths[p.name]) if p.name in paths else None
            if doc is not None:
                out.append(Neighbour(p.name, paths[p.name], doc, p.x - me.x, p.y - me.y))
        return out

    def cell(self) -> tuple[int, int]:
        """The grid's cell size in pixels (decided from the maps when the project has none yet)."""
        if self.project is None:
            return DEFAULT_CELL
        if self.project.cell is None:
            self.placements()
        return self.project.cell or DEFAULT_CELL

    def cell_at(self, x: float, y: float) -> tuple[int, int]:
        return cell_at(x, y, self.cell())

    def move_map(self, name: str, x: int, y: int) -> None:
        if self.project is None:
            return
        old = self.project.positions.get(name)
        if old is not None and old != (x, y):
            self.world_undo.push(WorldCommand(self, f'Move {name} in the world', {name: (old, (x, y))}))

    def align_to_grid(self) -> int:
        """Move every map that is off the grid to the nearest free cell (one undo). Returns how many moved."""
        if self.project is None:
            return 0
        new = align_to_grid(self.placements(), self.cell())
        if new:
            moves = {n: (self.project.positions[n], xy) for n, xy in new.items()}
            self.world_undo.push(WorldCommand(self, 'Snap maps to the grid', moves))
        return len(new)

    def set_cell(self, cell: tuple[int, int]) -> None:
        """Change the grid's cell size (one undo). Maps on the grid keep their col and row."""
        old = self.cell()
        if self.project is None or tuple(cell) == old:
            return
        moves = {n: (self.project.positions[n], xy) for n, xy in regrid(self.placements(), old, tuple(cell)).items()}
        self.world_undo.push(WorldCommand(self, f'Grid cells {cell[0]} x {cell[1]}', moves, (old, tuple(cell))))

    def reserve(self, name: str, x: int, y: int) -> None:
        """Put a map that is about to be created at (x, y), instead of the next free spot."""
        if self.project is not None:
            self.project.move(name, x, y)

    def _apply(self, positions: dict[str, tuple[int, int]], cell: tuple[int, int] | None) -> None:
        for name, position in positions.items():
            self.project.move(name, *position)
        if cell is not None:
            self.project.cell = cell
        self._write_world()
        self.worldChanged.emit()

    def _write_world(self) -> None:
        try:
            self.project.save(self.sizes(saved=True))
        except OSError as e:
            self.session.message.emit(f'Could not write {self.project.path.name}: {e}')

    # --- deleting maps ----------------------------------------------------------------------------
    def delete_map(self, path: Path, permanent: bool = False) -> str:
        """Delete a map of the project, as one step on the World's undo stack. Its tab must be closed
        first. The file goes to the system trash; where there is none, it's deleted only if
        `permanent` is True. Returns 'trash', 'deleted', 'no trash' (nothing done) or why not."""
        path = Path(path).resolve()
        name = self.name_of(path)
        if self.project is None or name is None or not self.contains(path):
            return f'{path.name} is not a map in the project.'
        if self.session.tab_for(path) is not None:
            return f'{name} is open: close its tab first.'
        try:
            data = path.read_bytes()
        except OSError as e:
            return f'Could not read {path.name}: {e}'
        command = DeleteMapCommand(self, name, path, data, self.project.positions.get(name), permanent)
        self.world_undo.push(command)
        return command.outcome

    def doors_into(self, path: Path) -> list[Link]:
        """Doors on other maps that lead to the map in `path`."""
        doc = self.doc(Path(path).resolve())
        return [l for l in self.links() if doc is not None and l.target_doc is doc and l.source_doc is not doc]

    # rescan() writes world.json (the project's maps changed) and tells the views.
    def _forget_map(self, name: str, path: Path) -> None:
        self.project.positions.pop(name, None)
        self._disk.pop(path, None)
        self.rescan()

    def _restore_map(self, name: str, path: Path, position: tuple[int, int] | None) -> None:
        if position is not None:
            self.project.positions[name] = position
        self._disk.pop(path, None)
        self.rescan()
