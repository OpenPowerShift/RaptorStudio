"""Undo commands for the diagram canvas: each captures the old value and
re-applies via the view's `_apply_*` helpers or its file rows."""
from __future__ import annotations
import copy
from typing import Any
from PySide6.QtGui import (
    QUndoCommand,
)
from raptor.core.fileio.typed import (
    block_from_row,
)
from raptor.gui.ui.diagram_common import (  # noqa: I001
    BLOCK_H,
    BLOCK_W,
    _PARENT_COLS,
    _safe_int,
)
from raptor.core import rate_links
from raptor.core import patterns
from raptor.core.fileio import out_of_service
from raptor.core.fileio.comments import is_legacy_comment_row, names_agree
from raptor.gui.ui.diagram_items import (
    links_affected_by_moving, reroute, routing_batch,
)


# --- Undo/redo commands -------------------------------------------------
#
# The DiagramView owns the QUndoStack: every mutation entry point
# (Inspector signals, Data Tables grid, build tools, canvas drags)
# funnels through a public view method that pushes one of these commands.
# Commands call back into small _apply_* helpers on the view; the helpers
# update both the live model objects and the underlying RbdFile rows, so
# Save persists whatever state undo/redo leaves behind.


def _on_own_level(fn):
    """Wrap a command's redo/undo to run on the level it was made on."""
    import functools

    @functools.wraps(fn)
    def run(self, *args, **kwargs):
        self._go_to_own_level()
        return fn(self, *args, **kwargs)
    run._on_own_level = True  # type: ignore[attr-defined]
    return run


class _ViewCmd(QUndoCommand):
    """Base for every canvas undo command: holds the view and emits
    model_changed after each successful apply (suppressed during
    programmatic rebuilds via _loading). Subclasses implement
    redo()/undo() and call self._done() last.

    Position-only commands override `changed_signal` with
    "layout_changed": the engine does not read geometry, so replaying a
    drag must not invalidate the whole-model validation or repopulate the
    Data Tables/Inspector (`MainWindow._mark_layout_dirty` is the light
    path for exactly that)."""

    #: Name of the DiagramView signal `_done` emits.
    changed_signal = "model_changed"
    #: Whether `RuleGatedStack` must re-run Raptor 7's input rules around
    #: this command. A layout-only command cannot break a data rule (no
    #: rule reads x/y/w/h/z), and the check deep-copies the whole model and
    #: walks every row twice -- seconds on a 3,470-block file, on every
    #: drag release. Position-only commands turn it off.
    needs_rule_check = True

    def __init__(self, view, text):
        super().__init__(text)
        self._v = view
        #: The level the edit was made on: the view holds only the level on
        #: screen, so an undo or redo from another level found no element
        #: and did nothing -- a rename inside a hierarchy stayed after
        #: "Undo" from the level above, in the model and the saved file.
        self._level = getattr(view, "_current_parent", 0)

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for name in ("redo", "undo"):
            fn = cls.__dict__.get(name)
            if fn is not None and not getattr(fn, "_on_own_level", False):
                setattr(cls, name, _on_own_level(fn))

    def _go_to_own_level(self) -> None:
        v = self._v
        level = self._level
        if getattr(v, "_loading", False) or \
                getattr(v, "_current_parent", 0) == level:
            return
        if level and level not in getattr(v, "hiers", {}):
            return                       # not there (yet): act where we are
        if getattr(v, "_history_jump", False):
            v._history_jump_level = level
            return
        v._set_level(level)

    #: the model's rate links before this command dropped some, else None
    _links_before: dict | None = None

    def _edit_linked(self, apply: Any, oid: Any = None) -> None:
        """Run `apply()` (a redo's cell writes) and drop each rate link whose
        cell now holds another number; `_relink` puts them back on undo.
        Only element `oid`'s links are looked at when it is given."""
        rbd = getattr(self._v, "_rbd_ref", None)
        formulas = getattr(rbd, "formulas", None)
        self._links_before = None
        keys = (rate_links.keys_of(rbd, oid) if oid is not None
                else list(formulas or ()))
        cells = rate_links.link_cells(rbd, keys) if keys else {}
        before = {key: row[col] for key, (row, col) in cells.items()}
        apply()
        if not cells or not formulas:
            return
        # read again: the edit may have replaced a row object
        stale = [key for key, (row, col)
                 in rate_links.link_cells(rbd, cells).items()
                 if rate_links.is_stale(formulas[key], before[key], row[col])]
        if stale:
            self._links_before = dict(formulas)
            rate_links.drop_links(rbd, stale)

    def _relink(self) -> None:
        if self._links_before is not None:
            formulas = self._v._rbd_ref.formulas
            formulas.clear()
            formulas.update(self._links_before)
            self._links_before = None

    def _done(self):
        if self._v._loading:
            return
        pending = getattr(self._v, "_pending_signals", None)
        # A history jump replays many commands: one refresh at the end
        # instead of one per step (as for a macro, below).
        if getattr(self._v, "_history_jump", False) and pending is not None:
            if self.changed_signal not in pending:
                pending.append(self.changed_signal)
            return
        if getattr(self, "_in_macro", False) and pending is not None:
            # One step of a macro (a multi-row Data Tables edit, its undo):
            # the stack emits the signal once when the macro is done
            # (`RuleGatedStack.flush_signals`). Each step emitting it
            # re-ran every listener -- the dirty mark, the live overlay
            # walk over every block -- and made a 1,000-row edit take 20 s.
            if self.changed_signal not in pending:
                pending.append(self.changed_signal)
            return
        getattr(self._v, self.changed_signal).emit()

class RowEditCmd(_ViewCmd):
    """An edit of an element on a level that is not open (Data Tables ▸
    Edit all levels): the element's whole file row before and after.

    The row is the element's only copy while its level is closed, so this
    neither navigates (`_go_to_own_level`) nor touches the canvas.  If the
    level has been opened since, the open level is rebuilt from the rows
    so its live object shows the restored values (#353)."""

    def __init__(self, view, kind, oid, section, old, new, text,
                 links=None):
        super().__init__(view, text)
        self.kind, self.oid, self.section = kind, oid, section
        self.old, self.new = dict(old), dict(new)
        #: rate links the edit set or cleared: {key: (old record, new)}
        self.links = dict(links or {})

    def _go_to_own_level(self) -> None:
        return                       # the row is edited wherever we are

    def _put(self, values: dict) -> None:
        v = self._v
        row = v._row_for(self.section, self.oid)
        if row is None:
            return
        row.clear()
        row.update(values)
        live = {"block": v.blocks, "node": v.nodes,
                "event": v.events}[self.kind]
        if self.oid in live and not getattr(v, "_loading", False):
            v._set_level(v._current_parent)   # re-read the open level

    def redo(self):
        self._edit_linked(lambda: self._put(self.new), self.oid)
        _set_links(self._v._rbd_ref,
                   {k: new for k, (_old, new) in self.links.items()})
        self._done()

    def undo(self):
        if self._links_before is not None:
            self._relink()                   # the links as they were
        else:
            _set_links(self._v._rbd_ref,
                       {k: old for k, (old, _new) in self.links.items()})
        self._put(self.old)
        self._done()


def _set_links(rbd, records: dict) -> None:
    """Set (a record) or clear (None) rate links by key."""
    if not records or rbd is None:
        return
    if rbd.formulas is None:
        rbd.formulas = {}
    for key, record in records.items():
        if record is None:
            rbd.formulas.pop(key, None)
        else:
            rbd.formulas[key] = dict(record)


class RenameCmd(_ViewCmd):
    def __init__(self, view, kind, oid, old, new):
        super().__init__(view, f"Rename {kind}")
        self.kind, self.oid, self.old, self.new = kind, oid, old, new

    def redo(self):
        self._v._apply_rename(self.kind, self.oid, self.new)
        self._done()

    def undo(self):
        self._v._apply_rename(self.kind, self.oid, self.old)
        self._done()

class ParamsCmd(_ViewCmd):
    """Fail/repair param triple, PM frequency, or node k."""

    def __init__(self, view, what, oid, old, new):
        super().__init__(view, f"Edit {what}")
        self.what, self.oid, self.old, self.new = what, oid, old, new

    def redo(self):
        self._edit_linked(
            lambda: self._v._apply_value(self.what, self.oid, self.new),
            self.oid)
        self._done()

    def undo(self):
        self._relink()
        self._v._apply_value(self.what, self.oid, self.old)
        self._done()

class LinkedValueCmd(ParamsCmd):
    """A number a rate can drive (PM frequency, PM stagger) and its rate
    link (`RbdFile.formulas[key]`), as one undo step: linking a field to
    `@Rate`, or typing a number over a link, which unlinks it."""

    def __init__(self, view, what, oid, old, new, key, old_record,
                 new_record):
        super().__init__(view, what, oid, old, new)
        self.key = key
        self.old_record = dict(old_record) if old_record else None
        self.new_record = dict(new_record) if new_record else None

    def redo(self):
        self._edit_linked(
            lambda: self._v._apply_value(self.what, self.oid, self.new),
            self.oid)
        _set_links(self._v._rbd_ref, {self.key: self.new_record})
        self._done()

    def undo(self):
        if self._links_before is not None:
            self._relink()
        else:
            _set_links(self._v._rbd_ref, {self.key: self.old_record})
        self._v._apply_value(self.what, self.oid, self.old)
        self._done()


class BlockCostCmd(_ViewCmd):
    """One block cost field (Data Tables' Costs grid).

    Writes only that attr and BLOCK_DATA column. Going through the
    all-14-values "costs" arm would rewrite every cost column with
    `_f6`, truncating a saved value with more decimals and turning a
    blank column into `0.000000`. Undo restores the exact old row text.
    """

    def __init__(self, view, bid, attr, col, old, old_text, new):
        super().__init__(view, "Edit block cost")
        self.bid, self.attr, self.col = bid, attr, col
        self.old, self.old_text = old, old_text
        self.new = new

    def redo(self):
        self._edit_linked(lambda: self._v._apply_block_cost(
            self.bid, self.attr, self.col, self.new, f"{self.new:.6f}"),
            self.bid)
        self._done()

    def undo(self):
        self._relink()
        self._v._apply_block_cost(
            self.bid, self.attr, self.col, self.old, self.old_text)
        self._done()

class DistCmd(_ViewCmd):
    """Distribution change (Data Tables): swaps FDist/RDist + the
    matching #FParam/#RParam counts in model and file row."""

    def __init__(self, view, bid, which, old, new):
        super().__init__(view, f"Change {which} distribution")
        self.bid, self.which = bid, which
        self.old, self.new = old, new  # (distro, nparams)

    def redo(self):
        self._v._apply_dist(self.bid, self.which, self.new)
        self._done()

    def undo(self):
        self._v._apply_dist(self.bid, self.which, self.old)
        self._done()

class LibUpdateCmd(_ViewCmd):
    """Raptor 7 library "update matching": rewrites the F/R distribution,
    param and stream COLUMNS of matched BLOCK_DATA rows AND the typed
    objects' fields, in one undoable step."""

    _TYPED = (("FDist", "fail_distro"), ("RDist", "repair_distro"),
              ("FStream", "fail_stream"), ("RStream", "repair_stream"))

    def __init__(self, view, section, entries):
        """entries: [(row_index, block_id, old_cols, new_cols)]"""
        super().__init__(view, "Update from library")
        self._section = section
        self.entries = entries

    def redo(self):
        self._edit_linked(lambda: self._apply(new=True))
        self._done()

    def undo(self):
        self._relink()
        self._apply(new=False)
        self._done()

    def _apply(self, new: bool):
        for row_index, bid, old_cols, new_cols in self.entries:
            rows = self._section.rows
            if not (0 <= row_index < len(rows)):
                continue
            row = rows[row_index]
            cols = new_cols if new else old_cols
            row.update(cols)
            block = self._v.blocks.get(bid)
            if block is None:
                continue
            fresh = block_from_row(row)
            block.fail_distro = fresh.fail_distro
            block.fail_values = list(fresh.fail_values)
            block.repair_distro = fresh.repair_distro
            block.repair_values = list(fresh.repair_values)
            block.fail_stream = fresh.fail_stream
            block.repair_stream = fresh.repair_stream
            self._v._refresh_block_sublabels(bid)

class StreamCmd(_ViewCmd):
    """Random-stream change (Inspector). `which` is 'F', 'R', or 'FR'
    -- the Simulation Theory dialog writes both failure and repair
    streams from one System-letter combo, so a
    system pick lands as 'FR'."""

    def __init__(self, view, bid, which, old_pair, new):
        super().__init__(view, "Change random stream")
        self.bid, self.which = bid, which
        self.old_pair = old_pair          # (fail_stream, repair_stream)
        self.new = new                    # applied per `which`

    def redo(self):
        self._v._apply_streams(self.bid, *self._split(self.new))
        self._done()

    def undo(self):
        self._v._apply_streams(self.bid, *self.old_pair)
        self._done()

    @staticmethod
    def _split(which_and_val):
        """('F'|'R'|'FR', v) -> (f, r) pairs the applier understands."""
        which, v = which_and_val
        return {"F": (v, None), "R": (None, v),
                "FR": (v, v)}[which]

class MoveCmd(_ViewCmd):
    """One drag gesture: every selected element's displacement."""

    changed_signal = "layout_changed"
    needs_rule_check = False

    def __init__(self, view, moves, grips=None):
        super().__init__(view, "Move elements")
        self.moves = moves  # [(kind, id, (old_sx, old_sy), (new_sx, new_sy))]
        #: Routing points that go with the gesture:
        #: [(grip entry id, (old_x, old_y), (new_x, new_y))], scene pixels.
        self.grips = list(grips or [])
        #: (kind, id) of every element this gesture places -- all of them
        #: need their file row updated, on undo/redo too.
        self.keys = {(kind, oid) for kind, oid, _old, _new in moves}

    def _place(self, poses):
        v = self._v
        v._user_arranged = True   # drags pin the level scale too
        # setPos() below fires itemChange() same as any other move, which
        # would re-snap these exact recorded positions through whatever
        # v._snap_state is active right now. Undo/redo must restore the
        # exact recorded coordinates, so snap is disabled for the
        # duration.
        saved_snap = (v._snap_state["x"], v._snap_state["y"])
        v._snap_state["x"] = v._snap_state["y"] = 0.0
        try:
            for kind, oid, (sx, sy) in poses:
                # Record the override before the item lookup: an
                # undo/redo replaying a move whose element now lives on
                # a hidden level has no item here, but the override
                # must still move (or the next rebuild resurrects the
                # pre-command position). Same math, no item needed.
                if kind == "block":
                    mx = (sx + BLOCK_W / 2) / v._scale + v._origin_x
                    my = v._flip_base - (sy + BLOCK_H / 2) / v._scale
                else:
                    mx = sx / v._scale + v._origin_x
                    my = v._flip_base - sy / v._scale
                v._pos_overrides[(kind, oid)] = (mx, my)
                item = (v._block_items.get(oid) if kind == "block"
                        else v._node_items.get(oid) if kind == "node"
                        else v._event_items.get(oid) if kind == "event"
                        else v._hier_items.get(oid))
                if item is None:
                    continue
                item.setPos(sx, sy)
                # Sync the live model coords (same math as sync_model_positions).
                if kind == "block":
                    b = v.blocks.get(oid)
                    if b:
                        b.x_position = (sx + BLOCK_W / 2) / v._scale + v._origin_x
                        b.y_position = v._flip_base - (sy + BLOCK_H / 2) / v._scale
                elif kind == "hier":
                    # Oval pos is its centre (write_back's hier pass uses
                    # the same scenePos -> model math).
                    h = v.hiers.get(oid)
                    if h is not None:
                        h.x_position = sx / v._scale + v._origin_x
                        h.y_position = v._flip_base - sy / v._scale
                else:
                    obj = v.nodes.get(oid) if kind == "node" else v.events.get(oid)
                    if obj is not None:
                        obj.x_position = sx / v._scale + v._origin_x
                        obj.y_position = v._flip_base - sy / v._scale
        finally:
            v._snap_state["x"], v._snap_state["y"] = saved_snap
        # The rows move with the canvas -- only those of the elements this
        # command placed, not every row in the file.
        v._write_positions_to_rows(self.keys)
        # Re-route only the links this move can change. Re-routing every
        # link cost ~0.7 ms each: 2 s on a 3,000-link model, on every
        # drag release and every undo/redo of a drag.
        affected: dict[int, Any] = {}
        for kind, oid, _sx, _sy in self.moves:
            item = (v._block_items.get(oid) if kind == "block"
                    else v._node_items.get(oid) if kind == "node"
                    else v._event_items.get(oid) if kind == "event"
                    else v._hier_items.get(oid))
            if item is None:
                continue
            for link in links_affected_by_moving(item):
                affected[id(link)] = link
        reroute(v._scene, affected.values())
        # Annotations anchored to these elements go with them; on undo too,
        # since their place is a function of the element's.
        follow = getattr(v, "follow_anchors", None)
        if follow is not None:
            follow({(kind, oid) for kind, oid, _ in poses})
        refresh_extents = getattr(v, "_refresh_scene_extents", None)
        if callable(refresh_extents):
            refresh_extents()

    def _place_grips(self, which: int) -> None:
        """Put the routing points at their old (1) or new (2) positions.
        A point writes its own row (`_RouteGripItem.itemChange`); snap is off
        so the recorded coordinates are restored exactly."""
        v = self._v
        if not self.grips:
            return
        saved = (v._snap_state["x"], v._snap_state["y"])
        v._snap_state["x"] = v._snap_state["y"] = 0.0
        try:
            for entry_id, old, new in self.grips:
                x, y = old if which == 1 else new
                grip = v.route_grip_by_entry(entry_id)
                if grip is not None:
                    grip.setPos(x, y)
                    continue
                # A reparent rebuild can remove the live grip (e.g. its
                # link crossed the new boundary). The saved row is still
                # the authoritative position for the next rebuild.
                for entry in getattr(v._rbd_ref, "link_grips", []) or []:
                    if int(entry.get("id", 0)) == entry_id:
                        entry["x"] = round(x, 2)
                        entry["y"] = round(y, 2)
                        entry["active"] = True
                        break
        finally:
            v._snap_state["x"], v._snap_state["y"] = saved

    def redo(self):
        self._place(self.moves_new)
        self._place_grips(2)
        self._done()

    def undo(self):
        self._place([(k, i, o) for k, i, o, _ in self.moves])
        self._place_grips(1)
        self._done()

    @property
    def moves_new(self):
        return [(k, i, n) for k, i, _, n in self.moves]

class BulkGeometryCmd(_ViewCmd):
    """Undoable bulk placement (Align / Distribute / Auto Layout): the
    old and new scene positions of every affected item. Captured at the
    item level because these operations place items directly rather than
    through MoveCmd; without a command Ctrl+Z could not undo them."""

    changed_signal = "layout_changed"
    needs_rule_check = False

    def __init__(self, view, text, old, new, keys=None):
        super().__init__(view, text)
        # [(item, QPointF), ...]
        self.old = list(old)
        self.new = list(new)
        #: (kind, id) of the moved elements, when the caller could name
        #: every one of them; None means "sync the whole level" (some
        #: kinds, annotations among them, are not in the position map).
        self.keys = set(keys) if keys is not None else None

    def _place(self, states):
        v = self._v
        v._user_arranged = True
        saved_snap = (v._snap_state["x"], v._snap_state["y"])
        v._snap_state["x"] = v._snap_state["y"] = 0.0
        try:
            for item, pos in states:
                try:
                    if item.scene() is not None:
                        item.setPos(pos)
                except RuntimeError:
                    continue   # deleted C++ object
        finally:
            v._snap_state["x"], v._snap_state["y"] = saved_snap
        v.sync_model_positions(only=self.keys)
        follow = getattr(v, "follow_anchors", None)
        if follow is not None:
            follow()

    def redo(self):
        self._place(self.new)
        self._done()

    def undo(self):
        self._place(self.old)
        self._done()

class LayoutCmd(_ViewCmd):
    """Auto Layout as one undo step: the level's model-unit positions and
    the canvas transform, before and after (`DiagramView._layout_state`).

    Not `BulkGeometryCmd`: Auto Layout re-derives the scale and rebuilds
    every item, so an item-level record pointed at deleted items and put
    old-scale pixel positions into the new scale -- undo scrambled the
    diagram. Model units survive the rebuild. Pushed after the layout is
    done, so the first redo (QUndoStack.push calls it) does nothing."""

    changed_signal = "layout_changed"
    needs_rule_check = False

    def __init__(self, view, text, before, after):
        super().__init__(view, text)
        self.before, self.after = before, after
        self._applied = True

    def redo(self):
        if self._applied:
            self._applied = False
            return
        self._v._restore_layout(self.after)
        self._done()

    def undo(self):
        self._v._restore_layout(self.before)
        self._done()


def _give_own_streams(view, rows: list[dict]) -> None:
    """Preferences ▸ Working ▸ New blocks (#292): new block rows draw from
    streams of their own, chosen ONCE here so redo and undo replay the
    same numbers. A pasted or duplicated block is new too: keeping its
    source's stream would give it the very same draws. Pairs used on any
    hierarchy level are taken; with none left a block draws from the
    common stream (`own_streams.assign`)."""
    from raptor.core.edit import own_streams
    from raptor.gui.ui.own_streams_mixin import sys_streams_of
    used = [int(s) for b in getattr(view, "blocks", {}).values()
            for s in (b.fail_stream, b.repair_stream)]
    used += [int(e.fail_stream) for e in getattr(view, "events", {}).values()]
    used += own_streams.streams_in_file(getattr(view, "_rbd_ref", None))
    pairs, reused = own_streams.assign(
        len(rows), used, sys_streams_of(getattr(view, "_rbd_ref", None)))
    for row, (fail, repair) in zip(rows, pairs, strict=False):
        row["FStream"], row["RStream"] = str(fail), str(repair)
    if reused:
        view.streams_reused.emit(reused)


class AddCmd(_ViewCmd):
    """Element creation: re-inserts / removes its cloned file rows."""

    def __init__(self, view, kind, rows):
        super().__init__(view, f"Add {kind}")
        self.kind = kind
        self.rows = [dict(r) for r in rows]
        self.ids = None
        if kind == "block" and getattr(view, "own_streams_for_new_blocks",
                                       False):
            _give_own_streams(view, self.rows)

    def new_rows(self) -> tuple[str, list[dict]] | None:
        """(section, rows) when this adds elements with no links, which
        the rule gate can check on their own (`check_new_rows`) instead of
        the whole model; None for a link or a hierarchy."""
        section = {"block": "BLOCK_DATA", "node": "NODE_DATA",
                   "event": "EVENT_DATA"}.get(self.kind)
        return None if section is None else (section, self.rows)

    def new_links(self) -> list[dict] | None:
        """The link rows this adds, for the rule gate's link-end check
        (`check_link_ends`); None for anything else."""
        return self.rows if self.kind == "link" else None

    def redo(self):
        id_col = {"block": ("BLOCK_DATA", "ID"), "node": ("NODE_DATA", "ID"),
                  "event": ("EVENT_DATA", "ID"),
                  "link": ("LINK_DATA", "ID"),
                  "hier": ("HIERARCHY_DATA", "ID")}[self.kind]
        section = self._v._rbd_ref.sections[id_col[0]]
        have = {id(r) for r in section.rows}
        for row in self.rows:
            if id(row) not in have:
                section.rows.append(row)
        inserter = getattr(self._v, f"_insert_{self.kind}")
        if self.kind in ("block", "link") and len(self.rows) > 1:
            # LOD, link counts and routes once for the batch, not per row.
            with self._v.batch_insert():
                self.ids = [inserter(row) for row in self.rows]
        else:
            self.ids = [inserter(row) for row in self.rows]
        if self.kind in ("block", "node", "event"):
            # The canvas snaps a new element to the grid; the row keeps the
            # snapped position too (it held the unsnapped one until the
            # next write-back, so the rows and the canvas disagreed).
            self._v.sync_model_positions()
            for oid in self.ids:
                self._v._editor.write_element(self._v._rbd_ref, self.kind,
                                              oid)
        refresh_extents = getattr(self._v, "_refresh_scene_extents", None)
        if callable(refresh_extents):
            refresh_extents()
        self._done()

    def undo(self):
        id_col = {"block": ("BLOCK_DATA", "ID"), "node": ("NODE_DATA", "ID"),
                  "event": ("EVENT_DATA", "ID"),
                  "link": ("LINK_DATA", "ID"),
                  "hier": ("HIERARCHY_DATA", "ID")}[self.kind]
        section = self._v._rbd_ref.sections[id_col[0]]
        ids = set(self.ids or [])
        section.rows[:] = [r for r in section.rows
                           if _safe_int(r.get(id_col[1])) not in ids]
        if self.kind in ("block", "node", "event") and len(ids) > 1:
            # one removal pass: per element it rebuilt the link layer and
            # recounted every link (4 s to undo a 100-block paste)
            empty: set[int] = set()
            self._v._remove_ids(ids if self.kind == "block" else empty,
                                ids if self.kind == "node" else empty,
                                ids if self.kind == "event" else empty, empty)
        else:
            remover = getattr(self._v, f"_remove_{self.kind}")
            for oid in ids:
                remover(oid)
        refresh_extents = getattr(self._v, "_refresh_scene_extents", None)
        if callable(refresh_extents):
            refresh_extents()
        self._done()

def _surviving_names(view, section_name: str, name_col: str,
                     dead_ids: set[int]) -> list[tuple[str, int]]:
    """(name, id) for elements OUTSIDE the deleted ID set."""
    sec = (view._rbd_ref.sections.get(section_name)
           if getattr(view, "_rbd_ref", None) is not None else None)
    return [(r.get(name_col), _safe_int(r.get("ID")))
            for r in (sec.rows if sec is not None else [])
            if _safe_int(r.get("ID")) > 0
            and _safe_int(r.get("ID")) not in dead_ids]


def _legacy_names(view, kind: str, section_name: str, name_col: str,
                  dead_ids: set[int], names) -> set:
    """No-ID name fallbacks that cannot belong to a surviving element.

    Legacy COMMENT rows have no hierarchy context. If another element of
    the same kind still uses the name (very common for hierarchy In/Out
    markers called "in"/"out"), dropping by name could erase that
    element's comment. A survivor that already has its own ID-bearing
    comment row no longer claims the legacy row, though: that is the
    empty-shadow row written when the user cleared one duplicate's text.
    """
    comments = (view._rbd_ref.sections.get("COMMENTS")
                if getattr(view, "_rbd_ref", None) is not None else None)
    if comments is None or not any(is_legacy_comment_row(r)
                                   for r in comments.rows):
        # nothing is keyed by name alone, so no name can be dropped; the
        # survivor scan below compared every deleted name with every
        # surviving one (seconds for 200 of 1,000 blocks)
        return set()
    own_id_rows = {
        _safe_int(r.get("ID")) for r in (comments.rows if comments else [])
        if not is_legacy_comment_row(r)}
    survivors = _surviving_names(view, section_name, name_col, dead_ids)
    return {(kind, name) for name in names
            if name and not any(
                names_agree(name, other) and sid not in own_id_rows
                for other, sid in survivors if other)}


def _capture_comment_rows(view, dead_ids, dead_names):
    """[(row copy, original index)] for comments of the deleted elements.

    ID is authoritative. The name fallback is ONLY for legacy rows with
    no ID: duplicate element names are common across hierarchy levels, so
    dropping an ID-bearing row just because a surviving element shares
    the name would erase someone else's comment.
    """
    sec = (view._rbd_ref.sections.get("COMMENTS")
           if getattr(view, "_rbd_ref", None) is not None else None)
    out = []
    for idx, row in enumerate(sec.rows if sec is not None else []):
        kind = str(row.get("Type", "")).lower()
        if (kind, _safe_int(row.get("ID"))) in dead_ids:
            out.append((dict(row), idx))
        elif (is_legacy_comment_row(row)
              and any(names_agree(row.get("Name", ""), name)
                      for dead_kind, name in dead_names
                      if dead_kind == kind)):
            out.append((dict(row), idx))
    return out


def _drop_comment_rows(view, captured, dead_ids) -> None:
    """Drop only the exact rows the undo payload captured.

    Rows are removed one-for-one, preferring the captured original index,
    so duplicate Type+ID rows are not collapsed and a row added after the
    command was built survives redo. A legacy no-ID row stamped with the
    deleted element's ID is still the same captured row.
    """
    sec = (view._rbd_ref.sections.get("COMMENTS")
           if getattr(view, "_rbd_ref", None) is not None else None)
    if sec is None or not captured:
        return
    rows = sec.rows

    def matches(row, captured_row) -> bool:
        kind = str(captured_row.get("Type", "")).lower()
        if str(row.get("Type", "")).lower() != kind:
            return False
        if is_legacy_comment_row(captured_row):
            if not names_agree(captured_row.get("Name", ""),
                               row.get("Name", "")):
                return False
            return (is_legacy_comment_row(row)
                    or (kind, _safe_int(row.get("ID"))) in dead_ids)
        return (_safe_int(row.get("ID")) == _safe_int(
                    captured_row.get("ID"))
                and names_agree(captured_row.get("Name", ""),
                                row.get("Name", "")))

    for captured_row, idx in sorted(captured, key=lambda p: p[1],
                                    reverse=True):
        candidate = None
        if 0 <= idx < len(rows) and matches(rows[idx], captured_row):
            candidate = idx
        else:
            candidate = next(
                (i for i, row in enumerate(rows)
                 if matches(row, captured_row)), None)
        if candidate is not None:
            rows.pop(candidate)


def _restore_comment_rows(view, captured) -> None:
    sec = (view._rbd_ref.sections.get("COMMENTS")
           if getattr(view, "_rbd_ref", None) is not None else None)
    if sec is None:
        return
    for row, idx in sorted(captured, key=lambda p: p[1]):
        sec.rows.insert(min(idx, len(sec.rows)), dict(row))


class DeleteCmd(_ViewCmd):
    """Deletion of any mix of blocks/nodes/events/links; undo restores
    the exact file rows and rebuilds their canvas items."""

    def __init__(self, view, block_rows, node_rows, event_rows, link_rows,
                 hier_rows=(), label="Delete selection"):
        super().__init__(view, label)
        self.block_rows = [dict(r) for r in block_rows]
        self.node_rows = [dict(r) for r in node_rows]
        self.event_rows = [dict(r) for r in event_rows]
        self.link_rows = [dict(r) for r in link_rows]
        self.hier_rows = [dict(r) for r in hier_rows]
        # COMMENTS rows are keyed by Type + ID, not owned by the element;
        # leaving them behind let a deleted block's comment attach to the
        # next element that reused its ID. Keep them in the same reversible
        # payload as the element rows.
        self._dead_comment_ids = {("block", _safe_int(r.get("ID")))
                                  for r in self.block_rows}
        self._dead_comment_ids |= {("node", _safe_int(r.get("ID")))
                                   for r in self.node_rows}
        self._dead_comment_ids |= {("event", _safe_int(r.get("ID")))
                                   for r in self.event_rows}
        self._dead_comment_ids |= {("hier", _safe_int(r.get("ID")))
                                   for r in self.hier_rows}
        self._dead_comment_names = _legacy_names(
            view, "block", "BLOCK_DATA", "blockName",
            {_safe_int(r.get("ID")) for r in self.block_rows},
            {r.get("blockName") for r in self.block_rows})
        self._dead_comment_names |= _legacy_names(
            view, "node", "NODE_DATA", "Name",
            {_safe_int(r.get("ID")) for r in self.node_rows},
            {r.get("Name") for r in self.node_rows})
        self._dead_comment_names |= _legacy_names(
            view, "event", "EVENT_DATA", "eventName",
            {_safe_int(r.get("ID")) for r in self.event_rows},
            {r.get("eventName") for r in self.event_rows})
        self._dead_comment_names |= _legacy_names(
            view, "hier", "HIERARCHY_DATA", "hierarchyName",
            {_safe_int(r.get("ID")) for r in self.hier_rows},
            {r.get("hierarchyName") for r in self.hier_rows})
        self.comment_rows = _capture_comment_rows(
            view, self._dead_comment_ids, self._dead_comment_names)
        # Tags are keyed by id; a deleted element's id can be
        # reused by the next new block, so drop its bindings reversibly.
        rbd = getattr(view, "_rbd_ref", None)
        self._tags_before = copy.deepcopy(getattr(rbd, "tags", None) or {})
        self._oos_before = dict(getattr(rbd, "out_of_service", None) or {})
        self._patterns_before = copy.deepcopy(getattr(rbd, "patterns", None) or {})

    def _drop_comments(self) -> None:
        _drop_comment_rows(self._v, self.comment_rows,
                           self._dead_comment_ids)

    def _restore_comments(self) -> None:
        _restore_comment_rows(self._v, self.comment_rows)

    def redo(self):
        v = self._v
        dead_b = {_safe_int(r.get("ID")) for r in self.block_rows}
        dead_n = {_safe_int(r.get("ID")) for r in self.node_rows}
        dead_e = {_safe_int(r.get("ID")) for r in self.event_rows}
        dead_l = {_safe_int(r.get("ID")) for r in self.link_rows}
        dead_h = {_safe_int(r.get("ID")) for r in self.hier_rows}
        # where each row sat, so undo puts it back there: appended, a
        # restored block went to the end of the Data Tables and the file
        self._at = {}
        for section, dead in (("BLOCK_DATA", dead_b), ("NODE_DATA", dead_n),
                              ("EVENT_DATA", dead_e), ("LINK_DATA", dead_l),
                              ("HIERARCHY_DATA", dead_h)):
            rows = v._rbd_ref.sections[section].rows
            self._at[section] = {_safe_int(r.get("ID")): i
                                 for i, r in enumerate(rows)
                                 if _safe_int(r.get("ID")) in dead}
        v._remove_ids(dead_b, dead_n, dead_e, dead_l)
        if dead_h:
            hier_section = v._rbd_ref.sections["HIERARCHY_DATA"]
            hier_section.rows[:] = [r for r in hier_section.rows
                                    if _safe_int(r.get("ID")) not in dead_h]
            for hid in dead_h:
                v._remove_hier(hid)
        self._drop_comments()
        rbd = getattr(v, "_rbd_ref", None)
        if rbd is not None:
            from raptor.core import tags
            tags.prune(rbd, tags.valid_refs_from_model(rbd))
            out_of_service.prune(rbd)
            patterns.prune(rbd)
            self._links_before = dict(rbd.formulas or {})
            rate_links.prune_missing(rbd)
        self._done()

    def undo(self):
        v = self._v
        rbd = getattr(v, "_rbd_ref", None)
        if rbd is not None:
            rbd.tags = copy.deepcopy(self._tags_before)
            rbd.out_of_service = dict(self._oos_before)
            rbd.patterns = copy.deepcopy(self._patterns_before)
            self._relink()
        self._restore_comments()
        at = getattr(self, "_at", {})
        for section, saved in (("HIERARCHY_DATA", self.hier_rows),
                               ("BLOCK_DATA", self.block_rows),
                               ("NODE_DATA", self.node_rows),
                               ("EVENT_DATA", self.event_rows),
                               ("LINK_DATA", self.link_rows)):
            rows = v._rbd_ref.sections[section].rows
            where = at.get(section, {})
            placed = sorted(
                ((where.get(_safe_int(r.get("ID")), len(rows) + n), n, r)
                 for n, r in enumerate(saved)), key=lambda t: (t[0], t[1]))
            # ascending, so each index is where the row was before the
            # delete with every earlier row already back in place
            for index, _n, r in placed:
                rows.insert(min(index, len(rows)), dict(r))
        # Insert elements first, then parse the restored LINK rows into
        # real Link objects + canvas items (_insert_link does both). The
        # counts, badges and routes are done once for the whole batch.
        with v.batch_insert():
            for r in self.hier_rows:
                v._insert_hier(r)
            for r in self.block_rows:
                v._insert_block(r)
            for r in self.node_rows:
                v._insert_node(r)
            for r in self.event_rows:
                v._insert_event(r)
            for r in self.link_rows:
                v._insert_link(r)
        self._done()

class SplitLinkCmd(_ViewCmd):
    """Replace one link with two new links and move its routing points.

    Used by insert-on-link. The replacement rows already carry the fresh
    ids and endpoints the caller wants (built exactly as a manual Connect
    would build them); this command only owns the atomic row/item swap and
    the allocation of the original link's grips to the two halves.

    `grip_moves` is [(old_entry, new_entry, new_link_id)]:
      - old_entry is restored on undo, unchanged;
      - new_entry is added on redo with its `link` already pointing at one
        of the new links (downstream entries may also have shifted x/y);
      - a pair whose new_entry is None was dropped at the split point and
        is only restored by undo.
    """

    def __init__(self, view, old_row: dict, old_index: int,
                 new_rows: list[dict], grip_moves=()):
        super().__init__(view, "Insert element on link")
        self.old_row = dict(old_row)
        self.old_index = max(0, int(old_index))
        self.new_rows = [dict(row) for row in new_rows]
        self.grip_moves = [
            (dict(old), dict(new) if new is not None else None,
             int(new_id) if new_id is not None else None)
            for old, new, new_id in grip_moves
        ]
        self.old_link_id = _safe_int(self.old_row.get("ID"))
        self.new_link_ids = [_safe_int(row.get("ID"))
                             for row in self.new_rows]

    def _row_section(self):
        return self._v._rbd_ref.sections["LINK_DATA"]

    def _remove_old_grips(self):
        for old, _new, _new_id in self.grip_moves:
            self._v._apply_route_grip(old, False)

    def _remove_new_grips(self):
        for _old, new, _new_id in self.grip_moves:
            if new is not None:
                self._v._apply_route_grip(new, False)

    def _add_new_grips(self):
        for _old, new, _new_id in self.grip_moves:
            if new is not None:
                self._v._apply_route_grip(new, True)

    def _add_old_grips(self):
        for old, _new, _new_id in self.grip_moves:
            self._v._apply_route_grip(old, True)

    def _apply(self, forward: bool):
        v = self._v
        section = self._row_section()
        if forward:
            self._remove_old_grips()
            v._remove_link_row_and_item(self.old_link_id)
            for row in self.new_rows:
                section.rows.append(dict(row))
                v._insert_link(dict(row))
            self._add_new_grips()
        else:
            self._remove_new_grips()
            for link_id in self.new_link_ids:
                v._remove_link_row_and_item(link_id)
            section.rows.insert(min(self.old_index, len(section.rows)),
                                dict(self.old_row))
            v._insert_link(dict(self.old_row))
            self._add_old_grips()
        v._recount_link_ends()
        v._clear_route_caches()
        with routing_batch(v._scene):
            for link in v._links:
                link._update_route()
        self._done()

    def redo(self):
        self._apply(True)

    def undo(self):
        self._apply(False)


class DepResetCmd(_ViewCmd):
    """Reset each dependent element to independent -- port of Raptor's
    `ResetDepNums`, which runs when a
    delete removes an element other elements' DependencyNum still points
    at: every block/event/node whose DependencyNum matched the deleted
    item's Id goes back to independent (0, no type). One undoable step
    alongside DeleteCmd inside a macro, so Undo brings both the deleted
    element and the dependents' old dependency settings back."""

    #: section name -> (typed-objects dict attr, dep column, type column)
    _SECTIONS = (
        ("BLOCK_DATA", "blocks", "DepNum", "DepType"),
        ("NODE_DATA", "nodes", "depNum", "depType"),
        ("EVENT_DATA", "events", "depNum", "depType"),
    )

    def __init__(self, view, entries):
        """entries: [(section, id, old_dep_num, old_dep_type)]"""
        super().__init__(view, "Reset dependent elements to independent")
        self.entries = list(entries)

    def _lookup(self, section, oid):
        attr, _, dep_col, type_col = next(
            s for s in self._SECTIONS if s[0] == section)
        sec = self._v._rbd_ref.sections.get(section)
        row = None
        if sec is not None:
            for r in sec.rows:
                if _safe_int(r.get("ID")) == oid:
                    row = r
                    break
        return attr, row, dep_col, type_col

    def _apply(self, entries):
        for section, oid, dep_num, dep_type in entries:
            attr, row, dep_col, type_col = self._lookup(section, oid)
            obj = getattr(self._v, attr, {}).get(oid)
            if obj is not None:
                obj.dependency_num = dep_num
                obj.dep_type = dep_type
            if row is not None:
                row[dep_col] = str(dep_num)
                row[type_col] = dep_type
            item = getattr(self._v, f"_{attr[:-1]}_items", {}).get(oid)
            if item is not None and hasattr(item, "set_dependency_badge"):
                item.set_dependency_badge(
                    self._v._dependency_visual(dep_num, dep_type))
        self._v._apply_dependency_badges()

    def redo(self):
        # forward: everything back to independent
        self._apply([(s, o, 0, "") for s, o, _, _ in self.entries])
        self._done()

    def undo(self):
        self._apply(self.entries)
        self._done()

class DissolveCmd(_ViewCmd):
    """Delete a hierarchy oval: its child elements promote to the
    enclosing level, the oval + In/Out markers are removed, and links
    that referenced the oval/markers are cut (same convention as
    move-out -- re-wire manually). One undo step restores everything:
    row positions, parent rewrites and link re-parenting."""

    def __init__(self, view, hier_row, marker_rows, removed_links,
                 parent_rewrites, link_pid_rewrites,
                 rewired_links=()):
        super().__init__(view, "Dissolve hierarchy")
        self.hier_row = dict(hier_row)
        self.marker_rows = [dict(r) for r in marker_rows]
        self.removed_links = [(dict(r), i) for r, i in removed_links]
        # [(section, id, old_parent, new_parent)]
        self.parent_rewrites = list(parent_rewrites)
        # [(link_id, old_pid, new_pid)]
        self.link_pid_rewrites = list(link_pid_rewrites)
        # [(link_id, {col: old}, {col: new})] -- boundary rewiring: an
        # oval-referencing link `X -> Hier` reconnects to the element
        # the In-marker fed (`X -> S_in`), and `Hier -> X` reconnects
        # from the element that fed the Out-marker (`S_out -> X`), so a
        # wired hierarchy dissolves into a still-connected flow instead
        # of two dead ends.
        self.rewired_links = [(lid, dict(old), dict(new))
                              for lid, old, new in rewired_links]
        self.hier_id = _safe_int(hier_row.get("ID"))
        # The oval and its In/Out marker nodes own COMMENTS rows too;
        # leaving them behind lets a later hierarchy/node reuse the ID
        # and inherit the deleted element's comment.
        self._dead_comment_ids = {("hier", self.hier_id)}
        self._dead_comment_ids |= {("node", _safe_int(r.get("ID")))
                                   for r in self.marker_rows}
        self._dead_comment_names = _legacy_names(
            view, "hier", "HIERARCHY_DATA", "hierarchyName",
            {self.hier_id}, {hier_row.get("hierarchyName")})
        self._dead_comment_names |= _legacy_names(
            view, "node", "NODE_DATA", "Name",
            {_safe_int(r.get("ID")) for r in self.marker_rows},
            {r.get("Name") for r in self.marker_rows})
        self.comment_rows = _capture_comment_rows(
            view, self._dead_comment_ids, self._dead_comment_names)
        # Tags are keyed by id; a deleted element's id can be
        # reused by the next new block, so drop its bindings reversibly.
        rbd = getattr(view, "_rbd_ref", None)
        self._tags_before = copy.deepcopy(getattr(rbd, "tags", None) or {})
        self._oos_before = dict(getattr(rbd, "out_of_service", None) or {})
        self._patterns_before = copy.deepcopy(getattr(rbd, "patterns", None) or {})

    @staticmethod
    def _row_by_id(section, oid):
        for r in section.rows:
            if _safe_int(r.get("ID")) == oid:
                return r
        return None

    def _apply(self, forward: bool):
        v = self._v
        rbd = v._rbd_ref
        hier_section = rbd.sections["HIERARCHY_DATA"]
        if forward:
            _drop_comment_rows(v, self.comment_rows,
                               self._dead_comment_ids)
            out_of_service.release_hierarchy(rbd, self.hier_id)
            rows = hier_section.rows
            rows[:] = [r for r in rows
                       if _safe_int(r.get("ID")) != self.hier_id]
            dead_n = {_safe_int(r["ID"]) for r in self.marker_rows}
            node_section = rbd.sections["NODE_DATA"]
            node_section.rows[:] = [r for r in node_section.rows
                            if _safe_int(r.get("ID")) not in dead_n]
            dead_l = {_safe_int(r["ID"]) for r, _i in self.removed_links}
            link_section = rbd.sections["LINK_DATA"]
            link_section.rows[:] = [r for r in link_section.rows
                            if _safe_int(r.get("ID")) not in dead_l]
            for section, oid, _old, new in self.parent_rewrites:
                row = self._row_by_id(rbd.sections[section], oid)
                if row is not None:
                    row[_PARENT_COLS[section]] = str(new)
            for lid, _old, new in self.link_pid_rewrites:
                row = self._row_by_id(link_section, lid)
                if row is not None:
                    row["pID"] = str(new)
            for lid, _old, new in self.rewired_links:
                row = self._row_by_id(link_section, lid)
                if row is not None:
                    row.update(new)
            # the oval and its port nodes are gone: so are their tags
            from raptor.core import tags
            tags.prune(rbd, tags.valid_refs_from_model(rbd))
            out_of_service.prune(rbd)
            patterns.prune(rbd)
        else:
            rbd.tags = copy.deepcopy(self._tags_before)
            rbd.out_of_service = dict(self._oos_before)
            rbd.patterns = copy.deepcopy(self._patterns_before)
            _restore_comment_rows(v, self.comment_rows)
            hier_section.rows.append(dict(self.hier_row))
            node_section = rbd.sections["NODE_DATA"]
            for r in self.marker_rows:
                node_section.rows.append(dict(r))
            link_section = rbd.sections["LINK_DATA"]
            for lid, old, _new in self.rewired_links:
                row = self._row_by_id(link_section, lid)
                if row is not None:
                    row.update(old)
            for section, oid, old, _new in self.parent_rewrites:
                row = self._row_by_id(rbd.sections[section], oid)
                if row is not None:
                    row[_PARENT_COLS[section]] = str(old)
            for lid, old, _new in self.link_pid_rewrites:
                row = self._row_by_id(link_section, lid)
                if row is not None:
                    row["pID"] = str(old)
            for r, idx in sorted(self.removed_links, key=lambda p: p[1]):
                link_section.rows.insert(min(idx, len(link_section.rows)), dict(r))
        v._rebuild_scene(keep_view=True)

    def redo(self):
        self._apply(True)
        self._done()

    def undo(self):
        self._apply(False)
        self._done()

class ReParentCmd(_ViewCmd):
    """Drop selection onto a hierarchy oval: the elements move under that hier's
    ParentId, links fully inside the selection travel with it, and links
    that would cross the new boundary are removed -- the tutorial then
    has the user wire the In/Out markers manually inside the level. One
    undo step."""

    def __init__(self, view, hid, parent_moves, removed_links,
                 internal_links=()):
        super().__init__(view, "Move into hierarchy")
        self.hid = hid
        # [(section_name, element_id, old_parent_value)]
        self.parent_moves = list(parent_moves)
        # [(row_copy, original_index)]
        self.removed_links = [(dict(r), i) for r, i in removed_links]
        # Fully-internal links: [(row_copy, index)] -- their pID flips
        # to the new hier on redo, back on undo.
        self.internal_links = [(dict(r), i) for r, i in internal_links]

    @staticmethod
    def _row_by_id(section, oid: int):
        for r in section.rows:
            if _safe_int(r.get("ID")) == oid:
                return r
        return None

    def _apply(self, forward: bool):
        v = self._v
        rbd = v._rbd_ref
        new_parent = str(self.hid) if forward else None
        for section, oid, old in self.parent_moves:
            row = self._row_by_id(rbd.sections[section], oid)
            if row is not None:
                row[_PARENT_COLS[section]] = (
                    new_parent if forward else old)
        if forward:
            dead = {_safe_int(r["ID"]) for r, _ in self.removed_links}
            rows = rbd.sections["LINK_DATA"].rows
            rows[:] = [r for r in rows
                       if _safe_int(r.get("ID")) not in dead]
            for row, _idx in self.internal_links:
                live = self._row_by_id(rbd.sections["LINK_DATA"],
                                       _safe_int(row["ID"]))
                if live is not None:
                    live["pID"] = str(self.hid)
        else:
            for row, _idx in self.internal_links:
                live = self._row_by_id(rbd.sections["LINK_DATA"],
                                       _safe_int(row["ID"]))
                if live is not None:
                    live["pID"] = row["pID"]
            rows = rbd.sections["LINK_DATA"].rows
            for row, idx in sorted(self.removed_links, key=lambda p: p[1]):
                rows.insert(min(idx, len(rows)), dict(row))
        v._rebuild_scene(keep_view=True)

    def redo(self):
        self._apply(True)
        self._done()

    def undo(self):
        self._apply(False)
        self._done()

class RouteGripCmd(_ViewCmd):
    """Add or remove one GUI-only link grip (a dog-leg drag point).

    The grip is drawing state, so the command uses the layout-only signal
    and skips Raptor's input-rule gate: no model row changes and no
    simulation reads it.
    """

    changed_signal = "layout_changed"
    needs_rule_check = False

    def __init__(self, view, entry: dict, *, add: bool,
                 index: int | None = None):
        super().__init__(view, "Add routing point" if add
                         else "Remove routing point")
        self.entry = dict(entry)
        self.add = add
        #: Where the point sat among its link's points, so undo restores
        #: the original order. Several points on one link are undone in
        #: reverse, and appending each one reversed the route's zig-zag.
        self.index = index

    def redo(self):
        self._v._apply_route_grip(self.entry, self.add, self.index)
        self._done()

    def undo(self):
        self._v._apply_route_grip(self.entry, not self.add, self.index)
        self._done()


class TableCellCmd(_ViewCmd):
    """Single-cell edit in a name-keyed row (spare/resource pools,
    triggers -- sections with no ID column)."""

    def __init__(self, view, section, key_col, key_val, col, old, new):
        super().__init__(view, f"Edit {key_val}.{col}")
        self.section, self.key_col = section, key_col
        self.key_val, self.col, self.old, self.new = \
            key_val, col, old, new

    def _set(self, value):
        v = self._v
        sec = v._rbd_ref.sections.get(self.section)
        if sec is None:
            return
        key = self.key_val
        if self.col == self.key_col:
            # A rename: the row is found under the name it has NOW, which
            # is the new one when undoing.
            key = self.old if value == self.new else self.new
        for r in sec.rows:
            if r.get(self.key_col) == key:
                r[self.col] = value
                break
        self._done()

    def redo(self):
        self._set(self.new)

    def undo(self):
        self._set(self.old)

class IdCellCmd(_ViewCmd):
    """Single-cell edit in an ID-keyed row (LINK_DATA's flow fields:
    a node's per-link Nominal/Max Flow and Capacity Priority, manual
    Raptor 7 -- undoable)."""

    def __init__(self, view, section, id_col, oid, col, old, new,
                 undo_text="Edit flow field"):
        super().__init__(view, undo_text)
        self.section, self.id_col, self.oid = section, id_col, oid
        self.col, self.old, self.new = col, old, new

    def _set(self, value):
        v = self._v
        sec = v._rbd_ref.sections.get(self.section)
        if sec is None:
            return
        for r in sec.rows:
            if _safe_int(r.get(self.id_col)) == self.oid:
                r[self.col] = value
                break
        self._done()

    def redo(self):
        self._edit_linked(lambda: self._set(self.new))

    def undo(self):
        self._relink()
        self._set(self.old)

class ModelDisplayCmd(_ViewCmd):
    """Undoable model-level display unit/currency change (Project Settings)."""

    needs_rule_check = False

    def __init__(self, view, win,
                 old: tuple[str, str | None],
                 new: tuple[str, str | None]):
        super().__init__(view, "Display settings")
        self._win = win
        self.old = old
        self.new = new

    def _go_to_own_level(self) -> None:
        return          # model-wide, not tied to the level on screen

    def _apply(self, values: tuple[str, str | None]) -> None:
        win = self._win
        currency, display_unit = values
        rbd = getattr(win, "_rbd", None)
        if rbd is None:
            return
        old_currency = getattr(rbd, "currency", "$")
        rbd.currency = currency
        rbd.display_unit = display_unit
        win._inspector.set_display_unit(display_unit)
        win._data_tables.set_display_unit(display_unit)
        win._sync_run_panel_units()
        win._update_readiness()
        if hasattr(win, "_units_chip"):
            from raptor.gui import i18n as _i18n
            shown = display_unit or win._current_units()
            shown = _i18n.translate_unit(shown) if shown else ""
            win._units_chip.setText(
                f" {_i18n.tr('units: %1').replace('%1', shown)} "
                if shown else "")
        win._apply_currency(changed=currency != old_currency)
        win._refresh_inspector()

    def redo(self) -> None:
        self._apply(self.new)
        self._done()

    def undo(self) -> None:
        self._apply(self.old)
        self._done()


class FixedCostsCmd(_ViewCmd):
    """Undoable change of the model's fixed yearly costs."""

    needs_rule_check = False

    def __init__(self, view, win, old: dict[str, float],
                 new: dict[str, float]):
        super().__init__(view, "Fixed yearly costs")
        self._win = win
        self.old = old
        self.new = new

    def _go_to_own_level(self) -> None:
        return          # model-wide, not tied to the level on screen

    def _apply(self, costs: dict[str, float]) -> None:
        if getattr(self._win, "_rbd", None) is not None:
            self._win._rbd.fixed_costs = dict(costs)
            self._win._apply_fixed_costs(changed=True)
        self._done()

    def redo(self) -> None:
        self._apply(self.new)

    def undo(self) -> None:
        self._apply(self.old)


class RowCellCmd(_ViewCmd):
    """Single-cell edit in a POSITION-addressed row (SYSTEM_DATA's single
    settings row has no key column)."""

    def __init__(self, view, section, row_index, col, old, new):
        super().__init__(view, f"Edit system {col}")
        self.section, self.row_index = section, row_index
        self.col, self.old, self.new = col, old, new

    def _set(self, value):
        v = self._v
        sec = v._rbd_ref.sections.get(self.section)
        if sec is None or not (0 <= self.row_index < len(sec.rows)):
            return
        sec.rows[self.row_index][self.col] = value
        self._done()

    def redo(self):
        self._edit_linked(lambda: self._set(self.new))

    def undo(self):
        self._relink()
        self._set(self.old)

class TableRowCmd(_ViewCmd):
    """Add or remove a whole keyed row (pool/trigger creation and
    deletion). Matches the live row by object identity -- names are not
    unique-safe and copies would go stale."""

    def __init__(self, view, section, row, index, add: bool):
        super().__init__(view, "Add row" if add else "Delete row")
        self.section = section
        #: For deletes this is the live row object from the section;
        #: for adds it's the template that becomes the live row.
        self.row = row if not add else dict(row)
        self.index = index
        self.add = add
        self._live = None if add else row

    def _insert(self):
        sec = self._v._rbd_ref.sections.get(self.section)
        if sec is None:
            return
        self._live = dict(self.row)
        sec.rows.insert(min(self.index, len(sec.rows)), self._live)

    def _remove(self):
        sec = self._v._rbd_ref.sections.get(self.section)
        if sec is None or self._live is None:
            return
        try:
            sec.rows.remove(self._live)
        except ValueError:
            pass

    def redo(self):
        self._insert() if self.add else self._remove()
        self._done()

    def undo(self):
        self._remove() if self.add else self._insert()
        self._done()

def phase_fields_from_tokens(tokens: dict) -> tuple[list, list, list]:
    """Parse a row's `P 001`/`P001` cells (key -> token) into the live object's `(phase_type, phase_value, phase)`."""
    types, values, node_ks = [], [], []

    def key_num(k: str) -> int:
        digits = k[2:] if k[1] == " " else k[1:]
        return int(digits)
    for key in sorted(tokens, key=key_num):
        tok = tokens[key]
        code, _, val = tok.partition(":")
        if code.strip() and val:
            types.append(code.strip())
            try:
                values.append(float(val))
            except ValueError:
                values.append(0.0)
        stripped = tok.strip()
        if stripped == "C":
            node_ks.append(-1)
        elif stripped == "L":
            node_ks.append(0)
        else:
            try:
                node_ks.append(int(stripped))
            except ValueError:
                pass
    return types, values, node_ks


class PhaseCmd(_ViewCmd):
    """Element-level phase assignment: sets/clears the
    row's `Phasing` flag and its ragged `P 001…` token cells, then
    updates the live model object's parsed phase fields."""

    def __init__(self, view, kind, oid, section, parent_col,
                 old_state, new_state):
        super().__init__(view, f"Set phasing ({kind})")
        self.kind, self.oid = kind, oid
        self.section, self.parent_col = section, parent_col
        # old/new state: {"flag": "0"/"1", "tokens": {"P 001": "A: 1.000"}}
        self.states = [old_state, new_state]

    @staticmethod
    def _token_keys(row):
        # Blocks/events: "P 001" (with space); nodes: "P001" (bare int).
        return [k for k in row
                if (k.startswith("P ") and k[2:].isdigit())
                or (k.startswith("P") and k[1:].isdigit())]

    def _apply(self, forward: bool):
        v = self._v
        sec = v._rbd_ref.sections.get(self.section)
        if sec is None:
            return
        state = self.states[1 if forward else 0]
        row = next((r for r in sec.rows
                    if _safe_int(r.get("ID")) == self.oid), None)
        if row is None:
            return
        flag_col = state.get("flag_col", "Phasing")
        row[flag_col] = state["flag"]
        for key in self._token_keys(row):
            del row[key]
        for key, tok in state["tokens"].items():
            row[key] = tok
        obj = {"block": v.blocks.get(self.oid),
               "event": v.events.get(self.oid),
               "node": v.nodes.get(self.oid),
               "hier": v.hiers.get(self.oid)}[self.kind]
        if obj is not None and hasattr(obj, "uses_phasing"):
            obj.uses_phasing = state["flag"] == "1"
        # Live hatch overlay -- update the on-screen item
        # directly rather than waiting for a scene rebuild, if this
        # element is on the currently-rendered level.
        canvas_item = {"block": v._block_items, "event": v._event_items,
                       "node": v._node_items,
                       "hier": v._hier_items}[self.kind].get(self.oid)
        if canvas_item is not None:
            canvas_item.set_phased(state["flag"] == "1")
        if obj is None:
            return
        types, values, node_ks = phase_fields_from_tokens(state["tokens"])
        if hasattr(obj, "phase_type"):
            obj.phase_type = types
            obj.phase_value = values
        if hasattr(obj, "phase"):
            obj.phase = node_ks
        if self.kind == "block":
            # A label showing one phase describes that phase's law.
            v._refresh_block_sublabels(self.oid)
        elif self.kind == "node":
            v._refresh_node_badges()

    def redo(self):
        self._apply(True)
        self._done()

    def undo(self):
        self._apply(False)
        self._done()

class MoveOutCmd(_ViewCmd):
    """Move selected elements out of the current hierarchy back to the
    parent level (the inverse of dropping them onto an oval): parents
    reset to the grandparent id, links fully inside the moving set stay
    with it, links that would cross the new boundary are cut (the
    tutorial wires In/Out markers manually). One undo step."""

    def __init__(self, view, target_parent, parent_moves, removed_links,
                 internal_links=()):
        super().__init__(view, "Move out of hierarchy")
        self.target_parent = str(target_parent)
        self.parent_moves = list(parent_moves)
        self.removed_links = [(dict(r), i) for r, i in removed_links]
        self.internal_links = [(dict(r), i) for r, i in internal_links]

    @staticmethod
    def _row_by_id(section, oid):
        for r in section.rows:
            if _safe_int(r.get("ID")) == oid:
                return r
        return None

    def _apply(self, forward: bool):
        v = self._v
        rbd = v._rbd_ref
        new_parent = self.target_parent if forward else None
        for section, oid, old in self.parent_moves:
            row = self._row_by_id(rbd.sections[section], oid)
            if row is not None:
                row[_PARENT_COLS[section]] = (
                    new_parent if forward else old)
        if forward:
            dead = {_safe_int(r["ID"]) for r, _ in self.removed_links}
            rows = rbd.sections["LINK_DATA"].rows
            rows[:] = [r for r in rows
                       if _safe_int(r.get("ID")) not in dead]
            for row, _idx in self.internal_links:
                live = self._row_by_id(rbd.sections["LINK_DATA"],
                                       _safe_int(row["ID"]))
                if live is not None:
                    live["pID"] = self.target_parent
        else:
            for row, _idx in self.internal_links:
                live = self._row_by_id(rbd.sections["LINK_DATA"],
                                       _safe_int(row["ID"]))
                if live is not None:
                    live["pID"] = row["pID"]
            rows = rbd.sections["LINK_DATA"].rows
            for row, idx in sorted(self.removed_links, key=lambda p: p[1]):
                rows.insert(min(idx, len(rows)), dict(row))
        v._rebuild_scene(keep_view=True)

    def redo(self):
        self._apply(True)
        self._done()

    def undo(self):
        self._apply(False)
        self._done()

class CollapseCmd(_ViewCmd):
    """Collapse selection into a new hierarchy: the selected elements move under the new
    ParentId, fully-internal links are re-parented with them, and each
    boundary link splits in two -- an inside half ending at the Out
    marker (or starting at the In marker) plus an outside half touching
    the Hier oval (`Node->Hier` / `Hier->Node` rows on the parent
    level). One undo step restores the exact prior state -- these row
    edits have no finer-grained command of their own, so the command
    snapshots everything it touches.

    The row edit itself lives in `hierarchy_plan.apply_collapse_plan` /
    `revert_collapse_plan` so the pre-flight validation in
    `DiagramView.collapse_selection` applies exactly the edit this command
    will, and `collapse_selection` refuses before pushing when the result
    would not validate."""

    def __init__(self, view, hrows, parent_moves, link_ops,
                 moved_annotations=None, level_moves=None):
        super().__init__(view, "Collapse into hierarchy")
        # [(hier_id, old_level)] -- a collapsed hierarchy's subtree goes
        # one level deeper
        self.level_moves = list(level_moves or [])
        # [(anno_id, old_parent, new_parent)] -- selected annotations follow in
        self.moved_annotations = list(moved_annotations or [])
        # [hier_row, in_row, out_row] -- fresh rows to add.
        self.hrows = [dict(r) for r in hrows]
        # [(section_name, element_id, old_parent_value)]
        self.parent_moves = list(parent_moves)
        # [("del", old_link_row, original_index) | ("add", new_link_row, -1)]
        self.link_ops = [(op, dict(r), i) for op, r, i in link_ops]

    def _apply(self, forward: bool):
        from raptor.core.edit.hierarchy_plan import (apply_collapse_plan,
                                               revert_collapse_plan)
        v = self._v
        rbd = v._rbd_ref
        if forward:
            apply_collapse_plan(
                rbd, hrows=self.hrows, parent_moves=self.parent_moves,
                link_ops=self.link_ops,
                moved_annotations=self.moved_annotations,
                level_moves=self.level_moves)
        else:
            revert_collapse_plan(
                rbd, hrows=self.hrows, parent_moves=self.parent_moves,
                link_ops=self.link_ops,
                moved_annotations=self.moved_annotations,
                level_moves=self.level_moves)
        v._rebuild_scene(keep_view=True)

    def redo(self):
        self._apply(True)
        self._done()

    def undo(self):
        self._apply(False)
        self._done()


def values_differ(old, new) -> bool:
    """Does this cell edit need an undo entry? (review E-06)

    An `.rbd` row stores whatever text was written, so the same number can
    read back as `"20.000000"` where the UI holds `20`. Comparing with `==`
    alone would push a `RowCellCmd` for a no-op edit and dirty the model,
    so the comparison falls back to numeric equality and treats a
    formatting difference as no change.

    This rule was written out three times — `run_experiment_mixin.py` twice
    (its own self-clone) and `dialogs.py` once — each with its own copy of
    the `try/except (ValueError, TypeError)` guard, which is why it drifted:
    a caller that forgot the `TypeError` arm raised on a `None` old value
    rather than falling back to a string compare.

    Deliberately NOT applied at the `pool_dialogs` or `main_window` sites.
    Those compare with plain `!=` against a value they have already
    normalised, so they are not making this judgement at all; folding them
    in would have changed what they do rather than deduplicating it.
    """
    if old == new:
        return False
    try:
        return float(old) != float(new)
    except (ValueError, TypeError):
        return True


def apply_row_edits(view, section, row_index, row, edits,
                    macro_label: str, also=()) -> int:
    """Push one `RowCellCmd` per changed cell, as ONE undo step.

    `edits` is an iterable of `(col, new)` pairs — or `(col, old, new)`,
    in which case `old` is checked against the row first and the edit is
    skipped when the caller has already established it is a change. Returns
    the number of commands pushed, so a caller can report "no changes" or
    keep counting for its status bar.

    This is the whole *pattern*, not just its equality test: macro
    bookkeeping that must not be left dangling if a cell write raises, the
    skip-if-unchanged rule, and the write-through to the live row after the
    command is pushed. Every site that hand-rolled it had to get all three
    right, and each had its own copy to keep right.

    `also` are further undo commands that belong to the same step (the run
    experiment beside its legacy SYSTEM_DATA columns); they are pushed
    first, inside the same macro, and make the step even when no cell
    changes.

    `RowCellCmd._set` writes the row itself on redo, so writing `row[col]`
    here as well is deliberate: the live model must reflect the edit before
    the surrounding code reads it back.
    """
    stack = view._stack
    # Collect first: beginMacro/endMacro with nothing inside still pushes
    # an empty macro, which made a no-op "edit" add an undo step and mark
    # the model dirty (System streams did exactly that on editingFinished).
    changes = []
    for edit in edits:
        col, new = edit[0], edit[-1]
        old = edit[1] if len(edit) == 3 else row.get(col, "")
        if values_differ(old, new):
            changes.append((col, old, new))
    if not changes and not also:
        return 0
    stack.beginMacro(macro_label)
    try:
        for command in also:
            stack.push(command)
        for col, old, new in changes:
            stack.push(RowCellCmd(view, section, row_index, col, old, new))
            row[col] = new
    finally:
        stack.endMacro()
    return len(changes)


class PhaseStructureCmd(_ViewCmd):
    """Insert, delete or clear phases (`core.fileio.phase_edit`): one undo step that restores every phase row, `P`
    column and token exactly. The edit runs the first time `redo` is called; the live objects' parsed phase
    fields are rebuilt from the rows afterwards."""

    _SECTIONS: tuple[str, ...] = ("PHASES", "BLOCK_DATA", "EVENT_DATA", "NODE_DATA")

    def __init__(self, view, text, edit):
        super().__init__(view, text)
        self._edit = edit
        self._before = None
        self._after = None
        self.result = None

    def _snapshot(self):
        import copy
        rbd = self._v._rbd_ref
        return ({n: (list(rbd.sections[n].columns), copy.deepcopy(rbd.sections[n].rows))
                 for n in self._SECTIONS if n in rbd.sections}, rbd.counts.get("Phases"))

    def _restore(self, snap):
        import copy
        rbd = self._v._rbd_ref
        sections, count = snap
        for n, (cols, rows) in sections.items():
            rbd.sections[n].columns[:] = cols
            rbd.sections[n].rows[:] = copy.deepcopy(rows)
        rbd.counts["Phases"] = count
        self._refresh_live()

    def _refresh_live(self):
        v = self._v
        rbd = v._rbd_ref
        for sec_name, live, _flag_col in (("BLOCK_DATA", v.blocks, "Phasing"), ("EVENT_DATA", v.events, "Phasing"),
                                         ("NODE_DATA", v.nodes, "Phases")):
            sec = rbd.sections.get(sec_name)
            if sec is None:
                continue
            for row in sec.rows:
                obj = live.get(_safe_int(row.get("ID")))
                if obj is None:
                    continue
                toks = {k: row[k] for k in PhaseCmd._token_keys(row)}
                types, values, ks = phase_fields_from_tokens(toks)
                if hasattr(obj, "phase_type"):
                    obj.phase_type, obj.phase_value = types, values
                if hasattr(obj, "phase"):
                    obj.phase = ks
        v._refresh_block_sublabels()
        v._refresh_node_badges()

    def redo(self):
        if self._before is None:
            self._before = self._snapshot()
            self.result = self._edit(self._v._rbd_ref)
            self._after = self._snapshot()
            self._refresh_live()
        else:
            self._restore(self._after)
        self._done()

    def undo(self):
        self._restore(self._before)
        self._done()


class PhaseSessionCmd(PhaseStructureCmd):
    """Everything one Phases dialog session changed, as ONE undo step.

    The dialog's edits are pushed one by one while it is open (so the input-rule gate checks each where it is
    typed); on OK the dialog rewinds them and pushes this in their place. `after` is the session's end state
    (`_snapshot`); the first redo takes the start state and writes `after` back. Hierarchy rows are included
    (their `Phs` flag), and every element's phased flag and hatching follow the restored rows."""

    _SECTIONS: tuple[str, ...] = ("PHASES", "BLOCK_DATA", "EVENT_DATA", "NODE_DATA", "HIERARCHY_DATA")

    def __init__(self, view, text, after):
        super().__init__(view, text, lambda _rbd: None)
        self._after = after

    def _snapshot(self):
        """As the base's, but a section or count the model does not have is
        recorded as absent, so restoring the start state removes one the
        session created (a first phase on a model with none)."""
        rbd = self._v._rbd_ref
        sections = {n: (list(rbd.sections[n].columns), copy.deepcopy(rbd.sections[n].rows))
                    if n in rbd.sections else None for n in self._SECTIONS}
        has_count = "Phases" in rbd.counts
        return sections, (rbd.counts["Phases"] if has_count else None), has_count

    def _restore(self, snap):
        from raptor.core.fileio.rbd import RbdSection
        rbd = self._v._rbd_ref
        sections, count, has_count = snap
        for n, saved in sections.items():
            if saved is None:
                rbd.sections.pop(n, None)
                continue
            cols, rows = saved
            if n not in rbd.sections:
                rbd.sections[n] = RbdSection(n, [], [])
            rbd.sections[n].columns[:] = cols
            rbd.sections[n].rows[:] = copy.deepcopy(rows)
        if has_count:
            rbd.counts["Phases"] = count
        else:
            rbd.counts.pop("Phases", None)
        self._refresh_live()

    def redo(self):
        if self._before is None:
            self._before = self._snapshot()
        self._restore(self._after)
        self._done()

    def _refresh_live(self):
        super()._refresh_live()
        v = self._v
        rbd = v._rbd_ref
        for sec_name, live, items, flag_col in (
                ("BLOCK_DATA", v.blocks, v._block_items, "Phasing"),
                ("EVENT_DATA", v.events, v._event_items, "Phasing"),
                ("NODE_DATA", v.nodes, v._node_items, "Phases"),
                ("HIERARCHY_DATA", v.hiers, v._hier_items, "Phs")):
            sec = rbd.sections.get(sec_name)
            if sec is None:
                continue
            for row in sec.rows:
                oid = _safe_int(row.get("ID"))
                phased = str(row.get(flag_col, "0")) == "1"
                obj = live.get(oid)
                if obj is not None and hasattr(obj, "uses_phasing"):
                    obj.uses_phasing = phased
                item = items.get(oid)
                if item is not None:
                    item.set_phased(phased)
        v._refresh_node_badges()       # now that every flag is restored


class BlockCellsCmd(_ViewCmd):
    """Replace cells on several BLOCK_DATA rows in one undo step.

    Used by Paste Data Only: the rows are ordinary file rows, so the command
    copies the old values and reloads the scene (keeping the undo history)
    rather than teaching every typed object a new field.
    """

    def __init__(self, view, changes: list[dict], text: str) -> None:
        super().__init__(view, text)
        self._changes = [dict(change) for change in changes]

    def _apply(self, new: bool) -> None:
        for change in self._changes:
            change["row"][change["column"]] = (
                change["new"] if new else change["old"])
        if self._changes:
            # The model rows changed under the scene; rebuild it without
            # clearing the stack (this command is on that stack).
            self._v.load_rbd(self._v.rbd, keep_history=True)
        self._done()

    def redo(self) -> None:
        rbd = getattr(self._v, "_rbd_ref", None)
        broken = rate_links.keys_broken_by_cells(rbd, self._changes)
        self._links_before = (dict(rbd.formulas)
                              if rbd is not None and broken else None)
        rate_links.drop_links(rbd, broken)
        self._apply(True)

    def undo(self) -> None:
        self._relink()
        self._apply(False)


class RateLinksCmd(_ViewCmd):
    """Swap the model's rate links and rates (`RbdFile.formulas`,
    `RbdFile.rates`): the links a paste puts on its copies, and a rate it
    brings from another model. The copies' cells already hold the linked
    values, so nothing else changes."""

    needs_rule_check = False

    def __init__(self, view, after_formulas: dict, after_rates: list,
                 text: str = "Link copies to expressions") -> None:
        super().__init__(view, text)
        rbd = view._rbd_ref
        self._before = (copy.deepcopy(dict(rbd.formulas or {})),
                        copy.deepcopy(list(rbd.rates or [])))
        self._after = (copy.deepcopy(dict(after_formulas)),
                       copy.deepcopy(list(after_rates)))

    def _apply(self, state) -> None:
        rbd = self._v._rbd_ref
        # in place: a dialog or the Inspector may hold these objects
        if rbd.formulas is None:
            rbd.formulas = {}
        rbd.formulas.clear()
        rbd.formulas.update(copy.deepcopy(state[0]))
        if rbd.rates is None:
            rbd.rates = []
        rbd.rates[:] = copy.deepcopy(state[1])
        self._done()

    def redo(self) -> None:
        self._apply(self._after)

    def undo(self) -> None:
        self._apply(self._before)


class AdvisorStateCmd(_ViewCmd):
    """Ignore or restore an Advisor finding: swaps the model's `advisor`
    state (dismissed findings and their reasons). No data rule reads it."""

    needs_rule_check = False

    def __init__(self, win: Any, before: dict, after: dict, label: str):
        super().__init__(win._diagram_dock.view, label)
        self._win, self.before, self.after = win, before, after

    def _set(self, state: dict) -> None:
        if self._win._rbd is not None:
            self._win._rbd.advisor = dict(state)
        self._done()
        refresh = getattr(self._win, "_refresh_advisor", None)
        if refresh is not None:
            refresh()

    def redo(self):
        self._set(self.after)

    def undo(self):
        self._set(self.before)


class OutOfServiceCmd(_ViewCmd):
    """Take elements out of service, or put them back (U27): swaps the
    model's `out_of_service` map and redraws the marks. The elements' own
    data never changes."""

    def __init__(self, view: Any, before: dict, after: dict, label: str):
        super().__init__(view, label)
        self.before, self.after = before, after

    needs_rule_check = False           # no input rule reads it

    def _set(self, state: dict) -> None:
        rbd = getattr(self._v, "_rbd_ref", None)
        if rbd is not None:
            rbd.out_of_service = dict(state)
        from raptor.gui.ui.diagram_out_of_service import apply_marks
        apply_marks(self._v)
        self._done()

    def redo(self):
        self._set(self.after)

    def undo(self):
        self._set(self.before)
