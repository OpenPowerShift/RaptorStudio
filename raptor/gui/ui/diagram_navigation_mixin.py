"""Hierarchy levels and finding elements: enter, go up, locate and reveal.

Expects on `self`: the scene, `_rbd`, the undo stack and the item tables."""
from __future__ import annotations


import contextlib
from typing import Any

from PySide6.QtCore import (
    Qt,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsItem,
)

from raptor.gui.ui.diagram_common import (
    _PARENT_COLS,
    _safe_int,
)


#: Everything arrow-key nudge knows how to move. Arrow annotations are
#: included even though they are not `ItemIsMovable` (their endpoints are
#: independent); the Alt+Up enablement/handler must use this same predicate
#: or an arrow-only selection silently ascends instead of nudging.
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PySide6.QtWidgets import QGraphicsView as _Base
    import PySide6.QtCore
    import PySide6.QtWidgets
    import raptor.core.model
    import raptor.gui.ui.diagram_element_items
    import raptor.gui.ui.diagram_item_core
    import raptor.gui.ui.diagram_link_items
else:
    _Base = object


class NavigationMixin(_Base):
    """Hierarchy levels and finding elements: enter, go up, locate and reveal."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        _history_jump_level: int | None
        _DEP_TARGET_KINDS: Any
        _LOCATE: dict[str, tuple[str, str, str]]
        _LOG_ELEMENT_KINDS: dict[str, tuple[str, str, str]]
        _block_items: dict[int, raptor.gui.ui.diagram_item_core._BlockItem]
        _current_parent: int
        _event_items: dict[int, raptor.gui.ui.diagram_element_items._EventItem]
        _global_name_index: dict[tuple[str, int], str] | None
        _links: list[raptor.gui.ui.diagram_link_items._LinkItem]
        _loading: bool
        _node_items: dict[int, raptor.gui.ui.diagram_item_core._NodeItem]
        _rbd_ref: Any  # really raptor.core.fileio.rbd.RbdFile | None
        def cancel_dependency_pick(self, message: str | None = ...) -> None: ...
        def _legend_strip(self) -> int: ...
        def _reapply_live_states(self) -> None: ...
        def _reapply_result_visuals(self) -> None: ...
        def _rebuild_scene(self) -> Any: ...
        _scene: PySide6.QtWidgets.QGraphicsScene
        hiers: dict[int, raptor.core.model.RBDHier]
        level_about_to_change: PySide6.QtCore.SignalInstance
        level_changed: PySide6.QtCore.SignalInstance

    def _current_depth(self) -> int:
        """How many hierarchy levels deep `self._current_parent` is,
        walked fresh from the model's own `parent_id` chain each time --
        Computed fresh rather than from a maintained
        counter/stack, so it cannot desync from direct level jumps such
        as `locate_element`'s. Gates Add Hierarchy and Collapse at
        `input_rules.MAX_HIERARCHY_DEPTH`.
        """
        depth = 0
        seen: set[int] = set()
        hid = self._current_parent
        while hid and hid in self.hiers and hid not in seen:
            seen.add(hid)  # guard against a corrupt cyclic parent chain
            depth += 1
            hid = self.hiers[hid].parent_id
        return depth

    def enter_level(self, hier_id: int):
        """Descend into a hierarchy's child level (double-click oval)."""
        if hier_id not in self.hiers or hier_id == self._current_parent:
            return
        # No depth cap here: any hierarchy that exists can be opened. The
        # nesting limit (`input_rules.MAX_HIERARCHY_DEPTH`) is enforced
        # where hierarchies are made, and a deeper file is reported by
        # validation -- never by a double-click that silently does nothing.
        self._set_level(hier_id)

    def go_up(self, from_level: int | None = None):
        """Ascend one level (Up button / double-click the Out marker).

        `from_level` is the hierarchy to leave, when it is not the one on
        screen: the Explorer lists every level, so an Out marker it shows
        can belong to any hierarchy."""
        level = self._current_parent if from_level is None else from_level
        if not level:
            return
        parent = self.hiers[level].parent_id if level in self.hiers else 0
        self._set_level(parent)

    def go_home(self):
        """Jump straight back to the home level."""
        self._set_level(0)

    def _set_level(self, parent_id: int):
        # A running Continue worker competes with the rebuild for the
        # interpreter: each Qt call hands it over and waits to get it back,
        # so a level took seconds. Park the worker for the whole change
        # (the host installs `busy_hold`; absent outside a main window).
        hold = getattr(self, "busy_hold", None)
        with (hold() if hold is not None else contextlib.nullcontext()):
            self._set_level_now(parent_id)

    def _set_level_now(self, parent_id: int):
        if getattr(self, "_history_jump", False):
            self._history_jump_level = parent_id
            return
        # A dependency pick names a block on THIS level; the next click
        # elsewhere must not set a dependency from a stale Inspector.
        self.cancel_dependency_pick("Dependency pick cancelled — level changed")
        # A Comment draft belongs to an element on the level being left;
        # flush it before the scene (and Inspector) is rebuilt.
        self.level_about_to_change.emit()
        # A large level still pays for item construction even after the
        # parser and routing caches. Say what is happening and put the wait
        # cursor up before doing it; otherwise the window looks frozen for
        # several seconds.
        sink = getattr(self, "status_message_sink", None)
        target = self.hiers.get(parent_id)
        label = ("Home" if not parent_id
                 else getattr(target, "name", None) or f"hierarchy {parent_id}")
        if sink is not None:
            sink(f"Opening {label}…")
        previous_loading = self._loading
        previous_parent = self._current_parent
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            # Inside the try: `processEvents` can dispatch a repaint or a
            # queued slot that raises through the wait-cursor setup.
            QApplication.processEvents()
            self._loading = True
            self._current_parent = parent_id
            self._rebuild_scene()
        except BaseException:
            # A half-built scene belongs to `parent_id`, not the level we
            # came from; leaving the pointer moved would make `go_up`
            # navigate from a level whose items are not on screen.
            self._current_parent = previous_parent
            raise
        finally:
            self._loading = previous_loading
            QApplication.restoreOverrideCursor()
        # Live element colours survive traversal: a run in progress
        # re-paints the freshly built items from the cached live state
        # immediately, so entering a hierarchy mid-run shows its
        # elements' current colours (not defaults) and going back to the
        # parent keeps them.
        self._reapply_live_states()
        # Result visuals survive traversal too: re-apply weak bands, DSI
        # dots, and the capacity/cost/spares overlays to the freshly
        # built items, on top of the live colours.
        self._reapply_result_visuals()
        self._reset_minimap_fit()
        self.level_changed.emit(parent_id)

    def _reset_minimap_fit(self) -> None:
        """Drop the minimap's fit target: it belonged to the level (or
        model) just replaced. Kept, the old box shape clipped or emptied
        the new content, and new content that fitted inside the old rect
        never refitted -- so the minimap showed over a diagram that fits."""
        minimap = getattr(self, "_minimap", None)
        if minimap is not None:
            minimap._fit_target = None
            minimap._last_fitted_rect = None
            minimap._refresh()

    def locate_id(self, kind: str, oid: int, *,
                  always_centre: bool = True) -> bool:
        """Select the element `kind` `oid` and centre on it, going to the
        hierarchy level it lives on. By id, so a renamed element or two
        with one name are found exactly. With `always_centre` False the
        view stays where it is when the element is already in full view."""
        rbd = self._rbd_ref
        spec = self._LOCATE.get(kind)
        if rbd is None or spec is None or oid == 0:
            return False
        section, parent_col, items_attr = spec
        row = next((r for r in getattr(rbd.sections.get(section), "rows", [])
                    if str(r.get("ID")) == str(oid)), None)
        if row is None:
            return False
        try:
            parent = int(float(row.get(parent_col, 0) or 0))
        except ValueError:
            parent = 0
        if parent != self._current_parent:
            self._set_level(parent)
        target = getattr(self, items_attr).get(oid)
        if target is None:
            return False
        for it in list(self._scene.selectedItems()):
            it.setSelected(False)
        target.setSelected(True)
        if always_centre or not self.in_full_view(target):
            self.centerOn(target)
        return True

    def in_full_view(self, item: QGraphicsItem) -> bool:
        """Whether all of `item` is on the canvas, clear of the state legend."""
        canvas = self.viewport().rect().adjusted(
            -3, -3, 3, 3 - self._legend_strip())
        return canvas.contains(
            self.mapFromScene(item.sceneBoundingRect()).boundingRect())

    def locate_link(self, link_num: int) -> bool:
        """Select connector `link_num` and centre on it.

        Links are not in the block/node/event/hier collections `locate_id`
        searches -- they are `_LinkItem` objects rebuilt from the link rows
        on the current level -- so an Issues entry about a link could not
        select anything. Returns False when the connector is not on the
        level currently shown, which the caller treats as "located the
        element instead".
        """
        try:
            wanted = int(link_num)
        except (TypeError, ValueError):
            return False
        for item in self._links:
            if int(getattr(item, "_link_num", -1)) != wanted:
                continue
            for other in list(self._scene.selectedItems()):
                other.setSelected(False)
            item.setSelected(True)
            self.centerOn(item.boundingRect().center())
            return True
        return False

    def reveal_element(self, kind: str, oid: int) -> bool:
        """Show the level `kind`/`oid` lives on ("block", "node", "event"
        or "hier") if it is not the one on screen. The element tables are
        level-scoped, so an element from another level (picked in the
        Explorer, which lists the whole model) has no item until then.
        Returns whether the element is on screen afterwards."""
        def on_screen() -> bool:
            table = {"block": self._block_items, "node": self._node_items,
                     "event": self._event_items,
                     "hier": getattr(self, "_hier_items", {})}.get(kind, {})
            return oid in table

        if on_screen():
            return True
        rbd = self._rbd_ref
        section = {"block": "BLOCK_DATA", "node": "NODE_DATA",
                   "event": "EVENT_DATA", "hier": "HIERARCHY_DATA"}.get(kind)
        if rbd is None or section is None or section not in rbd.sections:
            return False
        parent_col = _PARENT_COLS[section]
        row = next((r for r in rbd.sections[section].rows
                    if _safe_int(r.get("ID")) == oid), None)
        if row is None:
            return False
        parent = _safe_int(row.get(parent_col))
        if parent and parent not in self.hiers:
            return False
        if parent != self._current_parent:
            self._set_level(parent)
        return on_screen()

    def locate_log_element(self, kind: str, name: str) -> bool:
        """Select the element a live-log row names, and centre on it if
        it is not in full view.

        Unlike `locate_element`, this handles every element kind and
        searches the raw rows, so it can navigate into the hierarchy the
        element lives on (and back out again on the next home-level
        event). Trigger/Pool/System rows have no canvas element and
        return False without changing the level.
        """
        spec = self._LOG_ELEMENT_KINDS.get(kind)
        rbd = self._rbd_ref
        if spec is None or rbd is None:
            return False
        oid = self.element_id(spec[0], name)
        return bool(oid) and self.locate_id(spec[0], oid, always_centre=False)

    def element_name(self, kind: str, oid: int) -> str:
        """The name of element `kind` `oid` on any level, "" if it is gone."""
        spec = self._LOCATE.get(kind)
        sections = getattr(self._rbd_ref, "sections", {})
        if spec is None or oid <= 0 or spec[0] not in sections:
            return ""
        column = self._NAME_COLUMN[spec[0]]
        return next((row.get(column) or row.get("Name") or f"{kind} {oid}"
                     for row in sections[spec[0]].rows
                     if _safe_int(row.get("ID")) == oid), "")

    #: The column that holds an element's name, by section.
    _NAME_COLUMN = {"BLOCK_DATA": "blockName", "NODE_DATA": "Name",
                    "EVENT_DATA": "eventName",
                    "HIERARCHY_DATA": "hierarchyName"}

    def element_id(self, kind: str, name: str) -> int:
        """The id of the element of `kind` called `name`, or 0.

        For the logs and result tables that name an element without its id.
        Names may repeat: the one on the level on screen comes first (so
        stepping a hierarchy stays put), then the first in the file. A
        chart's path, "Plant > Pumps > P1", finds the one at that place,
        and " > Plant" the one at the top level."""
        spec = self._LOCATE.get(kind)
        rbd = self._rbd_ref
        if spec is None or rbd is None:
            return 0
        section, parent_col, _items = spec
        sec = rbd.sections.get(section)
        name_col = self._NAME_COLUMN[section]
        *levels, last = name.split(" > ")
        placed = bool(levels)
        if levels == [""]:
            levels = []
        first = at_path = 0
        for row in (sec.rows if sec is not None else ()):
            oid = _safe_int(row.get("ID"))
            # ID 0 is BLOCK_DATA's column template, not an element, and it
            # is called "unnamed" -- the same as a new model's block.
            if oid <= 0:
                continue
            parent = _safe_int(row.get(parent_col))
            own = row.get(name_col) or row.get("Name")
            if own == name:
                if parent == self._current_parent:
                    return oid
                first = first or oid
            elif (placed and own == last and not at_path
                    and self._level_names(parent) == levels):
                at_path = oid
        if first or at_path or not placed:
            return first or at_path
        return self.element_id(kind, last)   # a path from an older run

    def _level_names(self, level: int) -> list[str]:
        """The names of the hierarchies down to `level`, outermost first."""
        names: list[str] = []
        seen: set[int] = set()
        while level in self.hiers and level not in seen:
            seen.add(level)                  # guards against a parent loop
            names.insert(0, self.hiers[level].name)
            level = self.hiers[level].parent_id
        return names

    def locate_element(self, kind: str, name: str) -> bool:
        """Select `name` (a block, node or event) and centre the view on
        it, navigating into whatever hierarchy level it actually lives on
        first if that's not the level currently shown. Element tables are
        level-scoped, so a name from another level has no canvas item
        until `locate_id` enters it. Searches the raw model rows, so it
        finds the element regardless of which level is on screen.
        Returns whether an element was found."""
        oid = self.element_id(kind, name)
        return self.locate_id(kind, oid) if oid else False

    def _build_global_name_index(self) -> dict[tuple[str, int], str]:
        """(kind, id) -> name across the whole model. Same raw-row scan
        `locate_element` already uses, cached here so
        `_apply_dependency_badges` (one call per level's worth of
        blocks/nodes) doesn't re-scan the whole file per item."""
        rbd = self._rbd_ref
        index: dict[tuple[str, int], str] = {}
        if rbd is None:
            return index
        from raptor.core.fileio.typed import event_from_row
        sources = dict(self._DEP_TARGET_KINDS)
        sources["RBDEvent"] = ("event", "EVENT_DATA", event_from_row,
                               lambda o: o.name)
        for kind, section, from_row, name_of in sources.values():
            if section not in rbd.sections:
                continue
            for row in rbd.sections[section].rows:
                try:
                    obj = from_row(row)
                except (ValueError, KeyError):
                    continue
                index[(kind, obj.id)] = name_of(obj)
        return index

    def _name_index(self) -> dict[tuple[str, int], str]:
        """The whole-model (kind, id) -> name map, built on first use.

        `_rebuild_scene` only pays for this scan when the visible level
        actually has a dependency badge; a dependency added later (an
        Inspector edit, an undo) must not render as "Block #12", so the
        first lookup builds it."""
        if self._global_name_index is None:
            self._global_name_index = self._build_global_name_index()
        return self._global_name_index
