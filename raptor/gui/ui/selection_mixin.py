"""Selection and edit signals from the canvas, explorer and inspector.

Expects on `self`: the window's docks, `_rbd` and `_statusbar`."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from PySide6.QtWidgets import QApplication





if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtCore
    import PySide6.QtWidgets
    import raptor.gui.ui.diagram
    import raptor.gui.ui.explorer
    import raptor.gui.ui.inspector
else:
    _Base = object


class SelectionMixin(_Base):
    """Selection and edit signals from the canvas, explorer and inspector."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        _diagram_dock: raptor.gui.ui.diagram.DiagramDock
        _explorer: raptor.gui.ui.explorer.ExplorerDock
        _inspector: raptor.gui.ui.inspector.InspectorDock
        _inspector_select_timer: PySide6.QtCore.QTimer
        _explorer_selection: list[str]
        _explorer_selection_rbd: Any
        _rbd: Any
        _pending_block_selection: int | None
        _pending_inspector_selection: tuple[str, int] | None
        _statusbar: PySide6.QtWidgets.QStatusBar
        def _open_project_settings(self) -> None: ...
        def _schedule_view_refresh(self) -> None: ...
        def _run_owns_escape(self) -> bool: ...

    def _queue_inspector_selection(self, kind: str, oid: int) -> None:
        """Queue one Inspector rebuild on the debounce timer (see
        `_on_canvas_block_selected`)."""
        self._pending_multi_selection = False
        if kind == "block":
            self._pending_block_selection = int(oid)
            self._pending_inspector_selection = None
        else:
            self._pending_block_selection = None
            self._pending_inspector_selection = (kind, int(oid))
        self._inspector_select_timer.start()

    def _queue_multi_selection(self) -> None:
        """Queue the shared-fields Inspector for a multi-element click."""
        self._pending_multi_selection = True
        self._pending_block_selection = None
        self._pending_inspector_selection = None
        self._inspector_select_timer.start()

    def _show_multi_inspector(self) -> None:
        view = self._diagram_dock.view
        blocks, nodes, events, hiers = view.selected_elements()
        kinds = [(k, ids) for k, ids in
                 (("block", blocks), ("node", nodes), ("event", events),
                  ("hier", hiers)) if ids]
        if not kinds:
            return
        if len(kinds) > 1:
            self._inspector.show_multi_mixed(view, kinds)
            return
        kind, ids = kinds[0]
        source_map = {"block": view.blocks, "node": view.nodes,
                      "event": view.events, "hier": view.hiers}
        source = cast(dict[int, Any], source_map[kind])
        self._inspector.show_multi(kind, ids, source, view)

    def _on_canvas_block_selected(self, block_id: int, _name: str):
        """Queue the Inspector rebuild instead of doing it in the click.

        A click costs ~9 ms of Inspector rebuild on a large model, and a
        rubber-band drag or arrow-key walk emits a selection for every
        element it passes. Coalescing means the rebuild happens once, for
        the element the user stopped on; the click itself returns at once
        and the canvas repaint is not queued behind seven tab builders.
        """
        if self._diagram_dock.view.selected_element_count() > 1:
            self._queue_multi_selection()
        else:
            self._queue_inspector_selection("block", block_id)
        results = getattr(self, "_results", None)
        if results is not None:
            results.highlight_element("block", block_id)

    def _flush_canvas_block_selection(self) -> None:
        bid = self._pending_block_selection
        other = self._pending_inspector_selection
        multi = getattr(self, "_pending_multi_selection", False)
        self._pending_block_selection = None
        self._pending_inspector_selection = None
        self._pending_multi_selection = False
        if multi:
            self._show_multi_inspector()
            return
        v = self._diagram_dock.view
        # The model may have been rebuilt (level change, reopen) while the
        # click was queued; a stale id must not show another model's block.
        if bid is not None:
            if bid in v.blocks:
                self._inspector.show_block(bid, v.blocks)
            return
        if other is None:
            return
        kind, oid = other
        if kind == "node" and oid in v.nodes:
            self._inspector.show_node(oid, v.nodes)
        elif kind == "event" and oid in v.events:
            self._inspector.show_event(v.events[oid])
        elif kind == "hier" and oid in v.hiers:
            self._inspector.show_hier(v.hiers[oid])
        elif kind == "annotation":
            item = v._anno_items.get(oid)
            if item is not None:
                self._inspector.show_annotation(item)

    def _cancel_pending_block_selection(self) -> None:
        self._pending_block_selection = None
        self._pending_inspector_selection = None
        self._pending_multi_selection = False
        self._inspector_select_timer.stop()

    def _on_canvas_node_selected(self, node_id: int, _name: str):
        # Same coalescing as a block: a node's Inspector rebuild is the
        # heavier of the two (its Dependency tab lists every block).
        if self._diagram_dock.view.selected_element_count() > 1:
            self._queue_multi_selection()
        else:
            self._queue_inspector_selection("node", node_id)

    def _on_canvas_event_selected(self, event_id: int):
        if self._diagram_dock.view.selected_element_count() > 1:
            self._queue_multi_selection()
        else:
            self._queue_inspector_selection("event", event_id)

    def _select_canvas_item(self, item) -> None:
        """Select `item` alone and centre the view on it -- shared by
        every Explorer selection handler, which otherwise only updates
        the Inspector's content without touching the canvas selection or
        scroll position. Safe to call with `None` (nothing found -- a
        no-op, not an error)."""
        if item is None:
            return
        v = self._diagram_dock.view
        for it in list(v._scene.selectedItems()):
            it.setSelected(False)
        item.setSelected(True)
        v.centerOn(item)

    # The Explorer lists the whole model; the canvas and the Inspector work
    # on the level on screen. Each handler first opens the element's own
    # level (`reveal_element`), then selects it.
    def _clear_explorer_selection(self, *_args) -> None:
        """A real canvas selection supersedes the Explorer's cross-level
        selection; a programmatic one re-sets it after selecting."""
        self._explorer_selection = []
        self._explorer_selection_rbd = None
        sync_tags = getattr(self, "_sync_tags_panel_selection", None)
        if callable(sync_tags):
            sync_tags()

    def _live_explorer_selection(self) -> list[str]:
        """The Explorer's cross-level refs, or [] once they are stale: a
        different model is open, or an element was deleted since."""
        refs = list(getattr(self, "_explorer_selection", None) or [])
        if not refs:
            return []
        if getattr(self, "_explorer_selection_rbd", None) is not self._rbd:
            self._explorer_selection = []
            return []
        from raptor.core.fileio.typed import row_int
        sections = getattr(self._rbd, "sections", {}) or {}
        live = set()
        for kind, section in (("block", "BLOCK_DATA"), ("node", "NODE_DATA"),
                              ("event", "EVENT_DATA"),
                              ("hier", "HIERARCHY_DATA")):
            sec = sections.get(section)
            for row in (sec.rows if sec is not None else ()):
                live.add(f"{kind}:{row_int(row.get('ID'), 0)}")
        return [ref for ref in refs if ref in live]

    @staticmethod
    def _ref_parent(view, kind: str, oid: int) -> int:
        """The hierarchy level an element ref lives on (0 at Home)."""
        from raptor.core.fileio.typed import row_int
        section, col = {
            "block": ("BLOCK_DATA", "ParentId"),
            "node": ("NODE_DATA", "parent"),
            "event": ("EVENT_DATA", "ParentId"),
            "hier": ("HIERARCHY_DATA", "Parent"),
        }.get(kind, ("", ""))
        rbd = getattr(view, "_rbd_ref", None)
        sec = (getattr(rbd, "sections", {}) or {}).get(section)
        for row in (sec.rows if sec is not None else ()):
            if row_int(row.get("ID"), 0) == int(oid):
                return row_int(row.get(col), 0)
        return 0

    def _on_explorer_elements_selected(self, refs) -> None:
        """Select the Explorer's matches on the canvas where they share a
        level; a cross-level selection keeps its refs for Data ▸ Tags."""
        refs = [str(r) for r in (refs or [])]
        if not refs:
            self._clear_explorer_selection()
            return
        view = self._diagram_dock.view
        parsed = []
        for ref in refs:
            kind, _, ident = ref.partition(":")
            try:
                parsed.append((kind, int(ident)))
            except ValueError:
                continue
        if not parsed:
            return
        parents = {self._ref_parent(view, kind, oid)
                   for kind, oid in parsed}
        first_kind, first_id = parsed[0]
        if len(parents) == 1:
            view.reveal_element(first_kind, first_id)
            items: dict[str, dict[int, Any]] = {
                "block": view._block_items, "node": view._node_items,
                "event": view._event_items, "hier": view._hier_items}
            for it in list(view._scene.selectedItems()):
                it.setSelected(False)
            first_item = None
            for kind, oid in parsed:
                item = items.get(kind, {}).get(oid)
                if item is not None:
                    item.setSelected(True)
                    if first_item is None:
                        first_item = item
            if first_item is not None:
                view.centerOn(first_item)
            if first_kind == "block":
                self._inspector.show_block(first_id, view.blocks)
            elif first_kind == "node":
                self._inspector.show_node(first_id, view.nodes)
            elif first_kind == "event" and first_id in view.events:
                self._inspector.show_event(view.events[first_id])
            self._statusbar.showMessage(
                f"{len(parsed)} element(s) selected", 6000)
        else:
            view.locate_id(first_kind, first_id)
            self._statusbar.showMessage(
                f"{len(parsed)} matches across {len(parents)} levels; the "
                f"first is shown. Data ▸ Tags applies to all of them.",
                10000)
        self._explorer_selection = refs
        self._explorer_selection_rbd = self._rbd
        sync_tags = getattr(self, "_sync_tags_panel_selection", None)
        if callable(sync_tags):
            sync_tags()

    def _on_explorer_block_selected(self, block_id: int):
        self._cancel_pending_block_selection()
        v = self._diagram_dock.view
        if not v.reveal_element("block", block_id):
            return
        self._inspector.show_block(block_id, v.blocks)
        self._select_canvas_item(v._block_items.get(block_id))

    def _on_explorer_node_selected(self, node_id: int):
        self._cancel_pending_block_selection()
        v = self._diagram_dock.view
        if not v.reveal_element("node", node_id):
            return
        self._inspector.show_node(node_id, v.nodes)
        self._select_canvas_item(v._node_items.get(node_id))

    def _on_explorer_hier_selected(self, hier_id: int):
        """A hierarchy row selects its oval on the level that holds it; the
        canvas selection queues the Inspector, as a click on the oval does."""
        self._cancel_pending_block_selection()
        v = self._diagram_dock.view
        if v.reveal_element("hier", hier_id):
            self._select_canvas_item(v._hier_items.get(hier_id))

    def _on_explorer_event_selected(self, event_id: int):
        v = self._diagram_dock.view
        if not v.reveal_element("event", event_id):
            return
        event = v.events.get(event_id)
        if event is not None:
            self._inspector.show_event(event)
        self._select_canvas_item(v._event_items.get(event_id))

    # A table row shows its element with a highlight, which leaves the
    # selection, and so the Inspector, as they are (`row_highlight`).
    def _show_on_canvas(self, kind: str, oid: int,
                        link: int | None = None) -> None:
        """Highlight the element, and the link, that a table row names, and
        say so in the status bar."""
        view = self._diagram_dock.view
        found = view.show_highlight(kind, oid, link)
        name = view.element_name(kind, oid)
        if not name:
            self._say_shown(f"Couldn't find {kind} id {oid} on the canvas")
        elif found == "inside":
            self._say_shown(
                f"{name} is inside the highlighted hierarchy. Right-click "
                "its row to go there.")
        elif not found and view.highlight is None:
            self._say_shown(f"{name} is on another level. Right-click its row "
                            "to go there.")
        elif self._run_owns_escape() or QApplication.activeModalWidget():
            # Esc pauses the run, or closes the window with the table.
            self._say_shown(f"Showing {name}. Right-click ▸ Go to element "
                            "selects it.")
        else:
            self._say_shown(f"Showing {name}. Esc clears it; right-click ▸ "
                            "Go to element selects it.")

    #: The status bar's message about the highlight, as shown.
    _shown_message = ""

    def _say_shown(self, text: str) -> None:
        self._statusbar.showMessage(text, 6000)
        self._shown_message = self._statusbar.currentMessage()

    def _show_named_on_canvas(self, kind: str, name: str) -> None:
        """The same for a result table, whose rows have names, not ids."""
        found = self._find_result(kind, name)
        if found is not None:
            self._show_on_canvas(*found)
            return
        self._diagram_dock.view.clear_highlight()
        if not self._is_remainder(name):
            name = name.removeprefix(" > ")
            self._say_shown(f"Couldn't find {kind} '{name}' in the model")

    #: What a result row's kind can be on the canvas. The results call every
    #: element a block, though an event, a node or a hierarchy can be in a
    #: ranking too.
    _RESULT_KINDS = {"block": ("block", "event", "node", "hier"),
                     "element": ("block", "event", "node", "hier"),
                     "hierarchy": ("hier",)}

    @staticmethod
    def _is_remainder(name: str) -> bool:
        """A row that gathers what has no element of its own. An element can
        have such a name too, so look for one first."""
        return name in {"(no hierarchy)", "Not in a hierarchy", "other"}

    def _find_result(self, kind: str, name: str) -> tuple[str, int] | None:
        """(kind, id) of the element a result row names, for showing it and
        for going to it alike."""
        view = self._diagram_dock.view
        for candidate in self._RESULT_KINDS.get(kind, (kind,)):
            if oid := view.element_id(candidate, name):
                return candidate, oid
        return None

    def _select_element(self, kind: str, oid: int) -> bool:
        """Select an element, opening its level if necessary."""
        found = self._diagram_dock.view.locate_id(kind, oid,
                                                  always_centre=False)
        if not found:
            self._statusbar.showMessage(
                f"Couldn't find {kind} id {oid} on the canvas", 6000)
        return found

    def _go_to_element(self, kind: str, oid: int) -> None:
        """*Go to element*: select it, and make it glow as a click on a row
        does. After a move to another level it is hard to see where it is."""
        if self._select_element(kind, oid):
            self._diagram_dock.view.show_highlight(kind, oid)

    def _on_highlight_changed(self, shown: Any) -> None:
        self._inspector.mark_shown_link(shown.link if shown else None)
        if (shown is None and self._shown_message
                and self._statusbar.currentMessage() == self._shown_message):
            self._statusbar.clearMessage()

    def _on_explorer_sysconfig_selected(self):
        """The Explorer's Project Settings entry opens the dialog."""
        self._open_project_settings()

    def _note_shared_name(self, kind: str, name: str, source: tuple) -> None:
        """Elements may share a name (Raptor 7's own FactoryDemo has two `CMD_5000`), so a rename is never refused;
        but a selector, a report row or a search by that name then matches both, so say so."""
        items, attr = source
        n = sum(1 for o in items.values() if getattr(o, attr, None) == name)
        if n > 1:
            self._statusbar.showMessage(
                f"{n} {kind}s are now named '{name}'. That is allowed, but selectors, searches and reports that "
                f"use the name will match all of them.", 9000)

    def _defer_rename_refresh(self) -> None:
        """Refresh the Inspector and Explorer after a rename, on the next
        event-loop turn -- never from inside the name editor's
        `editingFinished`.

        That signal fires while the QLineEdit is losing focus. Rebuilding
        the Inspector there calls `_clear_tab`, which unparents and deletes
        the focused editor; Qt then continues the focus chain through a
        deleted widget and crashes in `QWidget::setFocus`.
        `_schedule_view_refresh` runs after the focus change has finished.
        """
        self._schedule_view_refresh()

    def _on_block_renamed(self, block_id: int, new_name: str):
        v = self._diagram_dock.view
        v.rename_block(block_id, new_name)  # Also marks the model dirty (model_changed).
        self._note_shared_name('block', new_name, (v.blocks, 'name'))
        self._defer_rename_refresh()

    def _on_node_renamed(self, node_id: int, new_name: str):
        v = self._diagram_dock.view
        v.rename_node(node_id, new_name)  # Also marks the model dirty (model_changed).
        self._note_shared_name('node', new_name, (v.nodes, 'node_name'))
        self._defer_rename_refresh()

    def _on_event_renamed(self, eid: int, new_name: str):
        v = self._diagram_dock.view
        v.rename_event(eid, new_name)
        self._note_shared_name('event', new_name, (v.events, 'name'))
        self._defer_rename_refresh()

    def _on_event_field_changed(self, eid: int, field: str, value: float):
        self._diagram_dock.view.set_event_field(eid, field, value)

    def _on_phasing_changed(self, kind: str, oid: int, phased: bool,
                            entries: list):
        self._diagram_dock.view.set_element_phasing(
            kind, oid, phased, entries)
        self._statusbar.showMessage(
            f"Phasing {'set' if phased else 'cleared'} for "
            f"{kind} {oid}")

    def _on_hier_renamed(self, hier_id: int, new_name: str):
        v = self._diagram_dock.view
        v.rename_hier(hier_id, new_name)
        self._note_shared_name('hierarchy', new_name, (v.hiers, 'name'))
        self._defer_rename_refresh()

    def _on_block_dist_type_changed(self, bid: int, which: str, code: int):
        """Inspector distribution change. The parameters used to stay as
        they were, so Exponential(100) became Weibull(shape 100, scale 0),
        and the first edit was refused for the field the user had not
        touched yet. When the old values are not valid for the new
        distribution, it gets valid ones with the same mean -- in the same
        undo step (`DiagramView.change_block_dist`, shared with the Data
        Tables grid)."""
        v = self._diagram_dock.view
        if bid not in v.blocks:
            return
        v.change_block_dist(bid, which, code)
        self._inspector.show_block(bid, v.blocks)

    def _on_block_fail_params_changed(self, block_id: int, values: list):
        self._diagram_dock.view.set_block_fail_params(block_id, values)

    def _on_block_stream_changed(self, block_id: int, value: int):
        """Inspector stream edit. A SYSTEM pick (201..210) arrives from
        both the failure and repair signals in quick succession -- the
        dialog writes both sides from one combo -- so route each side's
        own signal to its own 'which'."""
        v = self._diagram_dock.view
        sender = self.sender()
        which = ("F" if sender is self._inspector.block_fail_stream_changed
                 else "R")
        if not v.set_block_stream(block_id, which, value):
            self._statusbar.showMessage(
                "Invalid stream — independent 1..110, system A..J "
                "(antithetic stored as negative)", 8000)

    def _on_block_repair_params_changed(self, block_id: int, values: list):
        self._diagram_dock.view.set_block_repair_params(block_id, values)

    def _on_block_pm_freq_changed(self, block_id: int, value: float):
        self._diagram_dock.view.set_block_pm_freq(block_id, value)

    def _on_node_good_paths_changed(self, node_id: int, value: int):
        self._diagram_dock.view.set_node_good_paths(node_id, value)
