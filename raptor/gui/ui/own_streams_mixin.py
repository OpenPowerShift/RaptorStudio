"""Give blocks separate random streams (#292).

Every block shares System stream C (203) by default, as in Raptor 7.
Three places give blocks failure and repair streams of their own:

* **Data ▸ Bulk Edit ▸ Separate Streams** writes them into the model now
  (one undo step) -- for a model that should keep them, say to hand on.
* **Preferences ▸ Working ▸ New blocks**, a remembered setting that
  `diagram_commands.AddCmd` reads when a block is added, pasted or
  duplicated -- a design habit, so it is not on the ribbon.
* **Run panel ▸ More options ▸ Streams** separates them for the run only,
  on the engine's copy (`own_streams.separated_for_run`); the model is not
  edited.

There are 49 pairs; after that the least-used are reused. The rules live
in `raptor.core.edit.own_streams`.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from raptor.core.edit import own_streams
from raptor.gui.ui import settings

#: The remembered toggle (see `settings.DEFAULTS`).
NEW_BLOCKS_KEY = "model/own_streams_new_blocks"

if TYPE_CHECKING:
    from PySide6.QtGui import QAction

    class _Base:
        _diagram_dock: Any
        _own_streams_action: QAction
        _rbd: Any
        _statusbar: Any
else:
    _Base = object


def sys_streams_of(rbd: Any) -> tuple[int, ...]:
    """The model's System streams A..K (its SysStreamsArray)."""
    sec = getattr(rbd, "sections", {}).get("SYSTEM_DATA") if rbd else None
    row = sec.rows[0] if sec is not None and sec.rows else {}
    return own_streams.parse_sys_streams(row.get("SysStreamsArray"))


def _reuse_note(reused: int, pairs: int) -> str:
    return (f"{reused} block(s) share a stream pair with another block "
            f"(there are {pairs} pairs)")


def _row_int(value: Any) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return 0


class OwnStreamsMixin(_Base):
    """MainWindow's separate-streams command and new-block setting."""

    def _all_model_blocks(self) -> list[tuple[int, int, int]]:
        """Every block in the model, at every hierarchy level."""
        sec = (getattr(self._rbd, "sections", {}) or {}).get("BLOCK_DATA")
        out: list[tuple[int, int, int]] = []
        for row in (sec.rows if sec is not None else []):
            bid = _row_int(row.get("ID"))
            if bid:
                out.append((bid, _row_int(row.get("FStream")),
                            _row_int(row.get("RStream"))))
        return sorted(out)

    def _all_model_events(self) -> list[int]:
        """Every event's failure stream, at every hierarchy level."""
        sec = (getattr(self._rbd, "sections", {}) or {}).get("EVENT_DATA")
        return [_row_int(row.get("failStream"))
                for row in (sec.rows if sec is not None else [])]

    def _give_blocks_own_streams(self) -> None:
        """Data ▸ Bulk Edit ▸ Separate Streams: write them into the model."""
        if self._rbd is None:
            return
        view = self._diagram_dock.view
        current_blocks = [(bid, int(b.fail_stream), int(b.repair_stream))
                          for bid, b in sorted(view.blocks.items())]
        current_events = [int(e.fail_stream) for e in view.events.values()]
        sys_streams = sys_streams_of(self._rbd)

        # A model with hierarchies usually wants the whole model done at
        # once: planning one level at a time restarts from scratch and
        # hands the next level the same pairs again.
        hiers = (getattr(self._rbd, "sections", {}) or {}).get(
            "HIERARCHY_DATA")
        hier_rows = list(hiers.rows) if hiers is not None else []
        has_hierarchies = bool(hier_rows)
        all_hierarchies = False
        if has_hierarchies:
            blocks = self._all_model_blocks()
            events = self._all_model_events()
            from raptor.gui.ui import dialogs
            answer, all_hierarchies = dialogs.question_box_with_check(
                self, "Separate Random Streams",
                f"Give every block that shares a random stream a failure "
                f"and repair stream of its own?\n\n"
                f"This model has {len(blocks)} block(s) across "
                f"{len(hier_rows)} hierarchy level(s). Results will change "
                f"and will no longer match Raptor 7's. Undo puts the "
                f"streams back.",
                check_text="In all hierarchies",
                check_default=True,
                yes_text="Separate the streams", no_text="Cancel")
            if not answer:
                return
            if not all_hierarchies:
                blocks, events = current_blocks, current_events
        else:
            blocks, events = current_blocks, current_events
            text = ("Give every block that shares a random stream a failure "
                    "and repair stream of its own?\n\nResults will change "
                    "and will no longer match Raptor 7's. Undo puts the "
                    "streams back.")
            from raptor.gui.ui import dialogs
            if not dialogs.question_box(
                    self, "Separate Random Streams", text,
                    yes_text="Separate the streams", no_text="Cancel"):
                return

        plan, reused = own_streams.plan_all(blocks, events, sys_streams)
        # Past 49 blocks the shared pairs are planned again, onto the same
        # pairs: leave out what would not change, so a second run says
        # there is nothing to do instead of asking and adding an empty undo
        # step.
        current = {bid: (fail, repair) for bid, fail, repair in blocks}
        plan = {bid: pair for bid, pair in plan.items()
                if current.get(bid) != pair}
        if not plan:
            self._statusbar.showMessage(
                "Every block already has separate random streams", 8000)
            return
        pairs = own_streams.capacity(sys_streams)
        view._stack.beginMacro("Separate random streams")
        try:
            for bid, (fail, repair) in plan.items():
                if bid in view.blocks:
                    view.set_block_stream(bid, "F", fail)
                    view.set_block_stream(bid, "R", repair)
                else:
                    def change(block_id=bid, f=fail, r=repair) -> bool:
                        view.set_block_stream(block_id, "F", f)
                        view.set_block_stream(block_id, "R", r)
                        return True
                    view.edit_off_level("block", bid, change,
                                        "Separate random streams")
        finally:
            view._stack.endMacro()
        self._statusbar.showMessage(
            f"{len(plan)} block(s) now have separate random streams"
            + (f"; {_reuse_note(reused, pairs)}" if reused else ""), 10000)

    def _set_own_streams_for_new_blocks(self, on: bool) -> None:
        """Preferences ▸ Working ▸ New blocks (remembered per user)."""
        settings.set_value(NEW_BLOCKS_KEY, bool(on))
        self._diagram_dock.view.own_streams_for_new_blocks = bool(on)

    def _init_own_streams_toggle(self) -> None:
        """Hand the remembered new-block setting to the canvas."""
        on = settings.get_bool(NEW_BLOCKS_KEY, False)
        view = self._diagram_dock.view
        view.own_streams_for_new_blocks = on
        view.streams_reused.connect(self._on_streams_reused)

    def _on_streams_reused(self, count: int) -> None:
        pairs = own_streams.capacity(sys_streams_of(self._rbd))
        self._statusbar.showMessage(
            f"New block streams rolled over: {_reuse_note(count, pairs)}",
            10000)
