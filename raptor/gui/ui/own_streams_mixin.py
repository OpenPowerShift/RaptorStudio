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

There are 49 pairs; blocks after that use the common stream. The rules
live in `raptor.core.edit.own_streams`.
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


def _reuse_note(shared: int, pairs: int) -> str:
    return (f"{shared} block(s) use the common stream "
            f"(there are {pairs} pairs)")


def _on_shared_stream(blocks, plan=None) -> int:
    """How many blocks draw from a System stream once *plan* is applied."""
    plan = plan or {}
    return sum(1 for bid, fail, repair in blocks
               if max(plan.get(bid, (fail, repair))) > own_streams.SYSTEM_BASE)


def _plan_changes(blocks, in_use, sys_streams):
    """The plan with every block that would not actually change removed,
    and how many of `blocks` are left on the common stream.

    `plan_all` returns entries for blocks that are on the common stream
    already (a repeated run past the 49 pairs); asking about those would
    promise work that the apply step then skips. `in_use` is every stream
    drawn from outside `blocks`: events, and blocks on other levels.
    """
    plan, _shared = own_streams.plan_all(blocks, in_use, sys_streams)
    current = {bid: (fail, repair) for bid, fail, repair in blocks}
    plan = {bid: pair for bid, pair in plan.items()
            if current.get(bid) != pair}
    return plan, _on_shared_stream(blocks, plan)


def _scope_line(label: str, count: int, reused: int) -> str:
    sharing = f", {reused} on the common stream" if reused else ""
    return f"{label}: {count} block(s) change{sharing}."


def _no_plan_message(blocks) -> str:
    """What to say when there is nothing left to change.

    Past the 49-pair capacity some blocks stay on the common stream; saying
    "every block already has separate streams" would be false (#460)."""
    still = _on_shared_stream(blocks)
    if still:
        return (f"No further separation is possible; {still} block(s) still "
                "use the common stream")
    return "Every block already has separate random streams"


def _confirmation_text(level_count: int, level_reused: int, pairs: int, *,
                       all_count: int | None = None,
                       all_reused: int = 0,
                       block_count: int = 0,
                       level_total: int = 0) -> str:
    """The confirmation, with the work and stream-pair counts (#460)."""
    lines = [
        "Give every block that shares a random stream a failure and repair "
        "stream of its own?",
        "",
    ]
    if all_count is not None:
        lines.append(
            f"This model has {block_count} block(s) across "
            f"{level_total} hierarchy level(s); there are {pairs} stream "
            "pairs.")
        lines.append(_scope_line("In all hierarchies", all_count, all_reused))
        lines.append(_scope_line("On this level only", level_count,
                                 level_reused))
    else:
        sharing = (f", so {level_reused} will use the common stream"
                   if level_reused else
                   ", enough for every changing block to have its own")
        lines.append(f"{level_count} block(s) will change; there are "
                     f"{pairs} stream pairs{sharing}.")
    lines += ["", "Results will change and will no longer match the model's "
              "previous numbers. The saved assignment is ordinary block "
              "data, so Raptor 7 reproduces it. Undo puts the streams back."]
    return "\n".join(lines)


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

    def _give_blocks_own_streams(self) -> None:  # noqa: C901, PLR0912
        """Data ▸ Bulk Edit ▸ Separate Streams: write them into the model."""
        if self._rbd is None:
            return
        view = self._diagram_dock.view
        current_blocks = [(bid, int(b.fail_stream), int(b.repair_stream))
                          for bid, b in sorted(view.blocks.items())]
        # A pair used on another level is not free for this one: two blocks
        # on one pair draw the same numbers.
        elsewhere = [s for bid, fail, repair in self._all_model_blocks()
                     if bid not in view.blocks for s in (fail, repair)]
        in_use = self._all_model_events() + elsewhere
        sys_streams = sys_streams_of(self._rbd)

        # A model with hierarchies usually wants the whole model done at
        # once: one level at a time leaves the later ones no pairs.
        hiers = (getattr(self._rbd, "sections", {}) or {}).get(
            "HIERARCHY_DATA")
        hier_rows = list(hiers.rows) if hiers is not None else []
        has_hierarchies = bool(hier_rows)

        # Plan before asking (#460): the dialog can only state what will
        # happen, and a run with nothing to change must not ask at all.
        level_plan, level_reused = _plan_changes(
            current_blocks, in_use, sys_streams)
        all_blocks: list[tuple[int, int, int]] = []
        all_plan: dict[int, tuple[int, int]] = {}
        all_reused = 0
        if has_hierarchies:
            all_blocks = self._all_model_blocks()
            all_plan, all_reused = _plan_changes(
                all_blocks, self._all_model_events(), sys_streams)
            if not all_plan:
                self._statusbar.showMessage(
                    _no_plan_message(all_blocks), 8000)
                return
        elif not level_plan:
            self._statusbar.showMessage(
                _no_plan_message(current_blocks), 8000)
            return

        pairs = own_streams.capacity(sys_streams)
        from raptor.gui.ui import dialogs
        if has_hierarchies:
            answer, all_hierarchies = dialogs.question_box_with_check(
                self, "Separate Random Streams",
                _confirmation_text(
                    len(level_plan), level_reused, pairs,
                    all_count=len(all_plan), all_reused=all_reused,
                    block_count=len(all_blocks),
                    level_total=len(hier_rows)),
                check_text="In all hierarchies",
                check_default=True,
                yes_text="Separate the streams", no_text="Cancel")
            if not answer:
                return
            if all_hierarchies:
                plan, reused = all_plan, all_reused
            else:
                plan, reused = level_plan, level_reused
                if not plan:
                    self._statusbar.showMessage(
                        _no_plan_message(current_blocks), 8000)
                    return
        else:
            if not dialogs.question_box(
                    self, "Separate Random Streams",
                    _confirmation_text(len(level_plan), level_reused, pairs),
                    yes_text="Separate the streams", no_text="Cancel"):
                return
            plan, reused = level_plan, level_reused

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
            f"No stream pairs left: {_reuse_note(count, pairs)}",
            10000)
