"""Partial results while a batch runs: what the Charts page can draw from the
runs finished so far.

`PartialPublisher.on_run` is the runner's `on_run` hook (it runs on the
engine's thread: the background worker, or the GUI thread for a foreground
run). It feeds the downtime fold, keeps each run's report row, and now and then
publishes a `PartialResults`: a frozen snapshot that the GUI thread only
reads. The snapshot's lists are tuples and its attribution is a fresh
reduction (`BatchAttribution.partial`), so it shares nothing mutable with the
fold or the engine, and publishing it is one assignment.
"""
from __future__ import annotations

import copy
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

#: The first live charts of a parallel batch wait for a run from every worker,
#: but no longer than this after the first run: one run alone says little.
FIRST_PREVIEW = 5.0

#: Seconds between redraws of a running batch's charts, at least. The first
#: runs to finish are drawn at once; after that a chart that changed every
#: second was hard to read, so the page waits this long between updates.
PARTIAL_REFRESH = 10.0


def year_windows(attribution: dict | None, units: Any,
                 cap_runs: Any) -> dict | None:
    """Year-by-year windows from a partial attribution's outage record, and
    the runs' capacity series when there are any."""
    if not attribution or not str(units or "").lower().startswith("hour"):
        return None
    outages = attribution.get("outages")
    if not outages:
        return None
    try:
        from raptor.api.insight.periods import (
            HOURS_PER_YEAR, PeriodSpec, period_summary,
        )
        generated = float(
            (attribution.get("capacity") or {}).get("generated") or 0.0)
        return period_summary(
            outages, PeriodSpec(HOURS_PER_YEAR),
            capacity_runs=cap_runs if generated > 0 else None,
            generated=generated, rows=True, units=str(units))
    except Exception:  # noqa: BLE001 - a live view must not fail the batch
        return None


class _BatchSnapshot:
    """The first `count` rows of a growing `RunBatch`, for one snapshot.

    Later runs append to the batch on the worker thread; a snapshot made
    before they landed must not grow, and its row objects are loaded on
    demand so the snapshot costs nothing per element."""

    def __init__(self, batch: Any, count: int) -> None:
        self._batch = batch
        self._count = count
        kept = getattr(batch, "tallies", None)
        #: the batch's running totals as they stood at these runs
        self.tallies = (copy.deepcopy(kept)
                        if kept is not None and kept.count == count else None)
        totals = getattr(batch, "totals", None)
        #: ... and the ones the tables are made from
        self.totals = (copy.deepcopy(totals)
                       if totals is not None and totals.count == count else None)

    def __len__(self) -> int:
        return self._count

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self._batch[k] for k in range(*i.indices(self._count))]
        if i < 0:
            i += self._count
        if not 0 <= i < self._count:
            raise IndexError("snapshot run index out of range")
        return self._batch[i]

    def __iter__(self):
        for i in range(self._count):
            yield self[i]

    def compact_rows(self) -> list:
        return self._batch.compact_rows()[:self._count]


@dataclass(frozen=True)
class PartialResults:
    """The runs finished so far, for the Charts page."""

    done: int
    total: int
    #: the runs' `RunReportData`, in run order (read only)
    report_data: Any
    #: the downtime attribution of these runs, or None without an event log
    attribution: dict | None
    units: str = ""
    #: the model as it is being run (the run's own copy; read only)
    rbd: Any = None
    #: the run_needs options this batch is producing (event log, plots,
    #: analyses, importance). Absent/empty when not known, in which case a
    #: chart cannot assume an option is on.
    run_options: dict[str, bool] | None = None
    #: The runs came as their workers finished them, not in run order: an
    #: approximate preview of the batch (see `PartialPublisher.on_early`).
    preview: bool = False
    #: A preview's recorded plots, one thinned series a run.
    ao_runs: tuple = ()
    cap_runs: tuple = ()
    cost_runs: tuple = ()
    #: ... and its year-by-year windows (`year_windows`).
    periods: dict | None = None
    #: The recorded plots and windows above are filled in (a preview's, or a
    #: one-core batch's): the recorded rows need not be read again.
    has_series: bool = False
    #: The Final Results report of these runs, and its notes; None without.
    final_lines: tuple[str, ...] | None = None
    notes: tuple[str, ...] = ()

    @property
    def per_run(self) -> Any:
        """One `raptor.api.run._rd_to_dict` row per run, in run order.

        Built when read, as the final results build theirs: each row carries
        the run's per-block criticality and colour timeline, so keeping a
        second copy beside `report_data` cost memory in step with the model.
        A sequence, not a tuple: the chart builder reads one run at a time."""
        from raptor.api.run import RunRows
        if hasattr(self.report_data, "compact_rows"):
            return RunRows(self.report_data)
        from raptor.api.run import _rd_to_dict
        return tuple(_rd_to_dict(row) for row in self.report_data)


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


class PartialPublisher:
    """Builds `PartialResults` as runs finish, at most so often.

    A snapshot costs a reduction across the runs so far, which grows with
    the batch, so the next one is built no sooner than `MIN_INTERVAL`
    seconds, or `COST_FACTOR` times what the last one cost, after it: the
    batch spends at most about a tenth of its time on them. The first is
    built as soon as a run finishes. Built no more often than the page
    draws them (`PARTIAL_REFRESH`), so no reduction goes unseen.
    """

    #: seconds between snapshots, at least
    MIN_INTERVAL = PARTIAL_REFRESH
    #: and at least this many times the last snapshot's cost
    COST_FACTOR = 9.0

    def __init__(self, publish: Callable[[PartialResults], None], *, total: int,
                 fold: Any = None, units: str = "", rbd: Any = None,
                 run_options: dict[str, bool] | None = None,
                 batch: Any = None, workers: int = 1,
                 stop_check: Callable[[], bool] | None = None,
                 report: Callable[[Any], tuple] | None = None) -> None:
        self._publish = publish
        self.total = int(total or 0)
        self.fold = fold
        self.units = units
        self.rbd = rbd
        self.run_options = dict(run_options or {})
        self._stop_check = stop_check
        self._report = report
        from raptor.api.run import RunBatch
        # The engine's own RunBatch already holds every finished row (the
        # same object it appends to as each run lands): share it rather than
        # spooling a second copy of every run's per-element detail.
        self._rows = batch if batch is not None else RunBatch()
        self._shared = batch is not None
        self._next = 0.0          # monotonic time the next snapshot may be built
        self._published = 0       # runs in the last snapshot
        self._fold_failed = False
        self.workers = max(1, int(workers))
        self._preview = False
        self._series: dict[str, list] = {"ao": [], "cap": [], "cost": []}
        self._has_series = False

    def on_early(self, summary: Any) -> None:
        """One run of a parallel batch, as soon as its worker finished it
        (`raptor.api.insight.live_runs.RunSummary`), in any order. Added
        once; nothing is read again when the next one lands."""
        if not self._preview:
            self._preview = True
            self._next = time.monotonic() + FIRST_PREVIEW
        if self.fold is not None and summary.trial is not None:
            self.fold.add_replayed(summary.trial)
        self.on_series(summary)
        self._rows.append(summary.row)
        if not self._published and len(self._rows) >= min(
                self.workers, self.total or self.workers):
            self._next = 0.0
        self.flush()

    def on_series(self, summary: Any) -> None:
        """One run's recorded plots, already thinned. On its own it is a
        one-core batch's feed, called just before `on_run`."""
        self._has_series = True
        for name, runs in self._series.items():
            runs.extend(getattr(summary, name))

    def on_run(self, done: Any) -> None:
        """One finished run (`raptor.core.engine.runner.RunDone`)."""
        if self.fold is not None:
            self.fold.add(done)
        if done.row is None:
            return                  # an interrupted run: no figures
        if not self._shared:
            # A shared batch was appended by the engine before this hook.
            self._rows.append(done.row)
        self.flush()

    def flush(self) -> None:
        """Publish the runs that landed since the last snapshot, if one is
        due. Call it on the engine's thread between runs as well (its
        progress hook): a parallel batch merges its chunks in order, so
        runs land in bursts, and a burst that began just after a snapshot
        was otherwise not shown until the next burst, minutes later."""
        if len(self._rows) == self._published:
            return
        now = time.monotonic()
        if now < self._next:
            return
        snap = self.snapshot()
        cost = time.monotonic() - now
        self._next = time.monotonic() + max(self.MIN_INTERVAL,
                                            self.COST_FACTOR * cost)
        self._published = snap.done
        self._publish(snap)

    @property
    def next_at(self) -> float:
        """Monotonic time before which no snapshot is built."""
        return self._next

    def snapshot(self) -> PartialResults:
        attribution = None
        # Never start a full reduction once Stop is down: it would keep the
        # worker and the memory it holds busy for exactly the stop latency
        # this check is meant to remove.
        stopping = self._stop_check is not None and self._stop_check()
        if self.fold is not None and not self._fold_failed and not stopping:
            # `partial` itself returns None while there is nothing to draw
            # yet, so anything raised here is a bug: logged with its
            # traceback (once; later snapshots go without), never silenced.
            # It is not re-raised: this runs in the engine's `on_run` hook,
            # and a chart must not fail the batch.
            try:
                attribution = self.fold.partial(units=self.units)
            except Exception:      # noqa: BLE001 - logged, see above
                log.exception("partial downtime attribution failed")
                self._fold_failed = True
        rows = _BatchSnapshot(self._rows, len(self._rows))
        final_lines, notes = None, ()
        if self._report is not None and rows.totals is not None and not stopping:
            try:
                final_lines, notes = self._report(rows)
            except Exception:      # noqa: BLE001 - logged, as above
                log.exception("the tables so far could not be made")
                self._report = None
        return PartialResults(
            done=len(self._rows), total=max(self.total, len(self._rows)),
            report_data=rows,
            attribution=attribution, units=self.units, rbd=self.rbd,
            run_options=dict(self.run_options), preview=self._preview,
            ao_runs=tuple(self._series["ao"]),
            cap_runs=tuple(self._series["cap"]),
            cost_runs=tuple(self._series["cost"]),
            periods=(year_windows(attribution, self.units, self._series["cap"])
                     if self._has_series else None),
            has_series=self._has_series,
            final_lines=final_lines, notes=notes)


class ApplyThrottle:
    """When the GUI thread may draw the next partial result: no sooner than
    `MIN_INTERVAL` seconds, or `COST_FACTOR` times what the last drawing
    cost, after the last one. The first drawing is due at once."""

    MIN_INTERVAL = PARTIAL_REFRESH
    COST_FACTOR = 4.0

    def __init__(self) -> None:
        self._next = 0.0

    @property
    def next_at(self) -> float:
        return self._next

    def due(self) -> bool:
        return time.monotonic() >= self._next

    def done(self, started: float) -> None:
        """Record a drawing that began at monotonic time `started`."""
        now = time.monotonic()
        self._next = now + max(self.MIN_INTERVAL,
                               self.COST_FACTOR * (now - started))
