"""The running batch's *Stop early when* rule.

The window changes `setting` when the user does; the thread that runs the
batch asks `check` at the engine's check points and keeps what it found.
"""
from __future__ import annotations

import logging
from typing import Any


class EarlyStop:
    def __init__(self, setting: dict, asked: int, rows: Any = ()) -> None:
        #: replaced whole, never changed in place: another thread reads it
        self.setting = dict(setting)
        self._rows = rows
        self._asked = asked
        self._met_by: dict | None = None

    def watch(self, rows: Any) -> None:
        """The batch's report rows, which grow as its runs are kept."""
        self._rows = rows

    def _all_rows(self) -> Any:
        return (self._rows.compact_rows()
                if hasattr(self._rows, "compact_rows") else list(self._rows))

    def check(self, _done: int) -> bool:
        from raptor.api.scenarios import reached
        from raptor.gui.widgets.stop_when import precision_of
        setting = self.setting
        if not setting["on"]:
            return False
        try:
            met = reached(self._all_rows(), precision_of(setting)).met
        except Exception:  # noqa: BLE001 - never lose the batch for this
            logging.getLogger(__name__).exception("early stop not checked")
            return False
        if met:
            self._met_by = setting
        return met

    def record(self, metadata: dict, notes: list[str]) -> None:
        """Say in the run's own record that it ended early, and by what."""
        runs = int(metadata.get("enough_after") or 0)
        if not runs or self._met_by is None:
            self._record_missed(metadata, notes)
            return
        rule = self._met_by
        ended = {"runs": runs, "asked": self._asked, **rule}
        ended.pop("on")
        metadata["ended_early"] = ended
        manifest = metadata.get("manifest")
        if isinstance(manifest, dict):
            metadata["manifest"] = {**manifest, "ended_early": ended,
                                    "stop_when": dict(rule)}
        notes.append(
            f"Note: the run ended early, after {runs:,} of {self._asked:,} trials: "
            f"{_target(rule, 'was')}.")

    def _record_missed(self, metadata: dict, notes: list[str]) -> None:
        """The whole batch ran and the target was still not met: say so, and
        how many runs it would take."""
        from raptor.api.scenarios import reached
        from raptor.gui.widgets.stop_when import precision_of
        rule = self.setting
        if not rule["on"] or metadata.get("stopped"):
            return
        now = reached(self._all_rows(), precision_of(rule))
        if now.met:
            return
        metadata["precision_missed"] = {"runs": now.runs,
                                        "needed": now.runs_needed or 0}
        text = (f"Note: all {now.runs:,} trials ran before "
                f"{_target(rule, 'was')}.")
        if now.relative is not None:
            text += f" It reached ± {100 * now.relative:.3g} %."
        if now.runs_needed:
            text += f" The target needs about {now.runs_needed:,} trials."
        notes.append(text)


def _target(rule: dict, verb: str) -> str:
    from raptor.gui.widgets.stop_when import METRICS
    return (f"{dict(METRICS)[rule['metric']].lower()} {verb} within "
            f"± {100 * rule['within']:g} % at {100 * rule['confidence']:.0f} % "
            "confidence")
