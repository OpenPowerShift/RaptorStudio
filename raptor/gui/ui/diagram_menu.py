"""The diagram canvas right-click menus (a mixin of `DiagramView`).

Every menu is a `ContextMenu` with the same groups in the same order: the
common commands, the thing itself, its place in the structure, and debugging.
A command that could apply but does not now is greyed and says why; one that
never could is left out. See `docs/design/ui-guidelines.md`.
"""
from __future__ import annotations
from functools import partial
from typing import TYPE_CHECKING, Any, cast
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import (
    QGraphicsItem,
    QMenu,
)
from raptor.gui.ui.context_menu import Common, ContextMenu, icon
from raptor.gui.ui.diagram_items import (
    _BlockItem,
    _EventItem,
    _HierItem,
    _LinkItem,
    _NodeItem,
    _RouteGripItem,
    _view_status,
)
from raptor.gui.ui.diagram_annotations import (
    ANNO_KIND_NOUNS,
    _ANNO_TEXT_KINDS,
    _ANNO_TYPES,
)
from raptor.gui.ui.diagram_common import (
    ALIGN_COMMANDS,
    DISTRIBUTE_COMMANDS,
    _dep_focus_offered,
    _properties_offered,
)


if TYPE_CHECKING:
    from raptor.gui.ui.diagram import DiagramView

#: The kinds of an item, as the rest of the canvas names them, and the
#: attribute that holds its id.
_KINDS: tuple[tuple[Any, str, str], ...] = (
    (_BlockItem, "block", "_block_id"),
    (_NodeItem, "node", "_node_id"),
    (_EventItem, "event", "_event_id"),
    (_HierItem, "hier", "_hier_id"),
    (_LinkItem, "link", "_link_num"),
)

def kind_and_id(item: Any) -> tuple[str, int]:
    """(kind, id) of a canvas item, or ("", 0)."""
    for cls, kind, attr in _KINDS:
        if isinstance(item, cls):
            return kind, int(getattr(item, attr, 0) or 0)
    return "", 0


class _At:
    """A place on the canvas to open a menu at, when no mouse event gives
    one: the Menu key and Shift+F10."""

    def __init__(self, point: QPoint) -> None:
        self._point = QPointF(point)

    def position(self) -> QPointF:
        return self._point

    def accept(self) -> None:
        """Nothing to accept."""


def _add_breakpoints_submenu(view, menu: ContextMenu, kind: str,
                             element_id: int) -> None:
    """Attach the Breakpoints ▸ submenu, falling back to a plain action."""
    submenu = menu.submenu("Breakpoints", "breakpoint_icon:text")
    builder = getattr(view, "breakpoint_submenu_builder", None)
    if builder is not None:
        try:
            builder(submenu, kind, int(element_id))
            return
        except Exception:
            pass
    act = submenu.addAction("Breakpoint…")
    act.triggered.connect(
        lambda _c=False: view.breakpoint_requested.emit(kind, int(element_id)))


class ContextMenuMixin:
    """Builds and shows the right-click menus for the canvas."""

    def _exec_menu(self: DiagramView, menu, event):  # type: ignore[misc]
        """Show `menu` at the pointer and return the chosen QAction (or
        None if dismissed).

        The one seam for every menu here: `QMenu.exec` is an overloaded,
        non-virtual PySide6 method that cannot be monkeypatched from the
        outside, so tests replace this, read `menu.commands()` and return
        the action to choose."""
        return menu.ask(self.viewport().mapToGlobal(
            event.position().toPoint()))

    def contextMenuEvent(self: DiagramView, event: QContextMenuEvent) -> None:  # type: ignore[misc]  # noqa: N802 - Qt name
        """The Menu key or Shift+F10: the menu of the selection, or of the
        canvas. A right-click has opened its menu on the press."""
        if event.reason() != QContextMenuEvent.Reason.Keyboard:
            super().contextMenuEvent(event)  # type: ignore[misc]
            return
        room = self.viewport().rect()
        chosen = self._scene.selectedItems()
        item = chosen[0] if chosen else None
        point = (self.mapFromScene(item.sceneBoundingRect().center())
                 if item is not None else room.center())
        if not room.contains(point):
            point = room.center()
        self._show_context_menu(_At(point), item=item)
        event.accept()

    def _menu_item(self: DiagramView, scene_pos: QPointF) -> Any:  # type: ignore[misc]
        """What a right-click at `scene_pos` is on. A hierarchy comes first,
        then an annotation, unless it is a picture behind an element."""
        items = self._scene.items(scene_pos)
        elements = [it for it in items if isinstance(
            it, (_BlockItem, _NodeItem, _EventItem, _LinkItem))]
        oval = next((it for it in items if isinstance(it, _HierItem)), None)
        if oval is not None:
            return oval
        in_front = False
        for it in items:
            in_front = in_front or it in elements
            if isinstance(it, tuple(_ANNO_TYPES)) and not (
                    in_front and getattr(it, "kind", None) == "image"):
                return it
        return elements[0] if elements else None

    def _show_context_menu(self: DiagramView, event, *, item: Any = None) -> None:  # type: ignore[misc]
        """The right-click menu for what is under the pointer, or `item`."""
        if getattr(self, "_fev_view_open", False):
            # Failure Effects View has its own menu on every right-click (menu 4).
            self.fev_menu_requested.emit(self.viewport().mapToGlobal(event.position().toPoint()))
            event.accept()
            return
        scene_pos = self.mapToScene(event.position().toPoint())
        menu = ContextMenu(self)
        grip = next((it for it in self._scene.items(scene_pos)
                     if isinstance(it, _RouteGripItem)), None)
        if grip is not None and item is None:
            menu.item("Delete Routing Point",
                      lambda: self.delete_route_grip(grip),
                      icon_name="delete_icon:text")
        else:
            self._fill_menu(menu, item or self._menu_item(scene_pos),
                            scene_pos)
        menu.run(self._exec_menu(menu, event))
        event.accept()

    def _fill_menu(self: DiagramView, menu: ContextMenu, item: Any,  # type: ignore[misc]
                   scene_pos: QPointF) -> None:
        if item is not None and not item.isSelected():
            # A menu acts on what it was opened on. One that is part of the
            # selection keeps the rest of it.
            self._scene.clearSelection()
            item.setSelected(True)
        at = self.scene_to_model(scene_pos)
        several = len([it for it in self._scene.selectedItems()
                       if it.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable]) >= 2
        if several:
            self._fill_selection_menu(menu, item, at)
        elif item is None:
            self._fill_background_menu(menu, at)
        elif isinstance(item, _LinkItem):
            self._fill_link_menu(menu, item, at)
        elif isinstance(item, tuple(_ANNO_TYPES)):
            self._fill_annotation_menu(menu, item, at)
        else:
            self._fill_element_menu(menu, item, at)

    # -- the groups -------------------------------------------------------

    def _add_common(self: DiagramView, menu: ContextMenu,  # type: ignore[misc]
                    at: tuple[float, float]) -> None:
        """Cut, Copy, Paste, Duplicate and Delete."""
        elements = self.selected_element_count()
        annotations = len(self._selected_annotation_ids())
        able = elements + annotations > 0
        why = "the Start and End nodes cannot be copied or deleted"
        count = self._n_deletable_selected()
        inside = bool(self.selected_elements()[3])
        if inside:
            does = "Delete the selection, and everything inside its hierarchies"
        elif count > 1:
            does = f"Delete the {count} selected items"
        else:
            does = ""
        menu.common(
            Common("home.cut", self.cut_selection, able, why),
            Common("home.copy", self.copy_selection, able, why),
            Common("home.paste", lambda: self.paste(at_model=at),
                   self.can_paste(),
                   "copy an element or an annotation first",
                   "Paste at the pointer"),
            Common("home.duplicate",
                   self.duplicate_selection if elements
                   else self._duplicate_selected_annotations, able, why),
            Common("model.delete", self.delete_selected, able, why, does))

    def _add_order(self: DiagramView, menu: ContextMenu) -> None:  # type: ignore[misc]
        """The order of overlapping annotations. Only for a selection that
        has one: an element is always in front."""
        if not self._selected_annotation_ids():
            return
        sub = menu.submenu("Order")
        for command, key in (("arrange.order_front", "front"),
                             ("arrange.order_forward", "forward"),
                             ("arrange.order_backward", "backward"),
                             ("arrange.order_back", "back")):
            menu.command(
                command,
                partial(self.set_annotation_order, key),
                enabled=self.annotation_order_target(key) is not None,
                why=("it is already in front of the others"
                     if key in ("front", "forward")
                     else "it is already behind the others"),
                into=sub)

    def _add_move_to(self: DiagramView, menu: ContextMenu) -> None:  # type: ignore[misc]
        """Move to ▸ the level above, or a hierarchy on this level."""
        if not self._selected_moves():
            return
        sub = menu.submenu("Move to")
        if self._current_parent != 0:
            menu.item("Parent Level", self._move_selection_to_parent,
                      icon_name="up_filled_icon:text", into=sub)
        self._hier_move_entries(sub)

    def _add_remove_links(self: DiagramView, menu: ContextMenu) -> None:  # type: ignore[misc]
        menu.item("Remove Links", self.remove_links_selected,
                  enabled=bool(self._links_of_selection()),
                  why="it has no links",
                  tip="Delete the links and keep the elements")

    def _add_special(self: DiagramView, menu: ContextMenu) -> None:  # type: ignore[misc]
        """Duplicate Special ▸ and Paste Special ▸."""
        blocks, nodes, events, hiers = self.selected_elements()
        count = len(blocks) + len(nodes) + len(events) + len(hiers)
        if not count:
            return
        sub = menu.submenu("Duplicate Special")
        menu.command("home.duplicate_parallel",
                     lambda: self.duplicate_parallel_form(self),
                     text="Duplicate in Parallel…",
                     enabled=len(blocks) == count == 1,
                     why="select one block", into=sub)
        menu.command("home.array", self._array_from_menu, into=sub)
        ready = self.special_context() is not None
        sub = menu.submenu("Paste Special", enabled=ready,
                           why="copy an element first")
        menu.command("home.paste_data", self._paste_special_from_menu,
                     enabled=ready, into=sub)
        for label, parts in (("Paste Tags (add)", ("Tags",)),
                             ("Paste Comment", ("Comment",)),
                             ("Paste Failure and Repair",
                              ("Failure", "Repair"))):
            menu.item(label, partial(self.paste_data, parts),
                      enabled=ready, into=sub)

    def _array_from_menu(self: DiagramView) -> None:  # type: ignore[misc]
        from raptor.gui.ui.count_form import ask_array
        answer = ask_array(self)
        if answer is not None:
            self.array_selection(*answer)

    def _paste_special_from_menu(self: DiagramView) -> None:  # type: ignore[misc]
        handler = getattr(self.window(), "_edit_paste_data", None)
        if handler is not None:
            handler()

    def _add_comment(self: DiagramView, menu: ContextMenu, kind: str,  # type: ignore[misc]
                     oid: int) -> None:
        menu.item("Convert Comment to Annotation",
                  lambda: self.comment_to_annotation(kind, oid),
                  icon_name="comment_notes_icon:text",
                  enabled=self.has_convertible_comment(kind, oid),
                  why="this element has no comment")

    def _add_out_of_service(self: DiagramView, menu: ContextMenu) -> None:  # type: ignore[misc]
        from raptor.gui.ui.diagram_out_of_service import (
            add_submenu, selected_targets)
        add_submenu(self, menu, selected_targets(self))

    def _add_pattern(self: DiagramView, menu: ContextMenu, kind: str,  # type: ignore[misc]
                     oid: int) -> None:
        """*Edit Pattern…* on anything that is part of a placed pattern."""
        from raptor.core import patterns
        if kind in ("block", "hier") and patterns.of_element(self._rbd_ref, kind, oid):
            menu.item("Edit Pattern…", lambda: self.pattern_requested.emit(kind, oid),
                      icon_name="patterns_icon:accent",
                      tip="Change the answers this pattern was built from")

    def _add_tags(self: DiagramView, menu: ContextMenu) -> None:  # type: ignore[misc]
        menu.command("data.tags", self.tags_requested.emit,
                     tip="Tag the selected elements")

    # -- one menu for each kind of thing ----------------------------------

    def _fill_element_menu(self: DiagramView, menu: ContextMenu, item: Any,  # type: ignore[misc]
                           at: tuple[float, float]) -> None:
        """A block, node, event or hierarchy."""
        kind, oid = kind_and_id(item)
        self._add_common(menu, at)
        if kind == "hier":
            menu.item("Open Hierarchy", lambda: self.enter_level(oid),
                      icon_name="hierarchy_icon:text")
        if kind == "hier" or _properties_offered(
                kind.title(), len(self._scene.selectedItems())):
            menu.item("Properties", self.properties_requested.emit,
                      icon_name="sliders_icon:text",
                      tip="Show it in the Inspector")
        self._add_pattern(menu, kind, oid)
        self._add_tags(menu)
        self._add_out_of_service(menu)
        # The only way to a dependency badge's target. A dependency on its
        # own node or on the whole system has nowhere to go.
        badge = getattr(item, "_dep_badge", None) or {}
        if _dep_focus_offered(len(self._scene.selectedItems()), bool(
                badge.get("target_kind") and badge.get("target_name"))):
            menu.item("Focus on Dependency", lambda: self._on_dep_click(item),
                      icon_name="chain_link_icon:text")
        menu.group()
        self._add_move_to(menu)
        if kind == "hier":
            menu.item("Dissolve Hierarchy (keep contents)",
                      lambda: self._dissolve_hierarchies([oid]),
                      icon_name="expand_all_icon:text")
        self._add_remove_links(menu)
        self._add_order(menu)
        self._add_special(menu)
        menu.group()
        self._add_comment(menu, kind, oid)
        _add_breakpoints_submenu(self, menu, kind, oid)

    def _fill_selection_menu(self: DiagramView, menu: ContextMenu, item: Any,  # type: ignore[misc]
                             at: tuple[float, float]) -> None:
        """Two or more things that can be moved."""
        self._add_common(menu, at)
        if self.selected_element_count():
            self._add_tags(menu)
        self._add_out_of_service(menu)
        menu.group()
        align = menu.submenu("Align", "align_hcenter_icon:text")
        for icon_name, label, mode in ALIGN_COMMANDS:
            menu.item(label, partial(self.align_selected, mode),
                      icon_name=f"{icon_name}:text", into=align)
        align.addSeparator()
        enough = self.selected_movable_count() >= 3
        for icon_name, label, axis in DISTRIBUTE_COMMANDS:
            menu.item(label, partial(self.distribute_selected, axis),
                      icon_name=f"{icon_name}:text", enabled=enough,
                      why="select three or more items", into=align)
        self._add_order(menu)
        self._add_move_to(menu)
        if self.selected_element_count():
            self._add_remove_links(menu)
            self._add_special(menu)
        menu.group()
        kind, oid = kind_and_id(item)
        if kind and kind != "link":
            self._add_comment(menu, kind, oid)
        _add_breakpoints_submenu(self, menu, "", 0)

    def _fill_link_menu(self: DiagramView, menu: ContextMenu, item: Any,  # type: ignore[misc]
                        at: tuple[float, float]) -> None:
        """A link. It cannot be cut, copied or duplicated by itself."""
        number = getattr(item, "_link_num", None)
        # A link still being drawn has no number yet, and takes no point.
        if isinstance(number, int):
            menu.item("Add Routing Point",
                      lambda: self._add_routing_point(number, at),
                      tip="Add a bend that you can drag")
        menu.command("model.delete", self.delete_selected, text="Delete")
        menu.group()
        _add_breakpoints_submenu(self, menu, "link", int(number or 0))

    def _add_routing_point(self: DiagramView, number: int,  # type: ignore[misc]
                           at: tuple[float, float]) -> None:
        added = self.insert_routing_node(number, *at) is not None
        _view_status(self, "Routing point added" if added
                     else "Cannot add a routing point on that link")

    def _fill_annotation_menu(self: DiagramView, menu: ContextMenu,  # type: ignore[misc]
                              item: Any, at: tuple[float, float]) -> None:
        kind = getattr(item, "kind", "text")
        self._add_common(menu, at)
        if kind in _ANNO_TEXT_KINDS:
            menu.item("Edit Text…", lambda: self._edit_annotation_text(item),
                      icon_name="text_annotation_icon:text")
        if kind == "image":
            menu.adopt(self.add_image_actions(menu, item._anno_id))
        # "&&" draws one ampersand; a single "&" underlines the next letter.
        menu.item("Colours && Font…", self._annotation_style_from_menu,
                  icon_name="droplet_icon:text",
                  tip="Show its style in the Inspector")
        # "Style one, then place the rest": this annotation's look becomes
        # the starting style of every later one of its kind.
        nouns = ANNO_KIND_NOUNS.get(kind, (kind, kind))
        menu.item(f"Set as Default for New {nouns[1]}",
                  lambda: self.set_annotation_style_default(
                      kind, cast(Any, item).props))
        if self.has_annotation_style_default(kind):
            menu.item(f"Reset {nouns[1]} Default to Factory",
                      lambda: self.clear_annotation_style_default(kind))
        menu.group()
        self._add_order(menu)

    def _annotation_style_from_menu(self: DiagramView) -> None:  # type: ignore[misc]
        _view_status(self, "Opening Colours & Font for this "
                     "annotation in the Inspector")
        self.properties_requested.emit()

    def _fill_background_menu(self: DiagramView, menu: ContextMenu,  # type: ignore[misc]
                              at: tuple[float, float]) -> None:
        """The empty canvas."""
        menu.command("home.paste", lambda: self.paste(at_model=at),
                     enabled=self.can_paste(),
                     why="copy an element or an annotation first",
                     tip="Paste at the pointer")
        menu.command("home.select_all", self.select_all)
        menu.group()
        snap = menu.command("view.snap", lambda: self.set_snap_enabled(
            snap.isChecked()))
        # A tick and an icon would take the same place.
        snap.setIcon(icon(""))
        snap.setCheckable(True)
        snap.setChecked(bool(self._snap_state["x"] or self._snap_state["y"]))
        menu.command("arrange.fit", self.fit_all, text="Fit All")

    def _hier_move_entries(self: DiagramView, sub: QMenu) -> None:  # type: ignore[misc]
        """One entry for each hierarchy the selection can move into, after
        *New Hierarchy…*: wrapping a group in a new one is the common case."""
        from raptor.core.input_rules import MAX_HIERARCHY_DEPTH
        from raptor.gui.ui.context_menu import explain
        new = sub.addAction(icon("hierarchy_icon:text"), "New Hierarchy…",
                            self._new_hierarchy_for_selection)
        explain(new, self._current_depth() < MAX_HIERARCHY_DEPTH,
                f"Hierarchies can nest {MAX_HIERARCHY_DEPTH} deep")
        others = [hid for hid in sorted(self.hiers)
                  if hid != self._current_parent]
        if others:
            sub.addSeparator()
        for hid in others:
            sub.addAction(self.hiers[hid].name,
                          partial(self._reparent_selection_into, hid))
