"""Undo commands. Every change to the map goes through one of these, so all edits are undoable
and the undo stack's clean state tells us whether the map has unsaved changes.

Commands built with applied=True wrap a change that was already made live (a brush stroke or
an object drag), so their first redo() does nothing.

A command belongs to one map tab: it is built with the session (meaning the tab on screen) or a
MapTab, and always changes that tab's map, even if another tab is on screen when it's undone.

Edits that span maps (a door and its door back) are one command per map, each on its own map's
undo stack, linked with push_linked(): undoing or redoing one does the same to the others, as
long as they are still the latest step on their own stacks.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PyQt5.QtWidgets import QUndoCommand

from ..model import Frame, GridLayer, Layer, MapObject, ObjectLayer


_syncing = False   # set while linked commands follow each other, so they don't bounce back


class _Command(QUndoCommand):
    def __init__(self, session, text: str, applied: bool = False) -> None:
        super().__init__(text)
        self.session = getattr(session, 'tab', session)   # the MapTab this edit belongs to
        self._skip_redo = applied
        self.linked: list[_Command] = []

    def redo(self) -> None:
        if self._skip_redo:
            self._skip_redo = False
            return
        self.apply()
        self._follow(redo=True)

    def undo(self) -> None:
        self.revert()
        self._follow(redo=False)

    def apply(self) -> None:
        raise NotImplementedError

    def revert(self) -> None:
        raise NotImplementedError

    def _follow(self, redo: bool) -> None:
        """Undo/redo the linked commands on the other maps too, where they are next in line."""
        global _syncing
        if _syncing or not self.linked:
            return
        _syncing = True
        try:
            for other in self.linked:
                tab = other.session
                if getattr(tab, 'closed', False):
                    continue
                stack, index = tab.undo, tab.undo.index()
                if redo and index < stack.count() and stack.command(index) is other:
                    stack.redo()
                elif not redo and index > 0 and stack.command(index - 1) is other:
                    stack.undo()
        finally:
            _syncing = False


def push_linked(edits: list) -> None:
    """Push (tab, command) pairs, each on its own tab's undo stack, and link them together.

    Several commands for one tab are combined into one undo step."""
    by_tab: dict = {}
    for tab, command in edits:
        by_tab.setdefault(tab, []).append(command)
    pushed = []
    for tab, commands in by_tab.items():
        command = commands[0] if len(commands) == 1 else GroupCommand(tab, commands[0].text(), commands)
        tab.undo.push(command)
        top = tab.undo.command(tab.undo.index() - 1) if tab.undo.index() > 0 else None
        if isinstance(top, _Command):   # what's left on the stack (the command, or the one it merged into)
            pushed.append(top)
    for command in pushed:
        command.linked.extend(c for c in pushed if c is not command and c not in command.linked)


class GroupCommand(_Command):
    """Several commands on one map as a single undo step."""

    def __init__(self, session, text: str, commands: list) -> None:
        super().__init__(session, text)
        self.commands = commands

    def apply(self) -> None:
        for command in self.commands:
            command.redo()

    def revert(self) -> None:
        for command in reversed(self.commands):
            command.undo()


class EditCellsCommand(_Command):
    """changes: {cell index: (old value, new value)} on one grid layer."""

    def __init__(self, session, layer: GridLayer, changes: dict[int, tuple[int, int]], text: str,
                 applied: bool = False) -> None:
        super().__init__(session, text, applied)
        self.layer, self.changes = layer, changes

    def apply(self) -> None:
        data = self.layer.data
        for i, (_, new) in self.changes.items():
            data[i] = new
        self.session.notify_cells()

    def revert(self) -> None:
        data = self.layer.data
        for i, (old, _) in self.changes.items():
            data[i] = old
        self.session.notify_cells()


class AddObjectsCommand(_Command):
    def __init__(self, session, layer: ObjectLayer, objects: list[MapObject], text: str = 'Add object') -> None:
        super().__init__(session, text)
        self.layer, self.objects = layer, objects

    def apply(self) -> None:
        self.layer.objects.extend(self.objects)
        self.session.notify_objects()
        if self.session.active_layer is self.layer:
            self.session.select(self.objects[-1])

    def revert(self) -> None:
        for obj in self.objects:
            self.layer.objects.remove(obj)
        self.session.notify_objects()


class RemoveObjectsCommand(_Command):
    def __init__(self, session, layer: ObjectLayer, objects: list[MapObject], text: str = 'Delete object') -> None:
        super().__init__(session, text)
        self.layer = layer
        self.entries = sorted(((layer.objects.index(o), o) for o in objects), key=lambda entry: entry[0])

    def apply(self) -> None:
        for _, obj in self.entries:
            self.layer.objects.remove(obj)
        self.session.notify_objects()

    def revert(self) -> None:
        for index, obj in self.entries:
            self.layer.objects.insert(index, obj)
        self.session.notify_objects()


class ChangeObjectCommand(_Command):
    """Change some of an object's fields. Commands with the same merge_key in a row collapse
    into one, so nudging with the arrow keys or spinning a value is a single undo step."""

    def __init__(self, session, obj: MapObject, before: dict, after: dict, text: str,
                 applied: bool = False, merge_key: str | None = None) -> None:
        super().__init__(session, text, applied)
        self.obj, self.before, self.after, self.merge_key = obj, before, after, merge_key

    def apply(self) -> None:
        self.obj.apply(self.after)
        self.session.notify_object(self.obj)

    def revert(self) -> None:
        self.obj.apply(self.before)
        self.session.notify_object(self.obj)

    def id(self) -> int:
        return 1 if self.merge_key else -1

    def mergeWith(self, other: QUndoCommand) -> bool:
        if isinstance(other, ChangeObjectCommand) and other.obj is self.obj and other.merge_key == self.merge_key:
            self.after = {**self.after, **other.after}
            return True
        return False


class AddLayerCommand(_Command):
    def __init__(self, session, layer: Layer, index: int, text: str = 'Add layer') -> None:
        super().__init__(session, text)
        self.layer, self.index = layer, index

    def apply(self) -> None:
        self.session.doc.layers.insert(self.index, self.layer)
        self.session.notify_layers()
        self.session.set_active_layer(self.layer)

    def revert(self) -> None:
        self.session.doc.layers.remove(self.layer)
        self.session.notify_layers()


class RemoveLayerCommand(_Command):
    def __init__(self, session, layer: Layer) -> None:
        super().__init__(session, f"Remove layer '{layer.name}'")
        self.layer = layer
        self.index = session.doc.layers.index(layer)

    def apply(self) -> None:
        self.session.doc.layers.remove(self.layer)
        self.session.notify_layers()

    def revert(self) -> None:
        self.session.doc.layers.insert(self.index, self.layer)
        self.session.notify_layers()
        self.session.set_active_layer(self.layer)


class MoveLayerCommand(_Command):
    def __init__(self, session, layer: Layer, to_index: int) -> None:
        super().__init__(session, f"Move layer '{layer.name}'")
        self.layer, self.to_index = layer, to_index
        self.from_index = session.doc.layers.index(layer)

    def _move(self, index: int) -> None:
        layers = self.session.doc.layers
        layers.remove(self.layer)
        layers.insert(index, self.layer)
        self.session.notify_layers()

    def apply(self) -> None:
        self._move(self.to_index)

    def revert(self) -> None:
        self._move(self.from_index)


class SetLayerAttributeCommand(_Command):
    """Rename a layer, or show/hide or lock/unlock it."""

    def __init__(self, session, layer: Layer, attribute: str, value, text: str) -> None:
        super().__init__(session, text)
        self.layer, self.attribute, self.value = layer, attribute, value
        self.old = getattr(layer, attribute)

    def apply(self) -> None:
        setattr(self.layer, self.attribute, self.value)
        self.session.notify_layers()

    def revert(self) -> None:
        setattr(self.layer, self.attribute, self.old)
        self.session.notify_layers()


class TilePropertiesCommand(_Command):
    """Change tiles' collision flags and/or animations. They belong to the tileset (its .tiles.json,
    see model/tiles.py), so every map that uses it changes, and the file is written straight away,
    on undo and redo too. The map's own file doesn't change: push it with session.push_tiles().

    flags: {tile: new flags (0 = none)}. animations: {tile: new frames ([] = not animated)}."""

    keeps_map_clean = True   # undoing or redoing it doesn't make the map's file out of date (see MapTab)

    def __init__(self, session, props, text: str, flags: dict[int, int] | None = None,
                 animations: dict[int, list[Frame]] | None = None) -> None:
        super().__init__(session, text)
        self.props = props
        self.flags = {tile: (props.flags.get(tile, 0), value) for tile, value in (flags or {}).items()}
        self.animations = {tile: (list(props.animations.get(tile, [])), list(frames))
                           for tile, frames in (animations or {}).items()}

    def _set(self, which: int) -> None:
        props = self.props
        for tile, values in self.flags.items():
            if values[which]:
                props.flags[tile] = values[which]
            else:
                props.flags.pop(tile, None)
        for tile, values in self.animations.items():
            if values[which]:
                props.animations[tile] = list(values[which])
            else:
                props.animations.pop(tile, None)
        self.session.save_tiles(props)

    def apply(self) -> None:
        self._set(1)

    def revert(self) -> None:
        self._set(0)


@dataclass
class MapProperties:
    width: int
    height: int
    tile_width: int
    tile_height: int
    tileset: Path | None
    music: str = ''

    @classmethod
    def of(cls, doc) -> MapProperties:
        return cls(doc.width, doc.height, doc.tile_width, doc.tile_height, doc.tileset, doc.music)


class MapPropertiesCommand(_Command):
    """Resize the map (anchored top-left), change the tile size, switch the tileset image or set the music."""

    def __init__(self, session, after: MapProperties) -> None:
        super().__init__(session, 'Change map properties')
        doc = session.doc
        self.before = MapProperties.of(doc)
        self.after = after
        grids = [layer for layer in doc.layers if layer.is_grid]
        self.data_before = {layer: list(layer.data) for layer in grids}
        self.data_after = {layer: doc.resized_data(layer, after.width, after.height) for layer in grids}

    def _set(self, props: MapProperties, data: dict) -> None:
        doc = self.session.doc
        tileset_changed = (props.tileset, props.tile_width, props.tile_height) != \
                          (doc.tileset, doc.tile_width, doc.tile_height)
        doc.width, doc.height = props.width, props.height
        doc.tile_width, doc.tile_height, doc.tileset = props.tile_width, props.tile_height, props.tileset
        doc.music = props.music
        for layer, values in data.items():
            layer.data = list(values)
        self.session.notify_map_properties(tileset_changed)

    def apply(self) -> None:
        self._set(self.after, self.data_after)

    def revert(self) -> None:
        self._set(self.before, self.data_before)


class SetTileNamesCommand(_Command):
    def __init__(self, session, names: dict) -> None:
        super().__init__(session, 'Edit C++ tile names')
        self.old, self.new = dict(session.doc.tile_names), dict(names)

    def apply(self) -> None:
        self.session.doc.tile_names = dict(self.new)
        self.session.notify_tile_names()

    def revert(self) -> None:
        self.session.doc.tile_names = dict(self.old)
        self.session.notify_tile_names()
