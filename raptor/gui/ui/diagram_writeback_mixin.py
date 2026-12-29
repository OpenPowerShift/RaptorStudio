"""Positions and view options between the canvas and the model.

Expects on `self`: the item tables, the model reference, the view transform,
the position overlay and the row index cache."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from raptor.gui.model_edit import _pos
from raptor.gui.ui import block_labels
from raptor.gui.ui import settings as app_settings
from raptor.gui.ui.diagram_common import BLOCK_H, BLOCK_W, _safe_int

if TYPE_CHECKING:
    from PySide6.QtWidgets import QGraphicsView as _Base
    from raptor.core.fileio.rbd import RbdFile
else:
    _Base = object


class WriteBackMixin(_Base):
    """Positions and view options between the canvas and the model."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy).
        _scene: Any  # really PySide6.QtWidgets.QGraphicsScene
        _block_items: dict[int, Any]
        _editor: Any
        _event_items: dict[int, Any]
        _flip_base: float
        _hier_items: dict[int, Any]
        _label_mode_cache: Any
        _node_items: dict[int, Any]
        _origin_x: float
        _pos_overrides: dict[tuple[str, int], tuple[float, float]]
        _rbd_ref: Any  # really raptor.core.fileio.rbd.RbdFile | None
        _row_index_cache: dict[str, tuple[Any, dict[int, dict]]]
        _scale: float
        _vt: Any
        blocks: dict[int, Any]
        events: dict[int, Any]
        hiers: dict[int, Any]
        nodes: dict[int, Any]
        @property
        def positions_locked(self) -> bool: ...
        def _block_label_mode(self) -> str: ...
        def set_positions_locked(self, on: bool) -> None: ...

    def sync_model_positions(self, only: set[tuple[str, int]] | None = None):
        """Typed objects <- scene items for every movable kind, and the
        matching `_pos_overrides` entries (the position overlay's own
        source -- bulk movers that place items directly without MoveCmd
        (auto layout / align / distribute) must record here or their
        arrangement is lost on the next level change).

        `only` limits the pass to the elements a drag actually moved. A
        one-block move on a 10,000-element level used to walk every item
        and every file row just to record one coordinate.
        """
        # Blocks are positioned by their top-left, the other kinds by
        # their centre; both are scene pixels and both go through the one
        # transform.
        tables: dict[str, tuple[Any, Any, tuple[float, float]]] = {
            "block": (self._block_items, self.blocks,
                      (BLOCK_W / 2, BLOCK_H / 2)),
            "node": (self._node_items, self.nodes, (0.0, 0.0)),
            "event": (self._event_items, self.events, (0.0, 0.0)),
            "hier": (self._hier_items, self.hiers, (0.0, 0.0)),
        }
        if only is None:
            work = ((kind, oid, item)
                    for kind, (items, _by_id, _half) in tables.items()
                    for oid, item in items.items())
        else:
            # The selective pass exists so a one-element move is O(1):
            # iterate the ids that moved, not every item on the level.
            work = ((kind, oid, tables[kind][0][oid])
                    for kind, oid in only if kind in tables
                    and oid in tables[kind][0])
        for kind, oid, item in work:
            by_id, half = tables[kind][1], tables[kind][2]
            obj = by_id.get(oid)
            if obj is None:
                continue
            sp = item.scenePos()
            mx, my = self._vt.to_model(sp.x() + half[0],
                                       sp.y() + half[1])
            obj.x_position = mx
            obj.y_position = my
            self._pos_overrides[(kind, oid)] = (mx, my)
        self._write_positions_to_rows(only)

    def _row_for(self, section_name: str, oid: int) -> dict | None:
        """The file row for `oid` in one section, via a cached id index.

        A selective write-back used to scan every row to find one: O(n) per
        drag settle on a 10,000-element level. The cache is keyed on the
        row list's identity, its length and the identity of its first and
        last row -- enough to catch every append, removal and wholesale
        row replacement (the phase-edit restore deep-copies the list's
        rows in place, keeping list identity and length). A lookup that
        disagrees with the cached row's id rebuilds the index once and
        then falls back to a scan."""
        rbd = self._rbd_ref
        if rbd is None:
            return None
        sec = rbd.sections.get(section_name)
        if sec is None:
            return None

        def build() -> dict[int, dict]:
            key = (id(sec.rows), len(sec.rows),
                   id(sec.rows[0]) if sec.rows else 0,
                   id(sec.rows[-1]) if sec.rows else 0)
            cached = self._row_index_cache.get(section_name)
            if cached is not None and cached[0] == key:
                return cached[1]
            index: dict[int, dict] = {}
            for row in sec.rows:
                rid = _safe_int(row.get("ID"))
                if rid >= 0:
                    index.setdefault(rid, row)
            self._row_index_cache[section_name] = (key, index)
            return index

        row = build().get(oid)
        if row is not None and _safe_int(row.get("ID")) == oid:
            return row
        self._row_index_cache.pop(section_name, None)
        row = build().get(oid)
        if row is not None and _safe_int(row.get("ID")) == oid:
            return row
        # A genuinely misspelt/stale index (or no such row): one scan is
        # correct, and the rebuilt index makes the next lookup cheap.
        return next((r for r in sec.rows
                     if _safe_int(r.get("ID")) == oid), None)

    def _write_positions_to_rows(self,
                                 only: set[tuple[str, int]] | None = None) -> None:
        """The rows take the canvas positions as they are recorded. A bulk
        move (Align, Distribute, Flip, their Undo) left the rows at the old
        place until the next full write-back, so anything reading the rows
        in between -- Issues, a run, Save As .rbd -- saw two layouts."""
        rbd = self._rbd_ref
        if rbd is None:
            return
        sections = {"block": "BLOCK_DATA", "node": "NODE_DATA",
                    "event": "EVENT_DATA", "hier": "HIERARCHY_DATA"}
        live: dict[str, dict[int, Any]] = {
            "block": self._block_items, "node": self._node_items,
            "event": self._event_items, "hier": self._hier_items}
        if only is not None:
            for kind, oid in only:
                section = sections.get(kind)
                if section is None:
                    continue
                xy = self._pos_overrides.get((kind, oid))
                if xy is None or oid not in live[kind]:
                    continue
                row = self._row_for(section, oid)
                if row is None:
                    continue
                row["xPos"], row["yPos"] = _pos(xy[0]), _pos(xy[1])
            return
        for kind, section in sections.items():
            sec = rbd.sections.get(section)
            if sec is None:
                continue
            for row in sec.rows:
                oid = _safe_int(row.get("ID"))
                xy = self._pos_overrides.get((kind, oid))
                if xy is None or oid not in live[kind]:
                    continue
                row["xPos"], row["yPos"] = _pos(xy[0]), _pos(xy[1])

    def view_options(self) -> dict:
        """The view-wide options a saved file carries (see `RbdFile.view`)."""
        from raptor.gui.ui.diagram_items import draw_for, link_routing
        draw_for(self._scene)
        opts = {"link_routing": link_routing(),
                "block_labels": self._block_label_mode()}
        if self.positions_locked:
            # written only when on: an unlocked model stores nothing
            opts["positions_locked"] = "1"
        return opts

    def apply_view_options(self, opts: dict) -> None:
        """Take a file's saved view options. Unknown or missing values leave
        the current setting."""
        from raptor.core.routing import ROUTING_MODES
        from raptor.gui.ui.diagram_items import draw_for, set_link_routing
        mode = opts.get("link_routing")
        if mode in ROUTING_MODES:
            draw_for(self._scene)
            set_link_routing(mode)
        labels = opts.get("block_labels")
        if labels in dict(block_labels.MODES):
            app_settings.set_value("appearance/block_labels", labels)
            self._label_mode_cache = None
        # the lock belongs to the model: one without it opens unlocked
        self.set_positions_locked(opts.get("positions_locked") == "1")

    def write_back_to_rbd(self, rbd: RbdFile):
        rbd.view = self.view_options()
        self.sync_model_positions()
        self._sync_event_hier_positions(rbd)
        self._editor.write_back(rbd, hier_ids=set(self._hier_items))

    def _sync_event_hier_positions(self, rbd: RbdFile) -> None:
        """Event and hierarchy positions live on the canvas items, which
        are movable; the typed objects can lag a direct item move that has
        not been synced yet, so trust the item for every element that has a
        file row, then let the editor write the objects out."""
        for sec_name, objs, items in (
                ("EVENT_DATA", self.events, self._event_items),
                ("HIERARCHY_DATA", self.hiers, self._hier_items)):
            sec = rbd.sections.get(sec_name)
            if sec is None:
                continue
            for row in sec.rows:
                try:
                    oid = int(float(row.get("ID", "-1")))
                except (ValueError, KeyError):
                    continue
                obj, item = objs.get(oid), items.get(oid)
                if obj is None or item is None:
                    continue
                sp = item.scenePos()
                obj.x_position = sp.x() / self._scale + self._origin_x
                obj.y_position = self._flip_base - sp.y() / self._scale
