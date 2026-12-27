"""What a worker tells the app about a run the moment it finishes.

A parallel batch merges its results in chunk order, so the first ones can be
many minutes away. The live charts do not need that order: each worker
summarises a finished run (`RunSummariser`) and the app adds the summaries as
they arrive. The work of reading a run (replaying its log, thinning its
recorded plots) is done in the worker, once.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

#: Points kept of each run's recorded plots, in all the runs together and in
#: one run at most and at least: a live chart of 10,000 runs needs fewer from
#: each than one of 100.
SERIES_POINTS = 240_000
MOST_POINTS = 240
FEWEST_POINTS = 40


def points_per_run(runs: int) -> int:
    return max(FEWEST_POINTS, min(MOST_POINTS, SERIES_POINTS // max(1, runs)))


@dataclass
class RunSummary:
    """One finished run, ready to add to a live view."""

    row: Any                                  # its `RunReportData`
    trial: Any = None                         # its `TrialAttribution`
    ao: list[dict[str, Any]] = field(default_factory=list)
    cap: list[dict[str, Any]] = field(default_factory=list)
    cost: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class SummaryFactory:
    """Makes a worker's `RunSummariser`; plain data, so it can be sent."""

    start_stats: float = 0.0
    attribution: bool = True
    capacity: bool = True
    points: int = MOST_POINTS

    def __call__(self, rbd: Any) -> RunSummariser:
        return RunSummariser(rbd, self)


class RunSummariser:
    def __init__(self, rbd: Any, options: SummaryFactory) -> None:
        self.options = options
        self._phases: Any = None
        self._paths: Any = None
        self._capacity: Any = None
        if options.attribution:
            from raptor.api.insight.attribution import model_phases
            from raptor.api.insight.outage_holder import SystemPaths
            self._phases = model_phases(rbd)
            self._paths = SystemPaths(rbd)
            if options.capacity:
                from raptor.api.insight.capacity_attribution import CapacityFold
                fold = CapacityFold(rbd)
                self._capacity = fold if fold.enabled else None

    def summarise(self, row: Any, logs: list[Any], cap_lines: list[str] | None,
                  ao_rows: list[str], cost_rows: list[str]) -> RunSummary:
        from raptor.api.insight.cost_series import parse_cost_lines
        from raptor.api.series import parse_ao_lines, parse_capacity_lines
        points = self.options.points
        return RunSummary(
            row=row, trial=self._trial(logs, cap_lines),
            ao=parse_ao_lines(ao_rows, max_points=points) if ao_rows else [],
            cap=(parse_capacity_lines(cap_lines, max_points=points)
                 if cap_lines else []),
            cost=parse_cost_lines(cost_rows) if cost_rows else [])

    def _trial(self, logs: list[Any], cap_lines: list[str] | None) -> Any:
        if not self.options.attribution or not logs:
            return None
        from raptor.api.insight.attribution import attribute_trial
        track = (self._capacity.track(cap_lines)
                 if self._capacity is not None else None)
        return attribute_trial(logs, self.options.start_stats, track,
                               self._phases, self._paths)


class ReportSoFar:
    """Makes the Final Results report of the runs finished so far. The model
    is loaded once, at the first snapshot."""

    def __init__(self, rbd: Any) -> None:
        self._rbd = rbd
        self._model: Any = None
        self._date = time.ctime()

    def __call__(self, rows: Any) -> tuple[tuple[str, ...], tuple[str, ...]]:
        from raptor.core.engine.load import load_model
        from raptor.core.engine.runner import final_report_of
        if self._model is None:
            self._model = load_model(self._rbd)
        notes: list[str] = []
        lines = final_report_of(rows, self._model, self._rbd.file_name,
                                self._date, notes_sink=notes)
        return tuple(lines), tuple(notes)
