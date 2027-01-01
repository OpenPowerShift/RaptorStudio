"""Mouse, wheel and keyboard input for the canvas."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from shiboken6 import isValid
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsRectItem,
)

from raptor.gui import text_editing
from raptor.gui.resources.design_tokens import COLOUR
from raptor.gui.ui.diagram_annotations import (
    _ANNO_TEXT_KINDS,
    _AnnoText,
    _AnnotationBase,
    _ShapeTextEditor,
    _shift_annotation,
)
from raptor.gui.ui.diagram_item_core import LOCKED_HINT
from raptor.gui.ui.diagram_items import (
    _CLICK_DRAG_DEADZONE_PX,
    _NUDGE_DIRS,
    _BlockItem,
    _EventItem,
    _GridBackground,
    _HierItem,
    _LinkItem,
    _NodeItem,
    _RouteGripItem,
    _view_status,
)
from raptor.gui.ui.qtcompat import req

if TYPE_CHECKING:
    from PySide6.QtWidgets import QGraphicsView as _Base
else:
    _Base = object


class InputMixin(_Base):
    """Mouse, wheel and keyboard input for the canvas."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy).
        _anno_items: Any
        _band_anchor: Any
        _drag_armed: Any
        _drag_last_delta: Any
        _drag_primary: Any
        _drag_primary_start: Any
        _drag_start: Any
        _fine_drag: Any
        _grip_press: Any
        _inspected: Any
        _locked_hinted: Any
        _locked_press: Any
        _pan_anchor: Any
        _press_positions: Any
        _press_viewport_pos: Any
        _anchor_pick_for: Any
        _scene: Any
        _arrow_from: Any
        _arrow_ghost: Any
        _block_items: Any
        _connect_ghost: Any
        _delete_armed: Any
        _event_items: Any
        _fev_armed_mode: Any
        _fev_view_open: Any
        _hier_items: Any
        _node_items: Any
        _shape_anno_from: Any
        _shape_anno_ghost: Any
        _snap_state: Any
        _selection_order: list[int]
        _stack: Any
        fev_target_clicked: Any
        structural_about_to_change: Any

        @property
        def positions_locked(self) -> bool: ...
        @property
        def tool_mode(self) -> str: ...
        @tool_mode.setter
        def tool_mode(self, value: str) -> None: ...

        def _apply_tool_cursor(self) -> Any: ...
        def _anno_state(self, aid: int) -> dict | None: ...
        def _drop_target_hier(self, moves: Any) -> int | None: ...
        def _fine_snap(self, fine: bool) -> Any: ...
        def _suppress_key_tips(self) -> None: ...
        def route_grip_by_entry(self, entry_id: int) -> Any: ...
        def cancel_anchor_pick(self, message: Any = ...) -> Any: ...
        def clear_highlight(self) -> bool: ...
        def cancel_dependency_pick(self, message: Any = ...) -> Any: ...
        def _clear_link_insert_hover(self) -> Any: ...
        def copy_selection(self) -> Any: ...
        def cut_selection(self) -> Any: ...
        def delete_selected(self) -> Any: ...
        def _detach_if_moved_alone(self, old_state: Any, new_state: Any, moved: Any) -> Any: ...
        def _drop_arrow_ghost(self) -> Any: ...
        def _drop_shape_ghost(self) -> Any: ...
        def _edit_annotation_text(self, item: Any) -> Any: ...
        def _element_at(self, scene_pos: Any) -> Any: ...
        def enter_level(self, hier_id: Any) -> Any: ...
        def follow_anchors(self, moved: Any = ...) -> Any: ...
        def go_up(self, from_level: Any = ...) -> Any: ...
        def _handle_anchor_pick(self, scene_pos: Any) -> Any: ...
        def _handle_dependency_pick(self, scene_pos: Any) -> Any: ...
        def _handle_tool_click(self, scene_pos: Any) -> Any: ...
        def _begin_following(self, moved: Any) -> Any: ...
        def _follow_drag(self) -> Any: ...
        def _insert_tool_info(self) -> Any: ...
        def nudge_selection(self, dxs: Any, dys: Any, *, fine: Any = ..., off_grid: Any = ...) -> Any: ...
        def paste(self, at_model: Any = ..., offset: Any = ..., buffer: Any = ...) -> Any: ...
        def _push_move_commands(self, moves: Any, anno_edits: Any, grip_moves: Any = ..., label: Any = ...) -> Any: ...
        def _reparent_into(self, hid: Any, moves: Any) -> Any: ...
        def set_delete_armed(self, armed: Any) -> Any: ...
        def set_fev_armed(self, mode: Any) -> Any: ...
        def _show_context_menu(self, event: Any, *, item: Any = ...) -> None: ...
        def _end_following(self) -> Any: ...
        def show_quick_add(self, at_scene: Any = ...) -> Any: ...
        def _update_link_insert_hover(self, event: Any) -> Any: ...
        def _update_drag_connect_hover(self, scene_pos: Any) -> None: ...
        def _drop_connect(self, scene_pos: Any, push_move: Any,
                          drag_start: Any) -> bool: ...
        def zoom_by(self, factor: Any) -> Any: ...

    def wheelEvent(self, event):
        # Plain wheel = zoom in/out toward the cursor; middle-button drag
        # pans; left-drag rubber-band selects.
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.zoom_by(factor)

    def leaveEvent(self, event):
        self._clear_link_insert_hover()
        super().leaveEvent(event)

    # Middle-click-drag panning: the rubber-band drag mode owns the left
    # button (multi-select) and Ctrl+wheel owns zoom, so the middle button
    # is free for grab-and-pan -- the standard CAD-tool convention.
    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            scene_pos = self.mapToScene(event.position().toPoint())
            for it in self._scene.items(scene_pos):
                if isinstance(it, _HierItem):
                    self.enter_level(it._hier_id)
                    event.accept()
                    return
                if isinstance(it, _NodeItem) and it._node_type in (4, 5):
                    # Double-clicking an In or Out marker ascends
                    self.go_up()
                    event.accept()
                    return
        super().mouseDoubleClickEvent(event)

    def _connect_source_item(self):
        kind, oid = self._connect_from or ("", 0)
        return {"Block": self._block_items, "Node": self._node_items,
                "Event": self._event_items,
                "Hier": getattr(self, "_hier_items", {})}.get(
                    kind, {}).get(oid)

    def _drop_connect_ghost(self):
        if self._connect_ghost is not None:
            self._scene.removeItem(self._connect_ghost)
            self._connect_ghost = None

    def mousePressEvent(self, event):
        self._fine_drag = bool(
            event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if self._fine_drag:
            # Alt+drag is a fine move, not the start of a key-tip chord.
            self._suppress_key_tips()
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_anchor = event.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if self._anchor_pick_for is not None:
            # Pick-anchor mode owns the next click: choose the target
            # rather than selecting, dragging or placing anything.
            if event.button() == Qt.MouseButton.RightButton:
                self.cancel_anchor_pick("Anchoring cancelled")
                event.accept()
                return
            if event.button() == Qt.MouseButton.LeftButton:
                self._handle_anchor_pick(
                    self.mapToScene(event.position().toPoint()))
                event.accept()
                return
        if getattr(self, "_dependency_pick_for", None) is not None:
            # The Dependency tab asked for a master block: this click
            # chooses it instead of selecting or dragging anything.
            if event.button() == Qt.MouseButton.RightButton:
                self.cancel_dependency_pick("Dependency pick cancelled")
                event.accept()
                return
            if event.button() == Qt.MouseButton.LeftButton:
                self._handle_dependency_pick(
                    self.mapToScene(event.position().toPoint()))
                event.accept()
                return
        if event.button() == Qt.MouseButton.RightButton:
            # A tool in the middle of placing owns the right-click: it
            # cancels that placement and does NOT also open the context
            # menu. This covers Connect (even over a valid target -- a
            # right-click is a cancel, not a second way to complete the
            # link) and every Add tool.
            placing_tools = ("connect", "add_block", "add_node",
                             "add_event", "add_hierarchy")
            if self.tool_mode in placing_tools:
                self._drop_connect_ghost()
                self._connect_from = None
                kind = {
                    "connect": "Connect",
                    "add_block": "Block",
                    "add_node": "Node",
                    "add_event": "Event",
                    "add_hierarchy": "Hierarchy",
                }[self.tool_mode]
                self.tool_mode = "select"
                _view_status(self, f"{kind} placement cancelled")
                event.accept()
                return
            if self.tool_mode != "select" or \
                    getattr(self, "_delete_armed", False):
                # An in-progress GESTURE owns the right-click: it
                # cancels, and the context menu does not ALSO open. The
                # old code cleared the ghost and the armed point and
                # then carried on to `_show_context_menu`, so
                # right-clicking halfway through an arrow or a rectangle
                # both threw the gesture away and popped a menu over the
                # canvas the user was still working on.
                placing = (self._arrow_from is not None
                           or self._shape_anno_from is not None)
                armed_kind = ""
                if self._arrow_from is not None:
                    armed_kind = "Arrow"
                elif self._shape_anno_from is not None:
                    armed_kind = self.tool_mode[5:].capitalize()
                self.tool_mode = "select"
                self.set_delete_armed(False)
                # Right-click also cancels an in-progress arrow
                # placement (armed tail + ghost), same as Escape --
                # without this, tool_mode switching to "select" alone
                # leaves a stale _arrow_from/ghost behind (the setter
                # doesn't clear either), which would silently reuse a
                # long-stale tail position if the tool were re-armed.
                self._drop_arrow_ghost()
                self._arrow_from = None
                # ...and an in-progress rect/ellipse placement, same idea.
                self._drop_shape_ghost()
                self._shape_anno_from = None
                if placing:
                    _view_status(self,
                                 f"{armed_kind} placement cancelled")
                    event.accept()
                    return
            self._show_context_menu(event)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pressed = self.itemAt(event.position().toPoint())
            if pressed is None or isinstance(pressed, _GridBackground):
                # Empty canvas. With nothing selected there is no change of
                # selection to end the highlight.
                self.clear_highlight()
        if (event.button() == Qt.MouseButton.LeftButton and self._delete_armed):
            item = self._element_at(self.mapToScene(
                event.position().toPoint()))
            if item is not None and not item.isSelected():
                item.setSelected(True)
            self.delete_selected()
            event.accept()
            return
        if (event.button() == Qt.MouseButton.LeftButton
                and getattr(self, "_fev_armed_mode", None) is not None):
            item = self._element_at(self.mapToScene(
                event.position().toPoint()))
            mode = self._fev_armed_mode
            if isinstance(item, _BlockItem):
                self.fev_target_clicked.emit(item._block_id, mode)
            elif isinstance(item, _EventItem) and mode == "click":
                self.fev_target_clicked.emit(item._event_id, "event")
            elif mode != "click":
                _view_status(self, "Failure Effects only targets blocks "
                             "— click a block")
            if mode == "click" and item is None:
                super().mousePressEvent(event)       # rubber band, pan
                return
            event.accept()
            return
        if (event.button() == Qt.MouseButton.LeftButton
                and self.tool_mode in ("add_block", "add_node", "add_event",
                                       "add_hierarchy", "connect",
                                       "anno_text", "anno_rect",
                                       "anno_ellipse", "anno_arrow")):
            # QPointF has no mapToScene overload (only QPoint).
            self._handle_tool_click(self.mapToScene(event.position().toPoint()))
            if self.tool_mode == "connect":
                self._drop_connect_ghost()
            if self.tool_mode == "anno_arrow":
                self._drop_arrow_ghost()
            if self.tool_mode in ("anno_rect", "anno_ellipse"):
                self._drop_shape_ghost()
            event.accept()
            return
        if (event.button() == Qt.MouseButton.LeftButton
                and self.tool_mode == "select"):
            # Shift+click adds to the selection, like Ctrl+click. Qt's
            # item views give Shift a range meaning, but a free-form
            # canvas has no range, so both modifiers mean "keep what is
            # selected and add this". Handle it before super(): Qt's own
            # press would otherwise replace the selection (it only reads
            # Ctrl). An empty spot falls through to the band, which
            # already treats both modifiers as additive.
            if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                    and not event.modifiers()
                    & Qt.KeyboardModifier.ControlModifier):
                hit = self._element_at(
                    self.mapToScene(event.position().toPoint()))
                if hit is not None:
                    hit.setSelected(True)
                    self.setFocus()
                    event.accept()
                    return
            # Capture pre-drag positions of the current selection (after
            # super() updates selection) so mouseReleaseEvent can push a
            # single MoveCmd for the whole gesture.
            super().mousePressEvent(event)
            self._drag_start = []
            self._press_viewport_pos = event.position()
            self._drag_armed = False
            iid: Any
            it: Any
            for iid, it in self._block_items.items():
                if it.isSelected():
                    p = it.scenePos()
                    self._drag_start.append(("block", iid, (p.x(), p.y())))
            for iid, it in self._node_items.items():
                if it.isSelected():
                    p = it.scenePos()
                    self._drag_start.append(("node", iid, (p.x(), p.y())))
            for iid, it in self._event_items.items():
                if it.isSelected():
                    p = it.scenePos()
                    self._drag_start.append(("event", iid, (p.x(), p.y())))
            # Hierarchy ovals drag like everything else (ItemIsMovable) --
            # capturing them here makes the release push one MoveCmd for
            # the whole gesture, same as blocks/nodes/events.
            for iid, it in self._hier_items.items():
                if it.isSelected():
                    p = it.scenePos()
                    self._drag_start.append(("hier", iid, (p.x(), p.y())))
            # Annotations drag/resize like everything else; capture their
            # full pre-gesture state so the release can push an undoable
            # AnnoEditCmd. Includes the annotation under the press even
            # if Qt's own selection handling hasn't marked it selected
            # yet.
            for aid, it in getattr(self, "_anno_items", {}).items():
                if it.isSelected():
                    state = self._anno_state(aid)
                    if state is not None:
                        self._drag_start.append(("anno", aid, state))
            hit = self.itemAt(event.position().toPoint())
            self._grip_press = ({hit._entry_id: (hit.pos().x(), hit.pos().y())}
                                if isinstance(hit, _RouteGripItem) else {})
            primary = self._element_at(
                self.mapToScene(event.position().toPoint()))
            if primary is None and isinstance(hit, _AnnotationBase):
                primary = hit
            if (primary is not None and primary.isSelected()
                    and primary.flags()
                    & QGraphicsItem.GraphicsItemFlag.ItemIsMovable):
                self._drag_primary = primary
                self._drag_primary_start = primary.scenePos()
                self._drag_last_delta = (0.0, 0.0)
            else:
                self._drag_primary = None
                self._drag_primary_start = None
            # Arm the direction-aware band only when the press did NOT
            # land on something movable -- otherwise Qt is starting an
            # item move, not a rubber band, and `_band_anchor` must
            # stay None so `_apply_band_selection` stays out of it.
            # Pressing a link or the grid background counts as empty
            # canvas (neither is movable), matching what Qt itself
            # treats as a band drag.
            # Judge the ELEMENT, not the part pressed: a block's name is a
            # child text item that is not movable itself. Taking it for
            # empty canvas armed the band under an item drag, so every
            # element the dragged one passed over was selected and dragged
            # along (outside the gesture's undo record).
            # The nearest movable item at or above the one pressed: a
            # block's label is a child of the (movable) block, and a routing
            # point on a link is movable itself though its parent link is
            # not. Taking the top-level item made a grip drag arm the band,
            # which selected whatever the grip passed over, and Qt then
            # dragged those along with it.
            owner = hit
            while (owner is not None and not owner.flags()
                   & QGraphicsItem.GraphicsItemFlag.ItemIsMovable):
                owner = owner.parentItem()
            if owner is None and hit is not None:
                owner = hit.topLevelItem()
            self._band_anchor = (
                None if (owner is not None
                         and owner.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
                else event.position())
            # Lock Positions: the press selected what it landed on; the
            # moves that would drag it (or a grip, a handle) are dropped.
            self._locked_press = (self.positions_locked
                                  and self._band_anchor is None)
            # Where every element was at the press: whatever the gesture
            # moves, the release records it for undo.
            self._press_positions = {
                (kind, oid): (it.scenePos().x(), it.scenePos().y())
                for kind, table in self._element_tables()
                for oid, it in table.items()}
            hit_aid = getattr(hit, "_anno_id", None)
            if hit_aid is not None and not any(
                    k == "anno" and o == hit_aid
                    for k, o, _s in self._drag_start):
                state = self._anno_state(hit_aid)
                if state is not None:
                    self._drag_start.append(("anno", hit_aid, state))
            # Notes and pictures anchored to what is dragged go with it.
            moved = {("annotation" if k == "anno" else k, o)
                     for k, o, _s in self._drag_start}
            if moved:
                self._begin_following(moved)
            return

    # -------------------------------------------------- align/distribute
    def _selected_items(self):
        """All selected movable items (blocks, nodes, events, ovals,
        annotations) in selection order."""
        sel = [it for it in self._scene.selectedItems()
               if it.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable]
        rank = {key: n for n, key in enumerate(self._selection_order)}
        return sorted(sel, key=lambda it: rank.get(id(it), len(rank)))

    @staticmethod
    def _move_by(item, dx, dy):
        item.setPos(item.pos() + QPointF(dx, dy))

    def _element_tables(self):
        """(kind, id -> canvas item) for every movable element kind."""
        return (("block", self._block_items), ("node", self._node_items),
                ("event", self._event_items),
                ("hier", getattr(self, "_hier_items", {})))

    def _move_group_with_primary(self) -> None:
        """Carry every other selected item by the primary item's drag delta.

        Qt's own item drag moves only the item under the cursor. A
        multi-selection should move as one block, so the remaining
        selected elements follow the primary's snapped delta; annotations
        use `_shift_annotation` because an arrow has two endpoints.
        """
        primary = self._drag_primary
        start = self._drag_primary_start
        if primary is None or start is None or len(self._drag_start) < 2:
            return
        if not isValid(primary) or not primary.isSelected():
            return
        now = primary.scenePos()
        delta = (now.x() - start.x(), now.y() - start.y())
        ldx = delta[0] - self._drag_last_delta[0]
        ldy = delta[1] - self._drag_last_delta[1]
        if abs(ldx) < 1e-9 and abs(ldy) < 1e-9:
            return
        self._drag_last_delta = delta
        saved = (self._snap_state["x"], self._snap_state["y"])
        # The primary already snapped. Re-snapping each follower on its own
        # would change their offsets, so apply the same unsnapped delta.
        self._snap_state["x"] = self._snap_state["y"] = 0.0
        try:
            tables = {
                "block": self._block_items,
                "node": self._node_items,
                "event": self._event_items,
                "hier": getattr(self, "_hier_items", {}),
                "anno": getattr(self, "_anno_items", {}),
            }
            for kind, oid, _start in self._drag_start:
                item = tables.get(kind, {}).get(oid)
                if item is None or item is primary or not isValid(item):
                    continue
                if kind == "anno":
                    _shift_annotation(item, ldx, ldy)
                else:
                    item.setPos(item.pos() + QPointF(ldx, ldy))
        finally:
            self._snap_state["x"], self._snap_state["y"] = saved

    def _editing_annotation(self):
        item = self._scene.focusItem()
        if isinstance(item, _ShapeTextEditor) and \
                item.textInteractionFlags() & Qt.TextInteractionFlag.TextEditorInteraction:
            return item
        if isinstance(item, _AnnoText) and \
                item.textInteractionFlags() & Qt.TextInteractionFlag.TextEditorInteraction:
            return item
        return None

    def has_armed(self) -> bool:
        """Something on the canvas that Esc cancels."""
        return (self._editing_annotation() is not None
                or self.tool_mode != "select"
                or getattr(self, "_delete_armed", False)
                or getattr(self, "_anchor_pick_for", None) is not None
                or getattr(self, "_dependency_pick_for", None) is not None
                or getattr(self, "_fev_armed_mode", None) in ("fail", "repair")
                or getattr(self, "_connect_from", None) is not None)

    def cancel_armed(self) -> None:
        """Esc on the canvas: drop the armed tool, delete mode, a Failure
        Effects fail/repair target, and any half-placed link, arrow or
        shape. The window's Esc calls this directly -- forwarding a key
        press to the canvas never arrived (Qt matches the window's own Esc
        shortcut on the forwarded event first)."""
        editing = self._editing_annotation()
        if editing is not None:
            editing.clearFocus()          # ends the edit (focusOutEvent)
        if getattr(self, "_delete_armed", False):
            self.set_delete_armed(False)
        if getattr(self, "_fev_armed_mode", None) in ("fail", "repair"):
            self.set_fev_armed("click" if self._fev_view_open else None)
        self.cancel_anchor_pick("Anchoring cancelled")
        self.cancel_dependency_pick("Dependency pick cancelled")
        # A drag interrupted by Esc must not leave its following notes
        # drawn away from where the model has them.
        self._end_following()
        if self.tool_mode != "select":
            self.tool_mode = "select"
        self._drop_connect_ghost()
        self._connect_from = None
        self._drop_arrow_ghost()
        self._arrow_from = None
        self._drop_shape_ghost()
        self._shape_anno_from = None

    def keyPressEvent(self, event):
        # A shape caption's in-place editor owns every key: Delete must
        # delete a character, not the shape, and Esc commits the caption.
        editing = self._scene.focusItem()
        if isinstance(editing, _ShapeTextEditor) and \
                editing.textInteractionFlags() & Qt.TextInteractionFlag.TextEditorInteraction:
            super().keyPressEvent(event)
            return
        # A text annotation being edited owns Backspace/Delete.
        focus = QApplication.focusWidget()
        if isinstance(focus, _AnnoText) and \
                focus.textInteractionFlags() & Qt.TextEditorInteraction:
            super().keyPressEvent(event)
            return
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Slash) and \
                not (event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                          | Qt.KeyboardModifier.AltModifier
                                          | Qt.KeyboardModifier.ShiftModifier)):
            self.show_quick_add()
            event.accept()
            return
        if event.key() == Qt.Key.Key_F2:
            # Explicit text-edit entry, matching every other text control
            # in the app. Only a single text-bearing annotation has an
            # unambiguous F2 target.
            notes = [it for it in self._scene.selectedItems()
                     if getattr(it, "kind", None) in _ANNO_TEXT_KINDS]
            if len(notes) == 1:
                self._edit_annotation_text(notes[0])
                event.accept()
                return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if not self._scene.selectedItems() and \
                    not getattr(self, "_delete_armed", False):
                # Del with nothing selected arms click-to-delete.
                self.set_delete_armed(True)
                _view_status(self, "Delete mode: click elements to "
                             "remove them; right-click or Esc to exit")
            else:
                self.delete_selected()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_armed()
            self.clear_highlight()
            event.accept()
            return
        # Arrow-key nudge: move the current selection without a mouse
        # drag. Plain arrow = one grid step (stays on the grid the rest
        # of the diagram sits on); Shift+arrow = 1px, bypassing snap
        # entirely; Alt+arrow = step/10. Same (kind, id, old, new) shape
        # mouse-drag release uses, so this is undoable exactly like a
        # drag (MoveCmd).
        if event.key() in _NUDGE_DIRS:
            if event.modifiers() & Qt.KeyboardModifier.AltModifier:
                # Every Alt+arrow chord, with or without a selection, is a
                # canvas gesture: never let a later Alt release pop the
                # ribbon key tips.
                self._suppress_key_tips()
            dxs, dys = _NUDGE_DIRS[event.key()]
            off_grid = bool(event.modifiers()
                            & Qt.KeyboardModifier.ShiftModifier)
            fine = bool(event.modifiers()
                        & Qt.KeyboardModifier.AltModifier) and not off_grid
            if self.nudge_selection(dxs, dys, fine=fine, off_grid=off_grid):
                event.accept()
                return
            if (event.key() == Qt.Key.Key_Up
                    and event.modifiers()
                    & Qt.KeyboardModifier.AltModifier):
                # The Alt+Up command normally handles this before the key
                # reaches the canvas; when the view itself receives the
                # chord (no QAction match), an empty selection still
                # means the original hierarchy-up fallback.
                self._suppress_key_tips()
                self.go_up()
                event.accept()
                return
        # Scoped clipboard shortcuts: only when the canvas has focus, so
        # text fields keep their own Ctrl+C/V semantics.
        mods = event.modifiers() & Qt.KeyboardModifier.ControlModifier
        if mods and self.hasFocus() and text_editing.active_editor() is None:
            if event.key() == Qt.Key.Key_C:
                self.copy_selection()
                event.accept()
                return
            if event.key() == Qt.Key.Key_X:
                self.cut_selection()
                event.accept()
                return
            if event.key() == Qt.Key.Key_V:
                self.paste()
                event.accept()
                return
        super().keyPressEvent(event)

    #: `(kind, id) -> str | None`; when set, the element under the cursor is described to
    #: `status_message_sink` (Raptor 7's `/dev` hover text).
    hover_inspector: Callable[..., str | None] | None = None
    #: Where the view sends a transient message (the window's status bar). Set by
    #: MainWindow; the mixins read it with `getattr(..., None)` so a bare view works.
    status_message_sink: Callable[[str], None] | None = None
    #: Host hook: a context manager that parks a running Continue worker
    #: while the canvas rebuilds a level (see `_set_level`).
    busy_hold: Callable[[], Any] | None = None

    def _inspect_under_cursor(self, event) -> None:
        item = self.itemAt(event.position().toPoint())
        while item is not None and item.parentItem() is not None:
            item = item.parentItem()
        key = None
        for attr, kind in (("_block_id", "block"), ("_node_id", "node"),
                           ("_event_id", "event"), ("_hier_id", "hier"),
                           ("_link_num", "link")):
            if item is not None and hasattr(item, attr):
                key = (kind, getattr(item, attr))
                break
        if key is None or key == getattr(self, "_inspected", None):
            self._inspected = key
            return
        self._inspected = key
        text = req(self.hover_inspector)(*key)
        sink: Any = getattr(self, "status_message_sink", None)
        if text and sink is not None:
            sink(text)

    def _breakpoint_drag_refs(self) -> list[dict]:
        selected_fn = getattr(self, "selected_elements", None)
        if selected_fn is None:
            return []
        blocks, nodes, events, hiers = selected_fn()
        payload = [{"kind": "block", "id": int(i)} for i in blocks]
        payload += [{"kind": "node", "id": int(i)} for i in nodes]
        payload += [{"kind": "event", "id": int(i)} for i in events]
        payload += [{"kind": "hier", "id": int(i)} for i in hiers]
        try:
            from raptor.gui.ui.diagram_link_items import _LinkItem
            for it in self._scene.selectedItems():
                if isinstance(it, _LinkItem):
                    payload.append({"kind": "link",
                                    "id": int(getattr(it, "_link_num", 0))})
        except Exception:
            pass
        return payload

    def mouseMoveEvent(self, event):
        if self.hover_inspector is not None:
            self._inspect_under_cursor(event)
        # Ctrl+Shift (Cmd+Shift on macOS) drag starts a breakpoint drag to
        # the Breakpoints dock; ordinary drags move elements as before.
        mods = event.modifiers()
        explicit = bool(mods & Qt.KeyboardModifier.ShiftModifier) and bool(
            mods & (Qt.KeyboardModifier.ControlModifier
                    | Qt.KeyboardModifier.MetaModifier))
        if (explicit and self.tool_mode == "select"
                and event.buttons() & Qt.MouseButton.LeftButton
                and not getattr(self, "_breakpoint_dragging", False)):
            refs = self._breakpoint_drag_refs()
            origin = getattr(self, "_press_viewport_pos", None)
            moved = ((event.position() - origin).manhattanLength()
                     if origin is not None else 999.0)
            from PySide6.QtWidgets import QApplication
            if refs and moved >= QApplication.startDragDistance():
                import json
                from PySide6.QtCore import QMimeData
                from PySide6.QtGui import QDrag
                mime = QMimeData()
                mime.setData("application/x-raptor-refs",
                             json.dumps(refs).encode("utf-8"))
                drag = QDrag(self)
                drag.setMimeData(mime)
                self._breakpoint_dragging = True
                try:
                    drag.exec(Qt.DropAction.CopyAction)
                finally:
                    self._breakpoint_dragging = False
                event.accept()
                return
        if (getattr(self, "_locked_press", False)
                and event.buttons() & Qt.MouseButton.LeftButton):
            if not getattr(self, "_locked_hinted", False):
                self._locked_hinted = True
                _view_status(self, LOCKED_HINT)
            event.accept()
            return
        if event.buttons() & Qt.MouseButton.MiddleButton:
            if self._pan_anchor is None:
                # The press never reached us (a save's InputLock swallows
                # presses but lets moves through): start the pan here
                # rather than subtract None.
                self._pan_anchor = event.position()
                event.accept()
                return
            delta = event.position() - self._pan_anchor
            self._pan_anchor = event.position()
            self.horizontalScrollBar().setValue(
                self.horizontalScrollBar().value() - round(delta.x()))
            self.verticalScrollBar().setValue(
                self.verticalScrollBar().value() - round(delta.y()))
            event.accept()
            return
        if self._insert_tool_info() is not None:
            self._update_link_insert_hover(event)
        # Connect rubber-band: while a source is armed, draw a line from
        # it to the cursor.
        if self.tool_mode == "connect" and self._connect_from is not None:
            src_item = self._connect_source_item()
            if src_item is not None:
                cur = self.mapToScene(event.position().toPoint())
                # True centre, not sceneBoundingRect().center() -- see
                # _LinkItem._anchor_geom's own docstring for why that's
                # skewed off-centre for a node.
                fr = _LinkItem._anchor_geom(src_item)[1]
                if self._connect_ghost is None:
                    from PySide6.QtGui import QPen as _QPen
                    self._connect_ghost = QGraphicsLineItem()
                    self._connect_ghost.setPen(_QPen(
                        QColor(COLOUR["accent"]), 2, Qt.PenStyle.DashLine))
                    self._connect_ghost.setZValue(15)
                    self._scene.addItem(self._connect_ghost)
                self._connect_ghost.setLine(fr.x(), fr.y(), cur.x(),
                                            cur.y())
        # Arrow rubber-band: same preview pattern as Connect, while the
        # tail is armed and waiting for the head click.
        if self.tool_mode == "anno_arrow" and self._arrow_from is not None:
            cur = self.mapToScene(event.position().toPoint())
            if self._arrow_ghost is None:
                from PySide6.QtGui import QPen as _QPen
                self._arrow_ghost = QGraphicsLineItem()
                self._arrow_ghost.setPen(_QPen(
                    QColor(COLOUR["accent"]), 2, Qt.PenStyle.DashLine))
                self._arrow_ghost.setZValue(15)
                self._scene.addItem(self._arrow_ghost)
            self._arrow_ghost.setLine(self._arrow_from.x(),
                                      self._arrow_from.y(),
                                      cur.x(), cur.y())
        # Rect/ellipse rubber-band: same preview pattern as the arrow
        # tool above, while the first corner is armed.
        if self.tool_mode in ("anno_rect", "anno_ellipse") \
                and self._shape_anno_from is not None:
            cur = self.mapToScene(event.position().toPoint())
            fr = self._shape_anno_from
            x0, y0 = min(fr.x(), cur.x()), min(fr.y(), cur.y())
            w, h = abs(cur.x() - fr.x()), abs(cur.y() - fr.y())
            if self._shape_anno_ghost is None:
                from PySide6.QtGui import QPen as _QPen
                cls = (QGraphicsRectItem if self.tool_mode == "anno_rect"
                      else QGraphicsEllipseItem)
                self._shape_anno_ghost = cls()
                self._shape_anno_ghost.setPen(_QPen(
                    QColor(COLOUR["accent"]), 2, Qt.PenStyle.DashLine))
                self._shape_anno_ghost.setBrush(Qt.BrushStyle.NoBrush)
                self._shape_anno_ghost.setZValue(15)
                self._scene.addItem(self._shape_anno_ghost)
            self._shape_anno_ghost.setRect(x0, y0, w, h)
        if (self.tool_mode == "select" and self._drag_start
                and event.buttons() & Qt.MouseButton.LeftButton
                and not self._drag_armed):
            # See `_CLICK_DRAG_DEADZONE_PX`'s own comment: swallow the
            # move entirely (don't forward to Qt's default handling at
            # all) until the pointer has travelled far enough from
            # press to count as a genuine drag -- a plain click/double-
            # click that only jitters a sub-pixel amount never reaches
            # any item's itemChange at all, so nothing snaps or moves.
            anchor = self._press_viewport_pos
            if anchor is not None and (event.position() - anchor
                    ).manhattanLength() < _CLICK_DRAG_DEADZONE_PX:
                event.accept()
                return
            self._drag_armed = True
        # Alt+drag is a fine move: Qt's own item drag calls setPos(), and
        # every itemChange re-snaps to `_snap_state`, so the snap step
        # itself has to be subdivided for the duration of the move. Alt
        # may be pressed AFTER the press: latch it so the release uses
        # the fine epsilon for the one-step move that follows.
        fine_now = self._fine_drag or bool(
            event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if fine_now:
            self._fine_drag = True
        with self._fine_snap(fine_now):
            super().mouseMoveEvent(event)
        if self._drag_primary is not None and self._drag_armed:
            self._move_group_with_primary()
        if self._drag_armed and event.buttons() & Qt.MouseButton.LeftButton:
            self._follow_drag()
        if (self.tool_mode == "select" and self._drag_armed
                and event.buttons() & Qt.MouseButton.LeftButton):
            # An unconnected element dragged over a link or a block shows
            # the Add tool's insert halo (#642).
            self._update_drag_connect_hover(
                self.mapToScene(event.position().toPoint()))
        # Direction-aware rubber band. Qt's built-in
        # `RubberBandDrag` crossed-selects in BOTH directions: dragging
        # a box around five blocks picked up anything it grazed, so it
        # was impossible to select exactly the group you could see.
        # Re-derive the selection from the same rect with a
        # direction-dependent mode AFTER super() has run (super sets the
        # band geometry and its own crossing selection; we only replace
        # the selection, so the band and item-drag behaviour are
        # untouched).
        if self._band_anchor is not None:
            self._apply_band_selection(event)

    def _band_mode(self, pos) -> Qt.ItemSelectionMode:
        """Enclosed-only for a top-left -> bottom-right drag, crossing
        for the other diagonal. Screen coords: y grows downward, so
        "top-left -> bottom-right" is both deltas non-negative."""
        anchor = self._band_anchor
        if anchor is None:
            return Qt.ItemSelectionMode.IntersectsItemShape
        if pos.x() >= anchor.x() and pos.y() >= anchor.y():
            return Qt.ItemSelectionMode.ContainsItemShape
        return Qt.ItemSelectionMode.IntersectsItemShape

    def _apply_band_selection(self, event) -> None:
        anchor = self._band_anchor
        if anchor is None:
            return
        rect = QRectF(anchor, event.position()).normalized()
        # `mapToScene` has no QPointF or QRectF overload (only QPoint,
        # QRect, QPolygon and QPainterPath); the path is the exact
        # rectangle, and maps all four corners through the view
        # transform as it must.
        band_path = QPainterPath()
        band_path.addRect(rect)
        # viewport -> scene. `mapToScene` has no QPointF/QRectF overload
        # and its QPoint/QRect ones are relative to the *view*, not the
        # viewport the event position is in; inverting the view
        # transform is the exact inverse of what the view itself uses
        # and carries no frame-offset guesswork.
        scene_path = self.viewportTransform().inverted()[0].map(band_path)
        mods = event.modifiers()
        # Ctrl toggles, Shift adds -- the same semantics Qt's own
        # rubber band offers via the selection model's flags.
        toggle = bool(mods & Qt.KeyboardModifier.ControlModifier)
        add = toggle or bool(mods & Qt.KeyboardModifier.ShiftModifier)
        if not add:
            for item in self._scene.selectedItems():
                item.setSelected(False)
        for item in self._scene.items(scene_path, self._band_mode(
                event.position())):
            # The shape query returns the elements' label child items
            # too; only the selectable element itself is a selection
            # target (and a block whose own shape is enclosed selects
            # regardless of its label, which is a sibling of nothing).
            if not item.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsSelectable:
                continue
            if toggle and item.isSelected():
                item.setSelected(False)
            else:
                item.setSelected(True)

    def mouseReleaseEvent(self, event):
        self._band_anchor = None
        self._locked_press = False
        self._locked_hinted = False
        fine_gesture = self._fine_drag or bool(
            event.modifiers() & Qt.KeyboardModifier.AltModifier)
        self._fine_drag = False
        # A minimum grid's tenth step can be well under half a scene unit
        # (e.g. snap 4 -> fine 0.4). The old 0.5 "did it move?" threshold
        # then discarded a legitimate one-step fine drag, so the gesture
        # showed on screen but produced no MoveCmd. Fine gestures accept
        # any real movement; ordinary drags keep the noise threshold.
        move_eps = 1e-6 if fine_gesture else 0.5
        if event.button() == Qt.MouseButton.MiddleButton:
            # Back to the armed tool's cursor, not a plain arrow: a pan
            # must not disarm the placement cursor.
            self._apply_tool_cursor()
            self._pan_anchor = None
            event.accept()
            return
        grip_moves = []
        if event.button() == Qt.MouseButton.LeftButton and self._grip_press:
            # A routing point was dragged: collect it here and let the
            # same gesture helper below fold it into a macro if anything
            # else moved too.
            pressed, self._grip_press = self._grip_press, {}
            for entry_id, old in pressed.items():
                grip = self.route_grip_by_entry(entry_id)
                if grip is None:
                    continue
                new = (grip.pos().x(), grip.pos().y())
                if (abs(new[0] - old[0]) > move_eps
                        or abs(new[1] - old[1]) > move_eps):
                    grip_moves.append((entry_id, old, new))
        if event.button() == Qt.MouseButton.LeftButton and self._drag_start:
            # A drag gesture just ended: one MoveCmd for every element
            # whose scene position actually changed.
            moves = []
            anno_edits = []
            for kind, oid, start in self._drag_start:
                if kind == "anno":
                    end = self._anno_state(oid)
                    if end is not None and end != start:
                        anno_edits.append((oid, start, end))
                    continue
                item: Any
                item = (self._block_items.get(oid) if kind == "block"
                        else self._node_items.get(oid) if kind == "node"
                        else self._event_items.get(oid) if kind == "event"
                        else self._hier_items.get(oid))
                if item is None:
                    continue
                now = (item.scenePos().x(), item.scenePos().y())
                if (abs(now[0] - start[0]) > move_eps
                        or abs(now[1] - start[1]) > move_eps):
                    moves.append((kind, oid, tuple(start), now))
            started = {(k, o) for k, o, _s in self._drag_start}
            tables = dict(self._element_tables())
            for (kind, oid), start in getattr(
                    self, "_press_positions", {}).items():
                if (kind, oid) in started:
                    continue
                it = tables[kind].get(oid)
                if it is None:
                    continue
                now = (it.scenePos().x(), it.scenePos().y())
                if (abs(now[0] - start[0]) > move_eps
                        or abs(now[1] - start[1]) > move_eps):
                    moves.append((kind, oid, start, now))
            self._press_positions = {}
            # The drag-connect halo (#642) ends with the gesture.
            self._clear_link_insert_hover()
            drag_start, self._drag_start = self._drag_start, []
            self._drag_primary = None
            self._drag_primary_start = None
            self._drag_last_delta = (0.0, 0.0)
            if anno_edits:
                moved_keys = {(k, i) for k, i, _o, _n in moves}
                # An annotation that is itself a target can move in
                # the same gesture; do not detach the notes that
                # follow it.
                moved_keys |= {("annotation", aid)
                               for aid, _old, _new in anno_edits}
                for _aid, old_state, new_state in anno_edits:
                    self._detach_if_moved_alone(old_state, new_state, moved_keys)
            if moves:
                # A drag can now carry hierarchy ovals too -- they ride
                # along in the same gesture but never reparent (only
                # blocks/nodes/events transport into a dropped-on oval;
                # `_reparent_into`'s section table has no hier entry).
                element_moves = [m for m in moves if m[0] != "hier"]
                oval_moves = [m for m in moves if m[0] == "hier"]
                drop_hid = self._drop_target_hier(element_moves)
                if drop_hid is not None:
                    # Dropping onto a hierarchy oval transports the whole
                    # selection into it -- positions are not committed;
                    # the child level lays out on its own. The reparent
                    # can affect rules, so this outer macro stays GATED;
                    # its move commands nest inside it (their own macro
                    # is ungated, but a nested macro is not checked).
                    # Flush before beginMacro so a pending CommentCmd is
                    # BELOW this macro: a refused macro must not take the
                    # typed comment with it.
                    self.structural_about_to_change.emit()
                    self._stack.beginMacro("Move into hierarchy")
                    try:
                        self._reparent_into(drop_hid, element_moves)
                        self._push_move_commands(
                            oval_moves, anno_edits, grip_moves,
                            label="Move")
                    finally:
                        self._stack.endMacro()
                elif not self._drop_connect(
                        self.mapToScene(event.position().toPoint()),
                        lambda: self._push_move_commands(
                            moves, anno_edits, grip_moves, label="Move"),
                        drag_start):
                    # An unconnected element dropped on a link or a block
                    # is wired in (with this move, one undo step) by
                    # `_drop_connect`; anything else is a plain move.
                    self._push_move_commands(
                        moves, anno_edits, grip_moves, label="Move")
                grip_moves = []
            elif anno_edits or grip_moves:
                self._push_move_commands(
                    [], anno_edits, grip_moves, label="Move")
                grip_moves = []
            if anno_edits:
                # Anything anchored to the annotations that just moved
                # follows them, including notes chained through another
                # annotation.
                self.follow_anchors({("annotation", aid)
                                     for aid, _old, _new in anno_edits})
            if not moves and not anno_edits and not grip_moves \
                    and len(drag_start) == 1:
                # A plain click (no drag) on a single element centres the
                # view on it, e.g. after panning/zooming left it near an
                # edge. Skipped for a multi-select click (shift-click adds
                # to `_drag_start` too) since there's no single element to
                # centre on, and skipped for items already comfortably
                # on-screen.
                kind, oid, _start = drag_start[0]
                item = (self._block_items.get(oid) if kind == "block"
                        else self._node_items.get(oid) if kind == "node"
                        else self._event_items.get(oid) if kind == "event"
                        else self._anno_items.get(oid) if kind == "anno"
                        else None)
                # Only pan when the element is completely outside the
                # viewport.
                if item is not None:
                    viewport_scene = self.mapToScene(
                        self.viewport().rect()).boundingRect()
                    if not viewport_scene.intersects(
                            item.sceneBoundingRect()):
                        self.centerOn(item)
            # The gesture is over and `follow_anchors` has put every note
            # where it belongs in the model; draw them there.
            self._end_following()
        if event.button() == Qt.MouseButton.LeftButton and grip_moves:
            # A routing-point drag with no element/annotation part (the
            # common case) still needs its one undo command.
            self._push_move_commands([], [], grip_moves)
        super().mouseReleaseEvent(event)
