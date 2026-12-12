"""Quick Add and the block library: placing and refreshing whole blocks.

Expects on `self`: the model reference, the item tables, the undo stack and
the host's block-row builder."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QPointF

from raptor.gui.ui.qtcompat import req
from raptor.gui.ui.diagram_commands import AddCmd, LibUpdateCmd
from raptor.gui.ui.diagram_common import BLOCK_H, BLOCK_W, _safe_int

if TYPE_CHECKING:
    from PySide6.QtWidgets import QGraphicsView as _Base
else:
    _Base = object


class QuickAddMixin(_Base):
    """Quick Add and the block library: placing and refreshing whole blocks."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy).
        LIBRARY_UPDATE_COLS: tuple[str, ...]
        _block_items: dict[int, Any]
        _rbd_ref: Any  # really raptor.core.fileio.rbd.RbdFile | None
        _stack: Any
        blocks: dict[int, Any]
        has_model: bool
        def _new_block_row(self, name: str, x: float, y: float,
                           *, bid: int) -> dict: ...
        def scene_to_model(self, scene_pos: QPointF) -> tuple[float, float]: ...

    def show_quick_add(self, at_scene: Any = None) -> None:
        """Open the Quick Add popup at the cursor or a scene point."""
        # `_rbd_ref` holds the empty placeholder after File > Close, so it
        # is not enough to test for None: `has_model` is the "a document is
        # open" flag (set by load_rbd, cleared with the placeholder).
        if self._rbd_ref is None or not getattr(self, "has_model", False):
            return
        from PySide6.QtGui import QCursor
        from raptor.gui.ui.quick_add import QuickAdd
        local = self.viewport().mapFromGlobal(QCursor.pos())
        if not self.viewport().rect().contains(local):
            # From the ribbon: open under the selected block (its patterns
            # are what the popup offers), not over it at the centre.
            chosen = [item for bid, item in self._block_items.items()
                      if bid != 0 and item.isSelected()]
            if len(chosen) == 1:
                rect = chosen[0].sceneBoundingRect()
                local = self.mapFromScene(rect.left(), rect.bottom() + 8.0)
            if not self.viewport().rect().contains(local):
                local = self.viewport().rect().center()
        scene = (at_scene if at_scene is not None
                 else self.mapToScene(local))
        global_pos = self.viewport().mapToGlobal(local)
        popup = getattr(self, "_quick_add", None)
        if popup is None or not popup.isVisible():
            popup = QuickAdd(self)
            self._quick_add = popup
        popup.show_at(global_pos, scene)

    def add_block_from_template(self, row: dict, at_model=None) -> int:
        """Insert a library template as a new block (fresh id, undoable,
        placed at `at_model` or near the viewport centre). Returns the
        new block id."""
        if at_model is None:
            at_model = self.scene_to_model(
                self.mapToScene(self.viewport().rect().center()))
        ids = self._add_template_rows([row], [at_model], "Add block")
        return ids[0] if ids else 0

    def add_blocks_from_templates(self, rows: list[dict],
                                  centre: QPointF) -> list[int]:
        """Insert several library templates as new blocks, laid out in a
        grid (at most four across) around the scene point `centre`, as one
        undo step and one pass of the input-rule gate. Returns the new
        block ids (empty if the edit was refused)."""
        if not rows:
            return []
        across = min(len(rows), 4)
        step_x, step_y = BLOCK_W + 40.0, BLOCK_H + 30.0
        down = -(-len(rows) // across)
        spots = []
        for i in range(len(rows)):
            col, line = i % across, i // across
            spots.append(self.scene_to_model(QPointF(
                centre.x() + (col - (across - 1) / 2.0) * step_x,
                centre.y() + (line - (down - 1) / 2.0) * step_y)))
        return self._add_template_rows(
            rows, spots, "Add block" if len(rows) == 1
            else f"Add {len(rows)} blocks")

    def _add_template_rows(self, rows: list[dict], spots: list,
                           text: str) -> list[int]:
        """The template columns laid over a fresh block's full row (a library
        carries failure, repair, LDT and dependency data only; the rest of a
        block is the Block Defaults), added by one command. The input-rule
        gate checks the whole add once, and refuses it as a whole."""
        # The lowest free ids (gaps left by deleted blocks and ids held at
        # other levels are skipped), found in one pass over the rows.
        rbd = req(self._rbd_ref)
        used = set(self.blocks)
        for r in rbd.sections["BLOCK_DATA"].rows:
            used.add(_safe_int(r.get("ID")))
        new_ids: list[int] = []
        nid = 1
        while len(new_ids) < len(rows):
            if nid not in used:
                new_ids.append(nid)
            nid += 1
        new_rows = []
        for bid, tpl, (mx, my) in zip(new_ids, rows, spots):
            full = self._new_block_row(tpl.get("blockName", ""), mx, my,
                                       bid=bid)
            for col, val in tpl.items():
                if col not in ("blockName", "ID", "ParentId", "xPos", "yPos"):
                    full[col] = val
            new_rows.append(full)
        cmd = AddCmd(self, "block", new_rows)
        cmd.setText(text)
        before = len(rbd.sections["BLOCK_DATA"].rows)
        self._stack.push(cmd)
        if len(rbd.sections["BLOCK_DATA"].rows) == before:
            return []                  # the gate refused it
        return new_ids

    def update_blocks_from_library(self, templates: list[dict]) -> int:
        """Overwrite the F/R distribution+param+stream columns of every
        block whose name matches a template (Raptor 7's monthly data
        update). One undo step restores both the file rows and the
        typed objects. Returns blocks changed."""
        by_name = {t["row"].get("blockName", ""): t["row"]
                   for t in templates}
        sec = req(self._rbd_ref).sections.get("BLOCK_DATA")
        if sec is None:
            return 0
        entries: list[tuple[int, int, dict, dict]] = []
        for idx, r in enumerate(sec.rows):
            try:
                if int(float(r.get("ID", "0"))) == 0:
                    continue
            except (TypeError, ValueError):
                continue
            template = by_name.get(r.get("blockName", ""))
            if template is None:
                continue
            old_cols = {c: r.get(c, "") for c in self.LIBRARY_UPDATE_COLS}
            new_cols = {c: template.get(c, old_cols[c])
                        for c in self.LIBRARY_UPDATE_COLS}
            if old_cols != new_cols:
                entries.append((idx, _safe_int(r.get("ID")),
                                old_cols, new_cols))
        if not entries:
            return 0
        self._stack.push(LibUpdateCmd(self, sec, entries))
        return len(entries)
