"""The diagram canvas right-click menus (a mixin of `DiagramView`)."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any, cast
from PySide6.QtWidgets import (
    QGraphicsItem,
)
from raptor.gui.i18n import tr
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
    _dep_focus_offered,
    _properties_offered,
)


if TYPE_CHECKING:
    from raptor.gui.ui.diagram import DiagramView


def _add_breakpoints_submenu(view, menu, kind: str, element_id: int) -> None:
    """Attach the Breakpoints ▸ submenu, falling back to a plain action."""
    submenu = menu.addMenu("Breakpoints")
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

        Every context menu in `_show_context_menu` goes through this one
        seam rather than calling `QMenu.exec` inline. `QMenu.exec` is an
        overloaded, non-virtual PySide6 method that cannot be monkey-
        patched from the outside (unlike `QDialog.exec`, which the UI
        sweeps already stub), so a method is the only way to drive these
        menus headlessly -- and being able to assert on the items and
        their enabled state is the only way to keep the "disabled when
        appropriate" contract honest.
        """
        from raptor.gui import i18n
        i18n.translate_widgets(menu)
        return menu.exec(self.viewport().mapToGlobal(
            event.position().toPoint()))

    def _show_context_menu(self: DiagramView, event):  # type: ignore[misc]
        from PySide6.QtWidgets import QMenu
        if getattr(self, "_fev_view_open", False):
            # Failure Effects View has its own menu on every right-click (menu 4).
            self.fev_menu_requested.emit(self.viewport().mapToGlobal(event.position().toPoint()))
            event.accept()
            return
        scene_pos = self.mapToScene(event.position().toPoint())
        grip = next((it for it in self._scene.items(scene_pos)
                     if isinstance(it, _RouteGripItem)), None)
        if grip is not None:
            menu = QMenu(self)
            delete_act = menu.addAction("Delete routing point")
            chosen = self._exec_menu(menu, event)
            if chosen is delete_act:
                self.delete_route_grip(grip)
            event.accept()
            return
        sel_count = len([it for it in self._scene.selectedItems()
                         if it.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable])
        align_menu = None
        if sel_count >= 2:
            menu = QMenu(self)
            align_menu = menu.addMenu("Align")
            for label, m in (("Left", "left"), ("Right", "right"),
                             ("Top", "top"), ("Bottom", "bottom"),
                             ("Centre horizontally", "hcenter"),
                             ("Centre vertically", "vcenter")):
                align_menu.addAction(label,
                                     lambda m2=m: self.align_selected(m2))
            dist_menu = menu.addMenu("Distribute")
            dist_menu.addAction("Horizontally",
                                lambda: self.distribute_selected("h"))
            dist_menu.addAction("Vertically",
                                lambda: self.distribute_selected("v"))
            menu.addSeparator()
            out_act = None
            if self._current_parent != 0:
                out_act = menu.addAction("Move to parent level")
            self._hier_move_submenu(menu)
            # Z-order only when the selection actually contains a note
            # (see the single-element menu's own note).
            order_acts = (self._add_order_actions(menu)
                          if self._selected_annotation_ids() else {})
            # The multi-selection menu short-circuits before the element
            # menu below, so offer conversion for the element actually
            # right-clicked here too (a multi-select must not lose it).
            clicked_multi = None
            for it in self._scene.items(scene_pos):
                if isinstance(it, (_BlockItem, _NodeItem, _EventItem,
                                   _HierItem)):
                    clicked_multi = it
                    break
            comment_act0 = None
            comment_target0 = None
            if clicked_multi is not None:
                if isinstance(clicked_multi, _BlockItem):
                    kind0, oid0 = "block", int(clicked_multi._block_id)
                elif isinstance(clicked_multi, _NodeItem):
                    kind0, oid0 = "node", int(clicked_multi._node_id)
                elif isinstance(clicked_multi, _EventItem):
                    kind0, oid0 = "event", int(clicked_multi._event_id)
                else:
                    kind0, oid0 = "hier", int(clicked_multi._hier_id)
                comment_target0 = (kind0, oid0)
                comment_act0 = menu.addAction(
                    "Convert comment to annotation")
                comment_act0.setEnabled(self.has_convertible_comment(
                    kind0, oid0))
            from raptor.gui.ui.diagram_out_of_service import (
                add_submenu, selected_targets)
            add_submenu(self, menu, selected_targets(self))
            _add_breakpoints_submenu(self, menu, "", 0)
            remove_links_act0 = menu.addAction("Remove Links")
            tags_act0 = menu.addAction("Tags…")
            tags_act0.setToolTip(
                "Tag the selected elements")
            # The count includes the annotations -- the delete takes
            # them along now, so the number has to (and `sel_count`
            # alone misses arrows, which are not ItemIsMovable).
            del_act = menu.addAction(
                f"Delete {self._n_deletable_selected()} selected")
            chosen0 = self._exec_menu(menu, event)
            if comment_target0 is not None and comment_act0 is not None \
                    and chosen0 is comment_act0:
                kind0, oid0 = comment_target0
                self.comment_to_annotation(kind0, oid0)
            elif chosen0 is remove_links_act0:
                self.remove_links_selected()
            elif chosen0 is tags_act0:
                self.tags_requested.emit()
            elif chosen0 is del_act:
                self.delete_selected()
            elif chosen0 is out_act:
                self._move_selection_to_parent()
            else:
                for key, act in order_acts.items():
                    if chosen0 is act:
                        self.set_annotation_order(key)
                        break
            event.accept()
            return

        # right-click on a hierarchy oval -> Cut/Copy subtree, Delete with
        # contents, or dissolve the oval and keep its contents.
        for it2 in self._scene.items(scene_pos):
            if isinstance(it2, _HierItem):
                hid_menu = QMenu(self)
                cut_h = hid_menu.addAction("Cut hierarchy")
                copy_h = hid_menu.addAction("Copy hierarchy")
                comment_h = hid_menu.addAction(
                    "Convert comment to annotation")
                comment_h.setEnabled(self.has_convertible_comment(
                    "hier", it2._hier_id))
                hid_menu.addSeparator()
                from raptor.gui.ui.diagram_out_of_service import add_submenu
                add_submenu(self, hid_menu, [("hier", int(it2._hier_id))])
                tags_h = hid_menu.addAction("Tags…")
                _add_breakpoints_submenu(self, hid_menu, "hier",
                                         int(it2._hier_id))
                hid_menu.addSeparator()
                dissolve_h = hid_menu.addAction(
                    "Dissolve hierarchy (keep contents)")
                hid_menu.addSeparator()
                del_h = hid_menu.addAction("Delete hierarchy and contents")
                chosen_h = self._exec_menu(hid_menu, event)
                if chosen_h is copy_h:
                    self._scene.clearSelection()
                    it2.setSelected(True)
                    self.copy_selection()
                    _view_status(self, "Hierarchy copied — Paste here "
                                 "on the canvas to duplicate")
                elif chosen_h is cut_h:
                    self._scene.clearSelection()
                    it2.setSelected(True)
                    self.copy_selection()
                    # Cut copies the subtree, then removes it entirely.
                    self.delete_selected()
                    _view_status(self, "Hierarchy cut — Paste to "
                                 "recreate it")
                elif chosen_h is comment_h:
                    self._scene.clearSelection()
                    it2.setSelected(True)
                    self.comment_to_annotation("hier", it2._hier_id)
                elif chosen_h is tags_h:
                    self._scene.clearSelection()
                    it2.setSelected(True)
                    self.tags_requested.emit()
                elif chosen_h is del_h:
                    self._scene.clearSelection()
                    it2.setSelected(True)
                    self.delete_selected()
                elif chosen_h is dissolve_h:
                    self._dissolve_hierarchies([it2._hier_id])
                event.accept()
                return

        # right-click on an annotation -> the full command set for an
        # overlay: edit, order, duplicate, delete. copy_selection()/
        # paste() already handle annotations; this menu needs its own
        # entries since annotations short-circuit past the block/node/
        # event menu below.
        #
        # "Paste Here" is demoted BELOW Cut/Copy (and renamed to say it
        # drops the copy on this exact spot, which is why it used to read
        # as "paste on top of the thing I clicked"). Every item is
        # enabled only when it would do something.
        in_front = False        # an element in front of a (solid) picture
        for it in self._scene.items(scene_pos):
            in_front = in_front or isinstance(
                it, (_BlockItem, _NodeItem, _EventItem, _LinkItem))
            if isinstance(it, tuple(_ANNO_TYPES)) and not (
                    in_front and getattr(it, "kind", None) == "image"):
                anno: Any = it     # one of _ANNO_TYPES, all QGraphicsItems
                if not anno.isSelected():
                    self._scene.clearSelection()
                    anno.setSelected(True)
                mx, my = self.scene_to_model(scene_pos)
                n_annos = len(self._selected_annotation_ids())
                menu2 = QMenu(self)
                # Edit the text in place rather than making the user
                # hunt for the item's middle: this annotation is already
                # the sole selection.
                edit_act = None
                if getattr(it, "kind", None) in _ANNO_TEXT_KINDS:
                    edit_act = menu2.addAction("Edit Text…")
                image_acts = (self.add_image_actions(menu2, anno._anno_id)
                              if getattr(it, "kind", None) == "image" else {})
                cut_act2 = menu2.addAction(tr("Cut", "Command"))
                copy_act2 = menu2.addAction("Copy")
                paste_act2 = menu2.addAction("Paste Here (at pointer)")
                paste_act2.setEnabled(self.can_paste())
                menu2.addSeparator()
                # "&&" not "&": Qt reads a single ampersand in an action
                # text as a mnemonic marker and underlines the NEXT
                # character, so this item rendered as "Colours _Font…".
                # Doubling it draws a literal ampersand, which is what
                # the label says.
                prop_act = menu2.addAction("Colours && Font…")
                # Colours & Font really opens the panel: it emits
                # `properties_requested` like the element menu's
                # "Properties" does, so a closed Inspector dock is
                # raised instead of the press doing nothing but writing
                # a status-bar line. It no longer re-selects just `it`,
                # which used to silently collapse a multi-selection.
                order_acts = self._add_order_actions(menu2)
                dup_act = menu2.addAction("Duplicate")
                # "Style one, then place the rest": adopt THIS
                # annotation's colours/line/font as the starting style
                # for every future shape of its kind, so a diagram full
                # of callouts does not need the Inspector reopened per
                # shape. Offers the reset too, but only once a default
                # has actually been saved for that kind.
                kind = getattr(it, "kind", "text")
                nouns = ANNO_KIND_NOUNS.get(kind, (kind, kind))
                set_def_act = menu2.addAction(
                    f"Set as Default for New {nouns[1]}")
                clear_def_act = None
                if self.has_annotation_style_default(kind):
                    clear_def_act = menu2.addAction(
                        f"Reset {nouns[1]} Default to Factory")
                menu2.addSeparator()
                del_act = menu2.addAction(
                    f"Delete {n_annos} annotations" if n_annos > 1
                    else "Delete annotation")
                chosen2 = self._exec_menu(menu2, event)
                if chosen2 is paste_act2:
                    self.paste(at_model=(mx, my))
                elif chosen2 is copy_act2:
                    self.copy_selection()
                elif chosen2 is cut_act2:
                    self.cut_selection()
                elif chosen2 in image_acts:
                    image_acts[chosen2]()
                elif chosen2 is edit_act:
                    self._edit_annotation_text(it)
                elif chosen2 is prop_act:
                    # Raises the Inspector the same way the element
                    # menu's "Properties" does; the status line says
                    # where it went, so the press is never silent.
                    _view_status(self, "Opening Colours & Font for this "
                                 "annotation in the Inspector")
                    self.properties_requested.emit()
                elif chosen2 is dup_act:
                    self._duplicate_selected_annotations()
                elif chosen2 is set_def_act:
                    self.set_annotation_style_default(kind, cast(Any, it).props)
                elif chosen2 is clear_def_act:
                    self.clear_annotation_style_default(kind)
                elif chosen2 is del_act:
                    self.delete_selected()
                else:
                    for key, act in order_acts.items():
                        if chosen2 is act:
                            self.set_annotation_order(key)
                            break
                event.accept()
                return
        """Right-click an element -> Delete (selection-aware: right-
        clicking a selected item keeps the whole multi-selection)."""
        clicked = None
        for it in self._scene.items(scene_pos):
            if isinstance(it, (_BlockItem, _NodeItem, _EventItem, _LinkItem)):
                clicked = it
                break
        if clicked is None:
            # Empty canvas: there was previously NO menu at all here, so
            # right-click paste was impossible and there was nowhere to
            # reach Select All or the Snap toggle from the mouse.
            self._show_background_context_menu(event, scene_pos)
            return
        if not clicked.isSelected():
            self._scene.clearSelection()
            clicked.setSelected(True)
        menu = QMenu(self)
        kind = ("Link" if isinstance(clicked, _LinkItem)
                else "Event" if isinstance(clicked, _EventItem)
                else "Node" if isinstance(clicked, _NodeItem) else "Block")
        n_sel = len(self._scene.selectedItems())
        n_annos = len(self._selected_annotation_ids())
        mx, my = self.scene_to_model(scene_pos)
        routing_act = None
        if isinstance(clicked, _LinkItem):
            # Link items created by the loader always carry a real id, but
            # a preview/partially built item may carry None; offering the
            # action there would only fail after the user chose it.
            if isinstance(getattr(clicked, "_link_num", None), int):
                routing_act = menu.addAction("Add routing point here…")
                menu.addSeparator()
        # Cut/Copy/Paste in the conventional order, with "Paste Here"
        # last of the three and renamed: it drops the copy on THIS exact
        # spot, which is why the old first-positioned "Paste here" read
        # as "paste on top of the thing I clicked".
        copy_act = menu.addAction("Copy")
        copy_act.setEnabled(n_sel > 0 or n_annos > 0)
        cut_act = menu.addAction(tr("Cut", "Command"))
        cut_act.setEnabled(n_sel > 0 or n_annos > 0)
        paste_act = menu.addAction("Paste Here (at pointer)")
        paste_act.setEnabled(self.can_paste())
        dup_menu = menu.addMenu("Duplicate")
        dup_act = dup_menu.addAction("Duplicate")
        # Duplicate/Array only act on model elements; a selection of just
        # annotations would otherwise leave an enabled item that does nothing.
        can_dup = self.selected_element_count() > 0
        dup_act.setEnabled(can_dup)
        par_act = dup_menu.addAction("Duplicate in Parallel…")
        par_act.setEnabled(kind == "Block" and can_dup and n_sel == 1)
        arr_act = dup_menu.addAction("Array…")
        arr_act.setEnabled(can_dup)
        # Paste Special: the dialog, and the three quick ones that need
        # no questions (tags, comment, failure and repair data).
        special_menu = menu.addMenu("Paste Special")
        has_special = n_sel > 0 and self.special_context() is not None
        special_act = special_menu.addAction("Paste Special…")
        tags_paste_act = special_menu.addAction("Paste Tags (add)")
        comment_paste_act = special_menu.addAction("Paste Comment")
        data_act = special_menu.addAction("Paste Failure and Repair")
        for act in (special_act, tags_paste_act, comment_paste_act, data_act):
            act.setEnabled(has_special)
        # Comment -> annotation: offered for the element actually
        # right-clicked (even in a multi-selection), enabled only when it
        # has a comment to convert. Links have no Inspector comment box.
        comment_act = None
        comment_oid = None
        if kind != "Link":
            etype = kind.lower()
            comment_oid = (getattr(clicked, "_block_id", None)
                           if kind == "Block"
                           else getattr(clicked, "_node_id", None)
                           if kind == "Node"
                           else getattr(clicked, "_event_id", None))
            if comment_oid is not None:
                comment_act = menu.addAction(
                    "Convert comment to annotation")
                comment_act.setEnabled(self.has_convertible_comment(
                    etype, int(comment_oid)))
        out_act = None
        if self._current_parent != 0 and n_sel > 0:
            menu.addSeparator()
            out_act = menu.addAction("Move to parent level")
        self._hier_move_submenu(menu)
        if kind in ("Block", "Event"):
            from raptor.gui.ui.diagram_out_of_service import add_submenu, selected_targets
            add_submenu(self, menu, selected_targets(self))
        menu.addSeparator()
        remove_links_act = None
        if kind != "Link":
            label_rl = ("Remove Links from selected"
                       if n_sel > 1 else "Remove Links")
            remove_links_act = menu.addAction(label_rl)
        # The z-order moves only exist when an annotation is in the
        # selection -- a right-click on a lone block cannot send it
        # anywhere, and four permanently dead items are worse than none.
        order_acts = self._add_order_actions(menu) if n_annos else {}
        # Selection-aware, and counting the ANNOTATIONS too: the delete
        # now takes them along (see `delete_selected`), so a label that
        # read "Delete 1 selected" for a block-plus-note selection was
        # wrong twice over.
        n_total = self._n_deletable_selected()
        if n_total > 1:
            label = f"Delete {n_total} selected"
        elif n_annos:
            label = "Delete annotation"
        else:
            label = f"Delete {kind}"
        del_action = menu.addAction(label)
        # Properties -- only for a single Block/Node/Event: a Link has no
        # Inspector view of its own, and "properties of N selected" is
        # ambiguous. The item is already the sole selection by this point
        # (`clicked.setSelected(True)` above), which already populated
        # the Inspector's content -- `properties_requested` only needs to
        # make MainWindow actually show/raise the dock itself.
        props_action = None
        tags_action = None
        if kind != "Link":
            menu.addSeparator()
            tags_action = menu.addAction("Tags…")
            tags_action.setToolTip(
                "Tag this element")
        else:
            menu.addSeparator()
        bp_kind = {"Block": "block", "Node": "node",
                   "Event": "event", "Link": "link"}.get(kind, "")
        bp_id = int(
            getattr(clicked, "_block_id", 0)
            or getattr(clicked, "_node_id", 0)
            or getattr(clicked, "_event_id", 0)
            or getattr(clicked, "_link_num", 0) or 0)
        _add_breakpoints_submenu(self, menu, bp_kind, bp_id)
        if _properties_offered(kind, n_sel):
            menu.addSeparator()
            props_action = menu.addAction("Properties")
        # "Focus on Dependency": the only way to jump to a dependency
        # badge's target; only offered for a single Block/Node that
        # carries a badge naming another element: a dependency on its own
        # node or the whole system has nowhere to go.
        dep_action = None
        badge = getattr(clicked, "_dep_badge", None) or {}
        if _dep_focus_offered(n_sel, bool(
                badge.get("target_kind") and badge.get("target_name"))):
            menu.addSeparator()
            dep_action = menu.addAction("Focus on Dependency")
        chosen = self._exec_menu(menu, event)
        if chosen is None:
            # Dismissed. Several optional actions below are None when not
            # offered, so an unguarded `chosen is action` chain would run
            # one of them (`None is None`) just because the user clicked
            # away.
            return
        if routing_act is not None and chosen is routing_act:
            if self.insert_routing_node(
                    int(cast(Any, getattr(clicked, "_link_num", 0))), mx, my) is None:
                _view_status(self, "Cannot add a routing point on that link")
            else:
                _view_status(self, "Routing point added")
        elif chosen is paste_act:
            self.paste(at_model=(mx, my))
        elif chosen is dup_act:
            self.duplicate_selection()
        elif chosen is par_act:
            # the ribbon's form: k starts at a reused join's own k (or 1)
            # and says what the choice means
            self.duplicate_parallel_form(self)
        elif chosen is arr_act:
            from PySide6.QtWidgets import QInputDialog
            copies, ok = QInputDialog.getInt(self, "Array", "Copies:", 3, 1,
                                            200)
            direction = "right"
            if ok:
                direction, ok = QInputDialog.getItem(
                    self, "Array", "Direction:", ["right", "down"], 0, False)
            spacing = 1
            if ok:
                spacing, ok = QInputDialog.getInt(
                    self, "Array", "Spacing:", 1, 1, 20)
            if ok:
                self.array_selection(copies, direction, spacing)
        elif chosen is data_act:
            self.paste_data(("Failure", "Repair"))
        elif chosen is tags_paste_act:
            self.paste_data(("Tags",))
        elif chosen is comment_paste_act:
            self.paste_data(("Comment",))
        elif chosen is special_act:
            handler = getattr(self.window(), "_edit_paste_data", None)
            if handler is not None:
                handler()
        elif comment_act is not None and comment_oid is not None \
                and chosen is comment_act:
            self.comment_to_annotation(kind.lower(), int(comment_oid))
        elif chosen is out_act:
            self._move_selection_to_parent()
        elif chosen is copy_act:
            self.copy_selection()
        elif chosen is cut_act:
            self.cut_selection()
        elif chosen is remove_links_act:
            self.remove_links_selected()
        elif chosen is del_action:
            self.delete_selected()
        elif chosen is props_action:
            self.properties_requested.emit()
        elif tags_action is not None and chosen is tags_action:
            self.tags_requested.emit()
        elif chosen is dep_action:
            self._on_dep_click(clicked)
        else:
            for key, act in order_acts.items():
                if chosen is act:
                    self.set_annotation_order(key)
                    break
