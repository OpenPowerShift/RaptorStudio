"""Run a model: the multi-run loop, the parallel batch and the report run.

`run_simulation` ports `StartEngine`'s main run loop: it loads the model once and
drives one `driver.SingleRunDriver` per run, or splits the batch
across worker processes (`_run_chunk_worker`). `run_simulation_with_reports`
runs it and builds the End-of-Run report as each run finishes and the Final
Results report at the end.
"""
from __future__ import annotations

import logging
import os as _os
import queue as _queue
import shutil as _shutil
import tempfile as _tempfile
import time
from collections.abc import Callable
from itertools import accumulate
from typing import Any, NamedTuple

from raptor.core.engine.load import load_model, resolve_defer_trigger
from raptor.core.engine.driver import (
    EngineCtx, SingleRunDriver, _streams_of, build_engine_ctx, build_run_streams, count_stream_draws,
)
from raptor.core.engine.errors import RunAborted, SkipRun, StreamBudgetExceeded
from raptor.core.engine.reporting import RunReportData
from raptor.core.engine.reports import build_end_of_run_report, build_final_results_report
from raptor.core.engine.sim_details import NamedRandomGen, SimDetailsRecorder
from raptor.core.fileio.rbd import RbdFile
from raptor.core.scheduler import Scheduler

log = logging.getLogger(__name__)

#: Multiprocessing start method for parallel batches (`num_workers > 1`).
#: "spawn" is required because the GUI starts batches from a live Qt event
#: loop and forking a process that owns a QApplication kills the workers.
#: Overridable via `RAPTOR_MP_CONTEXT` for test harnesses.
MP_CONTEXT = _os.environ.get("RAPTOR_MP_CONTEXT", "spawn")


#: Work chunks in a parallel batch, whatever the number of workers. Each
#: chunk has its own random-stream segment, so the split decides the
#: numbers: it used to be 8 per worker, so the same model gave different
#: answers on a 4-core and an 8-core machine, and changed when the GUI's
#: Cores box did. A fixed count makes every parallel run of a model agree
#: (one worker still runs the sequential path, which matches Raptor 7).
#: More chunks also mean steadier progress and load balancing, at the cost
#: of one engine-context rebuild (parse the .rbd, build the model) each.
#: The availability plot's column header, written once per file.
AO_HEADER = "SimulationTime        Ao        Green     Yellow    Red       Interval"

_PARALLEL_CHUNKS = max(1, int(
    _os.environ.get("RAPTOR_PARALLEL_CHUNKS", "64")))


class RunDone(NamedTuple):
    """One finished run, handed to `run_simulation`'s private `_on_run` hook
    in run order (a parallel batch hands them over as each chunk is merged,
    which is chunk order, so the order never depends on which worker
    finished first).

    `position` is the run's place among the runs kept (sequential: the
    engine's run index, which a skipped run leaves a gap in). `row` is the
    run's `RunReportData` (None for `interrupted`: a run Stop
    abandoned part-way, whose event log `keep_partial_logs` kept). `logs` is
    the run's event log (empty when `collect_logs` is off); `cap_lines` its
    capacity-file rows without the header or the End_of_Run marker (None for
    a model with no capacity).
    """
    position: int
    row: RunReportData | None
    logs: list[str]
    cap_lines: list[str] | None
    interrupted: bool = False


def final_report_of(report_data: Any, model: Any, file_name: str, date: str, *,
                    notes_sink=None, random_draws=None) -> list[str]:
    """The Final Results report of the runs in `report_data`: the whole
    batch's at its end, or a running one's so far for a live view."""
    summary = getattr(report_data, "totals", None)
    rows = (report_data.compact_rows()
            if hasattr(report_data, "compact_rows") else report_data)
    return build_final_results_report(
        rows, model.blocks_by_id, file_name, model.run_length, date,
        termination_type=model.termination_type, notes_sink=notes_sink,
        # Source's `StatsReset` global (Raptor 7, sticky once
        # ResetAllStatistics ever fired): a run whose StatsStartTime is
        # non-zero had an in-run reset. Relabels Term1/Term2 rows and adds the
        # footer. `summary` folds the per-element tables as the runs land.
        stats_reset=any(rd.stats_start_time > 0.0 for rd in rows),
        start_stats=model.stats_start_time,
        random_draws=random_draws, summary=summary,
    )


class _RunFold:
    """The End-of-Run report, built one run at a time as each run finishes.

    It used to be built in a loop over every run after the batch, which was
    most of the wait at the end of a big batch. Each run's block needs only
    that run's `RunReportData` and the model's (static) block names, so
    emitting it as the run lands gives the same text. The Final Results
    report still reads every run at the end (`finish`): its statistics are
    reduced once, by the unchanged code.

    The block names come from a fresh `load_model`, as the end-of-batch loop
    did, loaded at the first run so a big model's set-up is not delayed.
    """

    def __init__(self, rbd_file: RbdFile, report_date: str, emit) -> None:
        self._rbd_file = rbd_file
        self._emit = emit
        self._model: Any = None
        self.report_date = report_date
        # Port of Raptor 7's own "End_Of_Run Report for "+header+
        # "  "+Date header line, written once before the per-run blocks (unlike
        # Final_Results, which gets its own header from
        # `build_final_results_report`).
        emit([f"End_Of_Run Report for {rbd_file.file_name}  {report_date}", ""])

    @property
    def model(self):
        if self._model is None:
            self._model = load_model(self._rbd_file)
        return self._model

    def add(self, done: RunDone) -> None:
        if done.row is not None:
            self._emit(build_end_of_run_report(done.row, self.model.blocks_by_id))

    def finish(self, report_data: list[RunReportData], *, notes_sink=None,
               random_draws=None) -> list[str]:
        return final_report_of(
            report_data, self.model, self._rbd_file.file_name, self.report_date,
            notes_sink=notes_sink, random_draws=random_draws)


def check_chunk_draw_budget(max_draws: int, stride: int) -> None:
    """Raise `StreamBudgetExceeded` when a chunk drew `max_draws` from one
    stream and its segment (the `stride` to the next chunk) holds fewer."""
    if max_draws > stride:
        raise StreamBudgetExceeded(
            f"a parallel chunk drew {max_draws:,} numbers from one random stream but its segment holds "
            f"{stride:,}, so it overlapped the next chunk and the runs are not independent. "
            "Run fewer replications at once, or run sequentially (one worker).")


def negative_draw_total(streams) -> int:
    """Draws clamped to 0.000001 so far, over every distinct underlying generator (the `/sd` and
    counting wrappers hold the real one in `.rng`)."""
    seen: dict[int, object] = {}
    for g in streams:
        while hasattr(g, "rng"):
            g = g.rng
        seen[id(g)] = g
    return sum(getattr(g, "negative_draws", 0) for g in seen.values())


#: Set in each pool worker (`_init_chunk_worker`): a shared flag a worker
#: raises when one of its runs hits the anti-runaway bound.
_RUNAWAY_FLAG = None
#: Set in each pool worker: a shared count of finished runs, bumped after
#: every run so the parent can show progress between chunk merges.
_RUNS_DONE = None
#: Set in each pool worker: raised by the parent on Stop. A worker checks it
#: between runs and returns the runs it has finished instead of the whole chunk.
_STOP_FLAG = None
#: Set in each pool worker: a shared semaphore of "run permits". A worker
#: holds one while it simulates a run, so at most as many runs execute at
#: once as there are permits. The parent takes permits out of circulation to
#: lower the number of busy cores while a batch is running, and puts them back
#: to raise it again (see `_set_concurrency`).
_PERMITS = None


#: The one unrun model this worker process has loaded, with the key it was
#: loaded for. A batch is split into up to 64 chunks and each chunk used to
#: parse and load the model again; now the first chunk loads it and every
#: chunk (that one included) runs on a copy, so set-up is paid once per
#: worker. The template itself is never run.
_TEMPLATE: tuple[tuple[str, str], object] | None = None


def _model_template(rbd, rbd_text: str, defer_trigger: str):
    """This worker's unrun model for `rbd_text` (loaded on first use)."""
    global _TEMPLATE
    import hashlib
    key = (hashlib.sha1(rbd_text.encode("utf-8")).hexdigest(), defer_trigger)
    if _TEMPLATE is None or _TEMPLATE[0] != key:
        _TEMPLATE = (key, load_model(
            rbd, defer_trigger=resolve_defer_trigger(rbd, defer_trigger)))
    return _TEMPLATE[1]


#: Where a worker puts each finished run's summary (`_EarlyRuns`), when the
#: caller asked to hear of runs before their chunk is merged.
_EARLY_QUEUE: Any = None


class _RowTee:
    """A plot sink that also keeps the current run's own rows, so a worker
    can summarise a run without reading its spool back."""

    def __init__(self, sink: Any) -> None:
        self._sink = sink
        self._rows: list[str] = []

    def append(self, row: str) -> None:
        self._sink.append(row)
        self._rows.append(row)

    def extend(self, rows) -> None:
        rows = list(rows)
        self._sink.extend(rows)
        self._rows.extend(rows)

    def __len__(self) -> int:
        return len(self._sink)

    def take(self) -> list[str]:
        rows, self._rows = self._rows, []
        return rows


class _EarlyRuns:
    """Hands each finished run's summary to the parent as the run ends.

    Results are merged in chunk order, because the order decides the
    numbers; on a big batch the first chunk is hundreds of runs, so a live
    view fed from the merge had nothing to show for many minutes. This is a
    second, unordered path for such a view only: nothing in it reaches the
    results. `factory(rbd)` (picklable) gives the object whose
    `summarise(row, logs, cap_lines, ao_rows, cost_rows)` makes the summary.
    """

    def __init__(self, factory: Callable[[Any], Any], rbd: Any) -> None:
        self._maker = factory(rbd)

    def send(self, *run: Any) -> None:
        if _EARLY_QUEUE is not None:
            _EARLY_QUEUE.put(self.summarise(*run))

    def summarise(self, *run: Any) -> Any:
        return self._maker.summarise(*run)


def _init_chunk_worker(flag, runs_done=None, stop=None, permits=None,
                       early=None) -> None:
    global _RUNAWAY_FLAG, _RUNS_DONE, _STOP_FLAG, _PERMITS, _EARLY_QUEUE
    _EARLY_QUEUE = early
    if early is not None:
        # A worker must be able to leave with summaries nobody will read.
        early.cancel_join_thread()
    _RUNAWAY_FLAG = flag
    _RUNS_DONE = runs_done
    _STOP_FLAG = stop
    _PERMITS = permits
    # A worker outlives a parent that dies without cleaning up (a crash, or
    # `os._exit`) and would run its chunk to the end on a core nobody is
    # using; it checks on the parent and leaves with it.
    import threading
    parent = _os.getppid()

    def _watch() -> None:
        while _os.getppid() == parent:
            time.sleep(1.0)
        _os._exit(0)
    threading.Thread(target=_watch, daemon=True).start()


#: Longest the parent reads run summaries before it looks at chunks again.
_EARLY_SECONDS = 0.25

#: How long Stop waits for in-flight chunks to hand back their finished runs
#: (a worker answers after the run it is in the middle of).
_STOP_GRACE_SECONDS = 15.0


def _set_concurrency(permits, held: int, pool_size: int, wanted) -> int:
    """Move the number of permits the parent holds toward the level that
    leaves `wanted` runs able to execute at once; returns the new `held`.

    A pool of `pool_size` workers starts with `pool_size` permits in
    circulation. The parent holds `pool_size - wanted` of them, so only
    `wanted` workers can be inside a run. Taking a permit waits (briefly)
    for a worker to finish its current run, so a reduction lands within one
    run; giving permits back is immediate. Only the number of runs executing
    at once changes: every chunk still runs start to finish in its own
    random-number stream, so the results do not depend on it."""
    target = pool_size - max(1, min(int(wanted), pool_size))
    while held > target:
        permits.release()
        held -= 1
    while held < target:
        if not permits.acquire(timeout=0.05):
            break
        held += 1
    return held


def _run_chunks_in_pool(mp_ctx, payloads, workers, merge, runs, *,
                        progress=None, stop_check=None, pause_check=None,
                        metadata_sink=None, worker_limit=None,
                        on_early=None, enough_check=None) -> None:
    """Run the chunks on `workers` processes, merging results in chunk
    order (the order decides the numbers, so it never depends on which
    worker finished first).

    At most `workers` chunks are in flight, so the batch can be steered as
    it goes: Stop (`stop_check`, or `progress` raising `RunAborted`) kills
    the workers and keeps every run already finished, including the runs of a
    chunk still in flight (each worker hands back what it has done); Pause
    (`pause_check`, or a `stop_check` that blocks, as the GUI's does) hands
    out no new chunks until resumed; a run that hits the anti-runaway bound
    in any worker sets `metadata_sink["runaway_runs"]` straight away and
    calls `progress`, so a caller can ask whether to go on (the sequential
    path does the same after the run). It used to be one `ex.map` over every
    chunk: none of those hooks worked, and Stop waited for the whole batch.

    `worker_limit()` (polled about ten times a second) returns how many
    workers may be busy right now, between 1 and `workers`: a GUI that lets
    the user give cores back to the machine mid-batch passes one. See
    `_set_concurrency`.

    Whatever `stop_check` or `merge` raises (`BatchAbandoned`) kills the
    workers at once and is passed on.

    `on_early(summary)` hears of each run as its worker finishes it, in no
    particular order (`_EarlyRuns`).

    `enough_check(done)` is asked after each chunk is merged. Once it is true
    the batch ends at the next whole round of `workers` chunks: those are
    already being worked on, so their runs count too. Where it ends thus
    depends on the chunks and `workers`, never on which chunk was quickest.
    """
    flag = mp_ctx.Event()
    early = mp_ctx.Queue() if on_early is not None else None
    # Runs finished in any worker, for progress. Results are only MERGED in
    # chunk order (that decides the numbers), so reporting merges alone
    # left a big run's progress still for minutes.
    runs_done = mp_ctx.Value("i", 0)
    stop_flag = mp_ctx.Event()
    permits = mp_ctx.Semaphore(workers)
    held = 0
    pool = mp_ctx.Pool(workers, initializer=_init_chunk_worker,
                       initargs=(flag, runs_done, stop_flag, permits, early))
    shown = 0
    pending: dict = {}
    finished: dict = {}
    nxt = merged = 0
    done = 0
    stopped = False
    last = len(payloads)            # the chunks to do: fewer once it is enough
    flagged = False
    merging = 0.0

    def _hear_early() -> None:
        # For a short while at a time: merging must not wait on a view.
        if early is None or on_early is None:
            return
        until = time.monotonic() + _EARLY_SECONDS
        while time.monotonic() < until:
            try:
                summary = early.get_nowait()
            except _queue.Empty:
                return
            on_early(summary)

    def _report(n: int) -> None:
        nonlocal stopped
        if progress is None:
            return
        try:
            progress(n, runs)
        except RunAborted:
            stopped = True

    try:
        while merged < last and not stopped:
            if stop_check is not None and stop_check():
                stopped = True
                break
            if pause_check is not None:
                pause_check()
            while nxt < last and len(pending) < workers:
                pending[nxt] = pool.apply_async(_run_chunk_worker,
                                                (payloads[nxt],))
                nxt += 1
            if worker_limit is not None:
                held = _set_concurrency(permits, held, workers, worker_limit())
            pending[min(pending)].wait(0.1)
            _hear_early()
            for i in [i for i, r in pending.items() if r.ready()]:
                finished[i] = pending.pop(i).get()
            while merged in finished and merged < last:
                began = time.monotonic()
                done = merge(finished.pop(merged))
                merged += 1
                merging += time.monotonic() - began
                if metadata_sink is not None:
                    # Runs in the results and the time they took, for a
                    # caller's "time left"; gone when the batch ends.
                    metadata_sink["merge_progress"] = (done, merging)
                if (enough_check is not None and last == len(payloads)
                        and merged < last and enough_check(done)):
                    last = min(last, -(-merged // workers) * workers)
            live = max(done, min(runs_done.value, runs))
            if live != shown:
                shown = live
                _report(live)
            if flag.is_set() and not flagged:
                flagged = True
                if metadata_sink is not None:
                    metadata_sink["runaway_runs"] = max(
                        1, metadata_sink.get("runaway_runs", 0))
                _report(max(done, shown))
        # Stopped: keep what finished, in chunk order. A chunk in flight is
        # asked to return the runs it has done (it was a big batch's whole
        # progress otherwise: 70,000 runs counted, none kept, because no
        # chunk of ~70,000 had finished); one that does not answer in time
        # is dropped when the pool is terminated.
        if stopped:
            stop_flag.set()
        deadline = time.monotonic() + _STOP_GRACE_SECONDS
        enough = merged == last < len(payloads)
        if enough:
            pending.clear()         # begun after the last round: not counted
            finished.clear()
        for i in sorted(pending):
            r = pending[i]
            while stopped and not r.ready() and time.monotonic() < deadline:
                r.wait(0.1)
                if stop_check is not None:
                    stop_check()       # may raise: the caller gave up waiting
            if r.ready():
                finished[i] = pending.pop(i).get()
        for i in sorted(finished):
            done = merge(finished.pop(i))
    finally:
        if metadata_sink is not None:
            metadata_sink.pop("merge_progress", None)
        if stopped and metadata_sink is not None:
            metadata_sink["stopped"] = True
        if merged == last < len(payloads) and metadata_sink is not None:
            metadata_sink["enough_after"] = done
        if pending or stopped or merged < len(payloads):
            pool.terminate()
        else:
            pool.close()
        pool.join()


def _chunk_sizes(runs: int) -> list[int]:
    """How a batch is divided: the same for any number of workers."""
    count = max(1, min(runs, _PARALLEL_CHUNKS))
    base, extra = divmod(runs, count)
    return [base + (1 if w < extra else 0) for w in range(count)]


def _take_run_permit() -> bool:
    """Wait for permission to simulate one run; False if Stop came first."""
    if _PERMITS is None:
        return True
    while not _PERMITS.acquire(timeout=0.25):
        if _STOP_FLAG is not None and _STOP_FLAG.is_set():
            return False
    return True


def _give_run_permit() -> None:
    if _PERMITS is not None:
        _PERMITS.release()


def _run_chunk_worker(payload):
    """Subprocess entry for num_workers>1 batches (see run_simulation).
    Runs its chunk sequentially with this worker's disjoint stream
    segment; returns picklable artifacts for ordered merging.

    The payload is `.rbds` JSON (not legacy `.rbd` text): the legacy writer
    drops phase columns, `rates`, `formulas` and `annotations`, which used
    to corrupt any phased/annotated model under `num_workers > 1`.
    """
    (rbd_text, chunk_runs, stream_jump, ao_interval, cost_interval,
     collect_logs, stream_seed, defer_trigger) = payload[:8]
    # Optional ninth field: where to spool this chunk's availability rows.
    ao_spool_dir = payload[8] if len(payload) > 8 else None
    # Optional tenth: spool this chunk's event logs to a file (in this
    # directory, None for the system temp folder) instead of returning them.
    log_spool = payload[9] if len(payload) > 9 else None
    # Optional eleventh: spool this chunk's per-run figures beside the
    # parent's batch (see `raptor.core.engine.run_figures`), so a worker
    # never pickles a whole chunk's per-element maps back.
    report_spool = payload[10] if len(payload) > 10 else None
    # Optional twelfth: spool this chunk's capacity rows instead of
    # returning one list per run (the sequential path already streams them).
    cap_spool = payload[11] if len(payload) > 11 else None
    # Optional thirteenth: spool this chunk's interim cost report. It is the
    # largest recording there is (every block, every interval: about 10 MB of
    # Python strings a run on a 340-block model), so a chunk held in memory
    # grew each worker by gigabytes.
    cost_spool = payload[12] if len(payload) > 12 else None
    # Optional fourteenth: whether the parent asked for interim cost rows.
    # A chunk builds them only then: they cost far more than the run itself
    # on a long horizon, and asking for them can change the draw order of a
    # phased model (see run_simulation_with_reports, `_cost_sink`), so a
    # parallel run must ask exactly when the sequential one would.
    want_cost = payload[13] if len(payload) > 13 else True
    # Optional fifteenth: how to summarise a run for `_EarlyRuns`.
    early_factory = payload[14] if len(payload) > 14 else None
    # Optional sixteenth: whether the parent asked for availability-plot
    # rows. A chunk samples the plot every interval of every run only then
    # (or for a live view): on a long horizon with a 10 h interval that is
    # 17,520 formatted rows a run, which doubled the cost of a run that
    # records nothing (each importance variant batch, for one).
    want_ao = payload[15] if len(payload) > 15 else True
    from raptor.core.fileio.rbds import parse_rbds
    rbd = parse_rbds(rbd_text)
    template = _model_template(rbd, rbd_text, defer_trigger)
    RunBatch: Any
    try:
        from raptor.core.engine.run_figures import RunBatch
    except ModuleNotFoundError:
        # The GUI can outlive the checkout it started from: a worker spawned
        # after an update may import the new runner while the old install
        # cannot supply run_figures. Return full rows instead of failing the
        # whole batch; the parent already handles a chunk that did not spool.
        RunBatch = None
    report_rows: Any = (RunBatch(report_spool[0], collect_totals=False)
                        if report_spool is not None and RunBatch is not None
                        else [])
    # The availability plot is one row per sample interval per run, which
    # on a long horizon is far more than fits in memory (and far more than
    # is sensible to pickle back): when the parent's sink is on disk, this
    # chunk's rows go to a file beside it and only the path travels.
    ao_stream = None
    ao_lines: Any = []
    if ao_spool_dir is not None:
        from raptor.core.result_streams import ResultStream
        ao_stream = ao_lines = ResultStream("ao_part", directory=ao_spool_dir)
    cost_stream = None
    cost_lines: Any = []
    if cost_spool is not None:
        from raptor.core.result_streams import ResultStream
        cost_stream = cost_lines = ResultStream(
            "cost_part", directory=cost_spool[0])
    if not want_cost and cost_stream is None:
        cost_lines = None
    early = None
    ao_sink: Any = ao_lines
    cost_sink: Any = cost_lines
    if early_factory is not None and _EARLY_QUEUE is not None:
        try:
            early = _EarlyRuns(early_factory, rbd)
        except Exception:      # noqa: BLE001 - a view must not fail the batch
            log.exception("live results are off in this worker")
        else:
            ao_sink = _RowTee(ao_lines)
            # A view alone never asks for cost rows (`want_cost` above).
            if cost_lines is not None:
                cost_sink = _RowTee(cost_lines)
    if not want_ao and ao_stream is None and early is None:
        ao_sink = None
    _model, ctx = build_engine_ctx(
        rbd, num_runs=chunk_runs, report_sink=report_rows,
        ao_sink=ao_sink, cost_sink=cost_sink,
        ao_plot_interval=ao_interval, cost_plot_interval=cost_interval,
        stream_jump=stream_jump, stream_seed=stream_seed, defer_trigger=defer_trigger,
        model_template=template)
    counting = count_stream_draws(ctx)
    neg_runs: list[int] = []
    neg_before = 0
    logs_list: Any = []
    if log_spool is not None and collect_logs:
        from raptor.core.event_log_store import EventLogStore
        keep = log_spool[1] if len(log_spool) > 1 else None
        logs_list = EventLogStore(log_spool[0], keep=keep)
    # one list per run: the parent writes the header and the End_of_Run
    # markers (concatenated without them, every run of a chunk read as one).
    # When the parent asked for a spool, the rows go straight to disk and
    # only each run's line count travels back.
    cap_stream = None
    cap_runs: list[list[str]] = []
    cap_counts: list[int] = []
    if cap_spool is not None:
        from raptor.core.result_streams import ResultStream
        cap_stream = ResultStream(
            "capacity_part", directory=cap_spool[0] if cap_spool else None)
    done = runaway = 0
    for i in range(chunk_runs):
        if _STOP_FLAG is not None and _STOP_FLAG.is_set():
            break
        if not _take_run_permit():
            break                      # stopped while waiting for a core
        try:
            driver = SingleRunDriver(ctx, i)
            driver.kickoff()
            driver.advance_to_end()
            driver.finalize()
        finally:
            _give_run_permit()
        logs_list.append(list(driver.logs) if collect_logs else [])
        neg_total = negative_draw_total(_streams_of(ctx).distinct_streams())
        neg_runs.append(neg_total - neg_before)
        neg_before = neg_total
        lines = None
        if driver.capacity_state is not None:
            lines = list(driver.capacity_state.cap_file_lines)
            if cap_stream is not None:
                cap_stream.extend(lines)
                cap_counts.append(len(lines))
            else:
                cap_runs.append(lines)
        if _RUNS_DONE is not None:
            with _RUNS_DONE.get_lock():
                _RUNS_DONE.value += 1
        if early is not None:
            try:
                early.send(report_rows[len(report_rows) - 1],
                           driver.logs if collect_logs else [], lines,
                           ao_sink.take(),
                           [] if cost_sink is None else cost_sink.take())
            except Exception:      # noqa: BLE001 - a view, not a result
                log.exception("live results stopped in this worker")
                early = None
        if driver.hit_safety_bound:
            runaway += 1
            if _RUNAWAY_FLAG is not None:
                _RUNAWAY_FLAG.set()      # the parent asks now, not at the end
        done += 1
    spooled = hasattr(logs_list, "detach")
    report_spooled = hasattr(report_rows, "detach")
    return {"logs": [] if spooled else logs_list,
            "logs_file": logs_list.detach() if spooled else None,
            "reports": (report_rows.compact_rows() if report_spooled
                        else report_rows),
            "reports_file": report_rows.detach() if report_spooled else None,
            "ao": [] if ao_stream is not None else ao_lines,
            "ao_path": ao_stream.detach() if ao_stream is not None else None,
            "cost": [] if cost_stream is not None else cost_lines,
            "cost_path": cost_stream.detach() if cost_stream is not None else None,
            "cap": cap_runs,
            "cap_path": cap_stream.detach() if cap_stream is not None else None,
            "cap_counts": cap_counts, "runaway": runaway,
            "done": done, "max_draws": max((c.draws for c in counting), default=0),
            "negative_draws": neg_runs}


def run_simulation(
    rbd_file: RbdFile, num_runs: int | None = None, *, _report_sink: Any = None,
    sim_details_path: str | None = None, _capacity_sink: list[str] | None = None,
    progress=None, logs_sink: list[list[str]] | None = None,
    on_event=None,
    _cost_sink: list[str] | None = None, cost_plot_interval: float = 720.0,
    _ao_sink: list[str] | None = None, ao_plot_interval: float = 10.0,
    stop_check=None, pause_check=None, skip_check=None, enough_check=None,
    num_workers: int = 1,
    worker_limit=None,
    metadata_sink: dict | None = None,
    collect_logs: bool = True,
    seed: int | None = None,
    count_draws: bool = False,
    sim_details_append: bool = False,
    mission_path: str | None = None,
    defer_trigger: str = "",
    cumulative_trial_path: str | None = None,
    cumulative_trial_interval: int = 0,
    cumulative_time_path: str | None = None,
    cumulative_time_mesh: float = 0.0,
    keep_partial_logs: bool = False,
    setup_progress=None,
    _on_run=None,
    _on_run_start=None,
    logs_store=None,
    early_factory: Callable[[Any], Any] | None = None,
    on_early: Callable[[Any], None] | None = None,
) -> Any:
    """Loads `rbd_file` (via `load_model`) and runs it for `num_runs`
    (defaulting to the file's own `SYSTEM_DATA.NumRuns`), returning one
    event-log line list per run. Each block gets its own dedicated
    fail/repair stream pair seeded from `fetch_raptor_seed`, matching
    Raptor 7; those streams persist across runs. Events use
    the same per-object dedicated-or-shared stream lookup with a single fail
    stream each (see `events.py`).

    `worker_limit` (a callable, parallel batches only) says how many of the
    `num_workers` may be busy at any moment; it is read as the batch runs, so
    the number of cores in use can be lowered, and raised again, without
    restarting. The results do not depend on it.

    `num_workers > 1` splits the batch across that many processes, each with
    a disjoint segment of every random stream (`rng.jump_ahead`). Replications
    are then statistically independent but not draw-for-draw identical to a
    sequential batch; sequential mode stays the default and remains bit-exact
    with the golden captures. The batch is split into a fixed number of
    chunks, so every `num_workers > 1` gives the same numbers. In parallel
    mode stop and pause act between chunks (see `_run_chunks_in_pool`);
    skip (one run) and `on_event` are not available.

    `_report_sink`: private, additive hook -- when given a list, one
    `RunReportData` snapshot (see `reporting.py`) is appended per run, right
    after that run's event log is finalized. `None` is a complete no-op.

    `logs_store`: where each run's event log goes as the run ends, in place
    of the list this returns by default: an on-disk
    `raptor.core.event_log_store.EventLogStore` (returned, filled), or
    `DroppedLogs` when only `_on_run` needs the logs. With a store, a parallel
    batch's workers spool their logs to files beside it as well, so neither
    process holds more than one run's log.

    `_on_run`: private hook, called with a `RunDone` for every run kept, in
    run order, as soon as it is kept (sequential: right after the run; a
    parallel batch: as each chunk is merged). A run Stop abandoned part-way
    whose log `keep_partial_logs` kept is handed over too, as `interrupted`.

    `_on_run_start`: private hook, called with each run's `SingleRunDriver`
    once it is kicked off, before its clock moves (sequential batches only).

    `early_factory`, `on_early`: a live view's feed from a parallel batch
    (see `_EarlyRuns`): each run's summary as its worker finishes it, on the
    caller's thread and in no particular order. The results do not depend on
    it. A sequential batch makes the summary itself, just before `_on_run`.

    `sim_details_path`: this project's own `/sd` equivalent (see
    `sim_details.py`) -- when given a path, every RNG draw across every run
    is recorded and written there in the real `simDetails.TXT` format,
    diffable against a Raptor 7 capture. Per-block/per-event streams are tagged
    with the object's name; a shared stream is tagged generically as
    `"SysStreamN"`, since several callers do not expose enough context to
    name the specific draw.

    `count_draws`: count every distribution draw (Raptor 7's `randNumCount`) into
    `metadata_sink["random_draws"]`. It runs the batch in one process whatever `num_workers`
    says, because the count is one number for the batch.

    `cumulative_trial_path`, `cumulative_trial_interval`: Raptor 7's "Cumulative By Trial File"
    (see `cumulative.py`): every `interval` runs a row of the statistics so far. Written with CRLF.

    `cumulative_time_path`, `cumulative_time_mesh`: the "Cumulative By Time" file (see
    `cumulative.CumulativeByTime`): a row per mesh point, written after the last run. For a
    time-terminated run only (the source's own limit); runs in one process.

    `defer_trigger`: the `deferTrig` choice (see `load.resolve_defer_trigger`): "" off, `file`, or a
    trigger name. Blocks commented `maintDefer` then hold their repair until that trigger fires.

    `mission_path`: Raptor 7's `/C130` Mission File: a row per block
    going down, `-1 -1 -1` at each run's end and `-2 -2 -2` at the end of the batch, written
    there with CRLF line ends.

    `_cost_sink`: NOT just an output switch. Requesting it (any list) stands
    in for Raptor 7's Interim Costs output option, which CHANGES THE
    SIMULATION for a phased CycleSim/FailSim model whose triggers share a
    system stream with the phase schedule (t=0 draw order flips) -- see this
    module's docstring, "SURPRISING REAL-RAPTOR BEHAVIOUR". Pass it exactly
    when the Raptor 7 capture you compare against had Interim Costs ticked.
    """
    model = load_model(rbd_file, defer_trigger=resolve_defer_trigger(rbd_file, defer_trigger),
                       progress=setup_progress)
    runs = model.num_runs if num_runs is None else num_runs
    stream_seed = int(seed or 0)
    if cumulative_trial_path is not None and cumulative_trial_interval > 0 and _report_sink is None:
        _report_sink = []

    def _write_cumulative_by_trial() -> None:
        if cumulative_trial_path is not None and cumulative_trial_interval > 0 and _report_sink is not None:
            from raptor.core.engine.cumulative import by_trial_lines
            with open(cumulative_trial_path, "wb") as f:
                f.write("".join(f"{ln}\r\n" for ln in by_trial_lines(
                    _report_sink, cumulative_trial_interval)).encode("latin-1"))

    parallel = (num_workers > 1 and runs > 1 and not count_draws
                and not (cumulative_time_path and cumulative_time_mesh > 0))
    if metadata_sink is not None:
        # which random streams the numbers came from: "parallel" (the fixed
        # chunk split, the same for any worker count above one) or
        # "sequential" (one stream per object, as Raptor 7 draws them)
        metadata_sink["streams"] = "parallel" if parallel else "sequential"
    if parallel:
        # ---- parallel path (see docstring) -------------------------
        import multiprocessing as _mp
        from raptor.core.fileio.rbds import render_rbds
        from raptor.core.rng import _M as RNG_M
        # `.rbds`, not legacy `.rbd`: the legacy writer drops phase columns,
        # rates, formulas and annotations, corrupting phased/annotated models.
        from dataclasses import replace
        # workers draw nothing: do not send them the pictures
        rbd_text = render_rbds(replace(rbd_file, images={}))
        # Split into several chunks per worker: each finished chunk calls
        # `progress(done_runs, runs)` once, so the GUI's run-count readout
        # updates regularly instead of only once or twice per batch. Smaller
        # chunks also load-balance better. Each chunk gets its own disjoint
        # RNG stream segment, so results stay statistically independent.
        if _ao_sink is not None and not _ao_sink:
            _ao_sink.append(AO_HEADER)
        ao_spool_dir = None
        # A disk-backed sink (`raptor.core.result_streams.ResultStream`).
        ao_stream_sink: Any = (_ao_sink if hasattr(_ao_sink, "extend_from_file")
                               else None)
        if ao_stream_sink is not None:
            ao_spool_dir = _os.path.dirname(ao_stream_sink.path)
        chunks = _chunk_sizes(runs)
        n_chunks = len(chunks)
        stride = max(RNG_M - 1, 1) // max(n_chunks, 1)
        payloads: list[tuple[Any, ...]] = []
        for w, chunk in enumerate(chunks):
            if chunk:
                payloads.append((rbd_text, chunk,
                                 (w + 1) * stride, ao_plot_interval,
                                 cost_plot_interval, collect_logs,
                                 stream_seed, defer_trigger, ao_spool_dir))
        log_spool = None
        if logs_store is not None and collect_logs:
            # A store that keeps the first N logs only still hands every
            # run's log to `_on_run` (the downtime attribution replays each
            # one). So a chunk must send back all of its logs, and only the
            # parent applies the limit: with the limit in the workers, each
            # of the 64 chunks kept just its first N and the drivers of a
            # 1,000-trial batch came from 64 trials. A chunk's file is read
            # and deleted as it is merged.
            keep = (None if _on_run is not None
                    else getattr(logs_store, "keep", None))
            log_spool = (getattr(logs_store, "directory", None), keep)
        report_spool = None
        if _report_sink is not None and hasattr(_report_sink, "adopt"):
            # The parent's `RunBatch` spools each run; a worker does the
            # same for its chunk and hands back the file, not the rows.
            report_spool = (getattr(_report_sink, "directory", None),)
        capacity_spool = None
        if _capacity_sink is not None:
            # A chunk's capacity rows grow with runs x sample intervals; on a
            # long horizon they are far too big to pickle back whole. The
            # worker writes them beside the parent's sink (or the system temp
            # folder when the sink is a plain list) and returns line counts.
            capacity_spool = (getattr(_capacity_sink, "directory", None),)
        cost_spool = None
        cost_stream_sink: Any = _cost_sink
        if hasattr(cost_stream_sink, "extend_from_file"):
            cost_spool = (getattr(cost_stream_sink, "directory", None),)
        # The workers' files go in one folder of the batch's own, removed
        # whatever ends it: a killed worker cannot tidy up after itself.
        parts: str | None = None
        if any(s is not None for s in (ao_spool_dir, log_spool, report_spool,
                                       capacity_spool, cost_spool)):
            beside = ao_spool_dir or next(
                (s[0] for s in (cost_spool, capacity_spool, report_spool,
                                log_spool) if s is not None and s[0]), None)
            parts = _tempfile.mkdtemp(prefix="raptor_parts_", dir=beside)
            if ao_spool_dir is not None:
                payloads = [(*p[:8], parts) for p in payloads]
            log_spool = log_spool and (parts, *log_spool[1:])
            report_spool = report_spool and (parts,)
            capacity_spool = capacity_spool and (parts,)
            cost_spool = cost_spool and (parts,)
        # Fixed positions: log spool is field 10, report spool field 11,
        # capacity spool field 12, cost spool field 13, the interim-cost
        # request field 14, run summaries field 15, the availability-plot
        # request field 16.
        payloads = [(*p, log_spool, report_spool, capacity_spool, cost_spool,
                     _cost_sink is not None,
                     early_factory if on_early is not None else None,
                     _ao_sink is not None)
                    for p in payloads]
        all_logs_p: Any = logs_store if logs_store is not None else []
        neg_all: list[int] = []
        done_runs = 0
        # Spawn, not the default fork: the GUI calls this from inside a live
        # Qt event loop, and forking a process that owns a QApplication and
        # its threads leaves the children dead on arrival.
        mp_ctx = _mp.get_context(MP_CONTEXT)
        runaway_total = [0]
        cap_written = [0]

        def _merge(res):
            nonlocal done_runs
            check_chunk_draw_budget(res["max_draws"], stride)
            first = len(all_logs_p)
            reports_file = res.get("reports_file")
            first_report = len(_report_sink) if _report_sink is not None else 0
            if reports_file:
                _report_sink.adopt_compact(
                    reports_file[0], reports_file[1], res["reports"])
                n_reports = len(_report_sink) - first_report
                _report_sink.number_from(first_report, first + 1)
            else:
                # chunks each number their runs from 1 -- number them in
                # batch order as they are merged
                for k, row in enumerate(res["reports"]):
                    row.run_number = first + k + 1
                if _report_sink is not None:
                    _report_sink.extend(res["reports"])
                n_reports = len(res["reports"])
            if res.get("ao_path"):
                try:
                    if ao_stream_sink is not None:
                        ao_stream_sink.extend_from_file(res["ao_path"])
                finally:
                    try:
                        _os.remove(res["ao_path"])
                    except OSError:
                        pass
            elif _ao_sink is not None and res["ao"]:
                # A chunk's rows carry no header (only this function writes
                # one, below), so every row is data. This used to drop
                # `[0]` as a "duplicate header", which lost the first
                # sample of every chunk and left the file with no header.
                _ao_sink.extend(res["ao"])
            if res.get("cost_path"):
                try:
                    cost_stream_sink.extend_from_file(res["cost_path"])
                finally:
                    try:
                        _os.remove(res["cost_path"])
                    except OSError:
                        pass
            elif _cost_sink is not None and res["cost"]:
                _cost_sink.extend(res["cost"])
            done_runs += res["done"]
            neg_all.extend(res["negative_draws"])
            runaway_total[0] += res.get("runaway", 0)
            # One run's log at a time: from the worker's spool file when it
            # wrote one (read and deleted as it goes), else from the result.
            if res.get("logs_file"):
                from raptor.core.event_log_store import read_detached
                runs_logs: Any = read_detached(*res["logs_file"])
            else:
                runs_logs = iter(res["logs"])
            from contextlib import nullcontext
            caps = res.get("cap") or []
            cap_path = res.get("cap_path")
            cap_counts = res.get("cap_counts") or []
            cap_src = (open(cap_path, encoding="utf-8",  # noqa: SIM115
                           errors="replace")
                       if cap_path else nullcontext(None))
            cap_index = 0
            reports = res["reports"]
            try:
                with cap_src as source:
                    for k, logs in enumerate(runs_logs):
                        all_logs_p.append(logs)
                        cap_run = None
                        if source is not None:
                            if cap_index < len(cap_counts):
                                count = cap_counts[cap_index]
                                cap_run = [
                                    source.readline().rstrip("\n")
                                    for _ in range(count)]
                                cap_index += 1
                        elif cap_index < len(caps):
                            cap_run = caps[cap_index]
                            cap_index += 1
                        if _capacity_sink is not None and cap_run is not None:
                            # the same file the sequential path writes: one
                            # header, then each run followed by its marker
                            if not cap_written[0]:
                                _capacity_sink.append(
                                    "SimulationTime        Flow       Capacity")
                            cap_written[0] += 1
                            _capacity_sink.extend(cap_run)
                            _capacity_sink.extend([
                                "", "*" * 30
                                + f"End_of_Run_{cap_written[0]}"
                                + "*" * 30, ""])
                        if k < n_reports:
                            row = (_report_sink[first_report + k]
                                   if reports_file else reports[k])
                            if reports_file:
                                # The worker did not fold its chunk (the
                                # parent owns the batch's one set of totals).
                                _report_sink.fold(row)
                            if _on_run is not None:
                                _on_run(RunDone(first + k, row, logs, cap_run))
            finally:
                if cap_path:
                    try:
                        _os.remove(cap_path)
                    except OSError:
                        pass
            return done_runs

        try:
            _run_chunks_in_pool(
                mp_ctx, payloads, min(num_workers, n_chunks), _merge, runs,
                progress=progress, stop_check=stop_check,
                pause_check=pause_check, metadata_sink=metadata_sink,
                worker_limit=worker_limit,
                on_early=on_early if early_factory is not None else None,
                enough_check=enough_check)
        finally:
            if parts is not None:
                _shutil.rmtree(parts, ignore_errors=True)
        if _report_sink is not None:
            # already numbered by `_merge`; kept (idempotent) for a sink
            # that held rows before the batch
            for i, row in enumerate(_report_sink):
                row.run_number = i + 1
        _write_cumulative_by_trial()
        if metadata_sink is not None:
            metadata_sink["negative_draws"] = neg_all
            if runaway_total[0]:
                metadata_sink["runaway_runs"] = runaway_total[0]
        return all_logs_p

    # DELEGATED to `driver.build_run_streams` (review E-02). These six
    # statements were written out here as well as in `build_engine_ctx`, and
    # what they ENUMERATE -- the model's stream set -- is walked by three
    # other consumers (`stream_jump`, the `/sd` wrapping below, and
    # `count_stream_draws`). `RunStreams` is the one owner of that set.
    streams = build_run_streams(model, stream_seed=stream_seed)
    sys_streams = streams.sys_streams
    rng_fail_by_block = streams.rng_fail_by_block
    rng_repair_by_block = streams.rng_repair_by_block
    stats_by_block = streams.stats_by_block
    rng_by_event = streams.rng_by_event
    stats_by_event = streams.stats_by_event

    sim_details_recorder = None
    # Shared holders live at FUNCTION scope: run_simulation passes them into
    # EngineCtx and the stream wrappers reference them on every draw.
    _current_scheduler: dict[str, Scheduler] = {}
    _draw_tag: dict[str, str] = {}
    if sim_details_path is not None or count_draws:
        sim_details_recorder = SimDetailsRecorder(keep_lines=sim_details_path is not None)
        # One mutable holder for "the currently-active scheduler's own
        # `.time`" -- `scheduler` is rebuilt every run, but these `RandomGen`
        # wrappers are built once, up front.
        #: Name of the phase whose duration is currently being drawn from
        #: stream 11 -- real tags each such draw with the phase's own name
        #: (`gettingDraw` at ControlPhaseChanges' DrawNumber call site). Falls
        #: back to the generic "SysStream11" tag when nothing set it.

        def _sim_time() -> float:
            return _current_scheduler["s"].time

        # The stream set is enumerated by `RunStreams.wrap_per_element`
        # (review E-02) rather than by two hand-written loops over
        # `model.blocks_by_id` / `model.events_by_id`. Those loops read each
        # collection by key, so a new per-element stream collection would have
        # been silently left unwrapped -- unreported in the `/sd` capture --
        # while still being advanced by `stream_jump`.
        def _name_of(eid: int) -> str:
            block = model.blocks_by_id.get(eid)
            return (block.name if block is not None
                    else model.events_by_id[eid].name)

        streams.wrap_per_element(
            lambda gen, name: NamedRandomGen(
                gen, sim_details_recorder, name, _sim_time),
            _name_of,
        )
        #: Raw (pre-wrap) stream-11 generator, kept for the per-trigger
        #: wrappers built at scheduling time -- real records each trigger's
        #: schedule draws under the trigger's own name (as recorded in the
        #: `/sd` capture), while other stream-11 draws keep the generic
        #: "SysStream11" tag.
        for stream_num in list(sys_streams.keys()):
            if stream_num == 11:
                sys_streams[stream_num] = NamedRandomGen(
                    sys_streams[stream_num], sim_details_recorder,
                    (lambda: _draw_tag.get("name", "SysStream11")), _sim_time,
                )
            else:
                sys_streams[stream_num] = NamedRandomGen(
                    sys_streams[stream_num], sim_details_recorder, f"SysStream{stream_num}", _sim_time,
                )

    # The model's End node, needed by repair_completion_status/
    # back_flow_dependencies_from_node for any node-based dependency. Every
    # fixture has exactly one; found once here (model-invariant).
    end_node = next((n for n in model.nodes_by_id.values() if n.type_node == 3), None)

    # `node.good_paths` (the file-parsed static "k") is mutated in place by
    # `conduct_phase_change`'s `apply_node`, and `model.nodes_by_id` is
    # shared across runs, so the original static value is captured once here
    # and re-applied at each run's kickoff (matching `RBDNodeObj.
    # SetToInitValues`'s unconditional `GoodPathsRequired:=goodPaths`).
    original_good_paths = {n.id: n.good_paths for n in model.nodes_by_id.values()}

    # A caller's `logs_store` (an on-disk `EventLogStore`, or `DroppedLogs`)
    # takes each run's log as the run ends, so a batch holds one run's log in
    # memory rather than every run's.
    all_logs: Any = logs_store if logs_store is not None else []
    capacity_header_written = False
    if _ao_sink is not None and not _ao_sink:
        # -- file header, once.
        _ao_sink.append(AO_HEADER)
    early = None
    ao_out: Any = _ao_sink
    cost_out: Any = _cost_sink
    run_ao = run_cost = _RowTee([])         # nothing recorded: nothing to take
    if early_factory is not None and on_early is not None:
        try:
            early = _EarlyRuns(early_factory, rbd_file)
        except Exception:      # noqa: BLE001 - a view must not fail the batch
            log.exception("live results are off for this batch")
        else:
            if _ao_sink is not None:
                run_ao = ao_out = _RowTee(_ao_sink)
            if _cost_sink is not None:
                run_cost = cost_out = _RowTee(_cost_sink)
    # Cost-analysis accumulators, one per RESOURCE pool (spare pools keep a
    # zeroed entry too so lookups always succeed). Reset every run below;
    # source resets PoolAddCost/PoolESCost per run.
    ctx = EngineCtx(
        model=model, rbd_file=rbd_file, on_event=on_event,
        sim_details_recorder=sim_details_recorder,
        draw_tag=_draw_tag,
        current_scheduler=_current_scheduler,
        sys_streams=sys_streams, rng_fail_by_block=rng_fail_by_block,
        rng_repair_by_block=rng_repair_by_block, rng_by_event=rng_by_event,
        stats_by_block=stats_by_block, stats_by_event=stats_by_event,
        end_node=end_node, original_good_paths=original_good_paths,
        ao_sink=ao_out, cost_sink=cost_out,
        ao_plot_interval=ao_plot_interval,
        cost_plot_interval=cost_plot_interval,
        report_sink=_report_sink, runs_total=runs,
    )
    ctx.on_run_start = _on_run_start
    if mission_path is not None:
        ctx.mission_lines = []
    if cumulative_time_path is not None and cumulative_time_mesh > 0.0:
        if model.termination_type != "TimeSim":
            raise ValueError("the cumulative-by-time file needs a time-terminated run")
        from raptor.core.engine.cumulative import CumulativeByTime
        ctx.cum_time = CumulativeByTime(model.run_length, cumulative_time_mesh, runs)
    hit_bound = False
    # Asked at the same runs as a parallel batch asks (not the last one).
    ask_after = (set(accumulate(_chunk_sizes(runs))) - {runs}
                 if enough_check is not None else set())
    negative_by_run: list[int] = []
    _neg_before = [0]
    for run_index in range(runs):
        # GUI hooks: between-runs Stop breaks cleanly here; mid-run the
        # block hook (wired below) raises RunAborted instead.
        if stop_check is not None and stop_check():
            if metadata_sink is not None:
                metadata_sink["stopped"] = True
            break
        driver = SingleRunDriver(ctx, run_index)
        try:
            driver.kickoff()
            if pause_check is not None or stop_check is not None:
                # Scheduler exists only after kickoff; the hook matters
                # exclusively during advance (mid-run).
                def _block_hook():
                    if skip_check is not None and skip_check():
                        raise SkipRun()
                    if stop_check is not None and stop_check():
                        raise RunAborted()
                    if pause_check is not None:
                        pause_check()
                driver.scheduler.block_hook = _block_hook
            driver.advance_to_end()
            row = driver.finalize()
        except SkipRun:
            # GUI Jump: abandon this run, keep going with the next one.
            if metadata_sink is not None:
                metadata_sink["skipped"] = metadata_sink.get("skipped", 0) + 1
            continue
        except RunAborted:
            # Hard abandon: discard this run's report/sinks contribution;
            # RNG streams stay advanced -- fine, the batch stops on abort.
            # GUI callers can keep the interrupted run's event log so a
            # stop after a few events still shows what happened.
            if keep_partial_logs and collect_logs and driver.logs:
                kept = list(driver.logs)
                all_logs.append(kept)
                if _on_run is not None:
                    _on_run(RunDone(run_index, None, kept, None, True))
            if metadata_sink is not None:
                metadata_sink["stopped"] = True
            break
        logs = driver.logs
        _neg_total = negative_draw_total(_streams_of(ctx).distinct_streams())
        negative_by_run.append(_neg_total - _neg_before[0])
        _neg_before[0] = _neg_total
        # Files & Reports opt-in: the GUI's Event Log checkbox OFF frees
        # each run's log as soon as the run ends, so a huge batch cannot
        # accumulate every run's lines in RAM. The returned outer list keeps
        # one (empty) entry per run so callers' run-index alignment is
        # preserved.
        if not collect_logs:
            driver.logs = []
            logs = []
        all_logs.append(logs)
        # Per-run event logs become available the moment each run finishes,
        # so a live view can show progress run-by-run. Purely observational.
        if logs_sink is not None:
            logs_sink.append(logs)
        if driver.capacity_state is not None and _capacity_sink is not None:
            # Written as each run ends: the sink may be on disk, and holding
            # the whole batch's rows here until the end defeated that.
            if not capacity_header_written:
                # Raptor 7 -- file header, once.
                _capacity_sink.append("SimulationTime        Flow       Capacity")
                capacity_header_written = True
            _capacity_sink.extend(driver.capacity_state.cap_file_lines)
            # Raptor 7 -- per-run separator: WriteLn, the
            # marker, WriteLn, WriteLn (one blank line either side).
            _capacity_sink.extend([
                "", "*" * 30 + f"End_of_Run_{run_index + 1}" + "*" * 30, ""])
        cap_lines = (list(driver.capacity_state.cap_file_lines)
                     if driver.capacity_state is not None else None)
        if early is not None and on_early is not None:
            try:
                summary = early.summarise(
                    row, logs, cap_lines, run_ao.take(), run_cost.take())
            except Exception:      # noqa: BLE001 - a view, not a result
                log.exception("live results stopped for this batch")
                early = None
            else:
                on_early(summary)
        if _on_run is not None:
            _on_run(RunDone(run_index, row, logs, cap_lines))
        # Only this flag outlives the run: keeping every run's driver to read
        # it at the end held each run's whole engine state for the batch.
        hit_bound = hit_bound or bool(getattr(driver, "hit_safety_bound", False))
        if driver.hit_safety_bound and metadata_sink is not None:
            # This run met neither its termination condition nor an empty calendar: tell the caller before it
            # goes on to spend as long on every remaining run.
            metadata_sink["runaway_runs"] = metadata_sink.get("runaway_runs", 0) + 1
        # Additive progress hook: called after each completed run with
        # (completed, total). Purely observational.
        if progress is not None:
            # A GUI may abort from this callback (Stop button between runs)
            # by raising RunAborted -- honor it exactly like the mid-run
            # block hook: keep completed results, stop cleanly.
            try:
                progress(run_index + 1, runs)
            except RunAborted:
                if metadata_sink is not None:
                    metadata_sink["stopped"] = True
                break
        if run_index + 1 in ask_after and enough_check(run_index + 1):
            if metadata_sink is not None:
                metadata_sink["enough_after"] = run_index + 1
            break

    _write_cumulative_by_trial()
    if ctx.cum_time is not None and cumulative_time_path is not None:
        with open(cumulative_time_path, "wb") as f:
            f.write("".join(f"{ln}\r\n" for ln in ctx.cum_time.lines()).encode("latin-1"))
    if mission_path is not None and ctx.mission_lines is not None:
        with open(mission_path, "wb") as f:
            f.write("".join(f"{ln}\r\n" for ln in [*ctx.mission_lines, "-2 -2 -2"]).encode("latin-1"))
    if sim_details_recorder is not None and sim_details_path is not None:
        sim_details_recorder.write(sim_details_path, append=sim_details_append)
    if metadata_sink is not None and sim_details_recorder is not None:
        metadata_sink["random_draws"] = sim_details_recorder.count
    if metadata_sink is not None:
        # FailSim/CycleSim runs that exhausted the anti-runaway bound without
        # meeting their termination condition. Aborted batches cannot tell
        # "bound" from "stopped", so the flag reflects completed runs only.
        metadata_sink["negative_draws"] = negative_by_run
        metadata_sink["hit_safety_bound"] = hit_bound
        metadata_sink["runs_completed"] = len(all_logs)

    return all_logs


def run_simulation_with_reports(
    rbd_file: RbdFile, num_runs: int | None = None, *, date: str | None = None,
    report_sink: Any = None,
    capacity_sink: list[str] | None = None,
    progress=None,
    notes_sink: list[str] | None = None,
    on_event=None,
    ao_sink: list[str] | None = None,
    cost_sink: list[str] | None = None,
    num_workers: int = 1,
    worker_limit=None,
    stop_check=None,
    pause_check=None,
    skip_check=None,
    enough_check=None,
    metadata_sink: dict | None = None,
    collect_logs: bool = True,
    ao_plot_interval: float = 10.0,
    cost_plot_interval: float = 720.0,
    sim_details_path: str | None = None,
    seed: int | None = None,
    count_draws: bool = False,
    sim_details_append: bool = False,
    mission_path: str | None = None,
    defer_trigger: str = "",
    cumulative_trial_path: str | None = None,
    cumulative_trial_interval: int = 0,
    cumulative_time_path: str | None = None,
    cumulative_time_mesh: float = 0.0,
    keep_partial_logs: bool = False,
    setup_progress=None,
    end_of_run_sink=None,
    report_progress=None,
    on_run=None,
    on_run_start=None,
    logs_store=None,
    early_factory=None,
    on_early=None,
) -> tuple[Any, list[str], list[str]]:
    """Public entry point: same event logs as `run_simulation`, plus
    the `End_Of_Run`/`Final_Results_Report` text (`reports.
    build_end_of_run_report`/`build_final_results_report`). `date` defaults to
    `time.ctime()`; pass a fixed string for reproducible output.

    `report_sink`: additive, GUI-facing hook -- when given a list, the per-run
    `RunReportData` objects are appended as each run finishes (not batched at
    the end), so a caller polling it from another thread sees each run's data
    as it lands, matching the live Ao/G-Y-R status-bar readouts.

    `sim_details_path`: forwarded to `run_simulation` (the `/sd` draw log).

    `count_draws`: the Final Results report gets Raptor 7's `Random draws: N` line
    (printed there only under the master switch; see `dev_options.random_draw_count`).

    `end_of_run_sink`: optional list-like writer (`extend`) for the per-run
    End_Of_Run text. When given, the returned End_Of_Run list is empty and
    the sink owns the data; this is how the GUI keeps an O(runs x elements)
    report off the heap.

    `end_of_run_sink` (or the returned list) is written as the batch goes:
    the header when it starts, then each run's block as the run finishes
    (see `_RunFold`), so `date` is read at the start of the batch.

    `report_progress(done, total, label)`: optional progress hook for the
    report-building phase after all replications: one `Final results
    report` call, `done == total ==` the completed runs (1/1 for a zero-run
    batch). Called on the caller's thread, so a GUI that runs this in a
    worker must only record plain data (as its own poll renders it).

    `on_run(RunDone)`: optional hook called on the caller's thread for every
    run kept, in run order, as it lands (see `run_simulation`'s `_on_run`).

    `on_run_start(driver)`: see `run_simulation`'s `_on_run_start`.

    `logs_store`: where the event logs go (see `run_simulation`); returned in
    place of the in-memory list.

    `enough_check(done)`: asked now and then (after each of the 64 parts a
    batch is divided into, in run order, whatever the number of workers); true
    ends the batch there, with `metadata_sink["enough_after"]` the runs kept.

    `early_factory`, `on_early`: forwarded to `run_simulation`."""
    if count_draws and metadata_sink is None:
        metadata_sink = {}
    report_data: list[RunReportData] = report_sink if report_sink is not None else []
    # Taken when the batch starts: the End-of-Run header is written then.
    report_date = date if date is not None else time.ctime()
    # `end_of_run_sink` lets a GUI write the per-run report straight to a
    # disk-backed stream. The report is O(runs x elements); keeping every
    # line in a Python list and then joining it into one string is what
    # crashed the Results dock on a large batch.
    end_of_run_lines: list[str] = []
    sink = end_of_run_sink

    def _emit(lines) -> None:
        if not lines:
            return
        if sink is not None and hasattr(sink, "extend"):
            sink.extend(lines)
        else:
            end_of_run_lines.extend(lines)

    fold = _RunFold(rbd_file, report_date, _emit)

    def _run_done(done: RunDone) -> None:
        fold.add(done)
        if on_run is not None:
            on_run(done)

    all_logs = run_simulation(rbd_file, num_runs, _report_sink=report_data,
                              num_workers=num_workers, worker_limit=worker_limit,
                              _capacity_sink=capacity_sink, progress=progress,
                              setup_progress=setup_progress,
                              on_event=on_event, logs_store=logs_store,
                              _ao_sink=ao_sink, _cost_sink=cost_sink,
                              stop_check=stop_check, pause_check=pause_check,
                              skip_check=skip_check, enough_check=enough_check,
                              metadata_sink=metadata_sink,
                              collect_logs=collect_logs,
                              ao_plot_interval=ao_plot_interval,
                              cost_plot_interval=cost_plot_interval,
                              sim_details_path=sim_details_path,
                              seed=seed, count_draws=count_draws,
                              sim_details_append=sim_details_append,
                              mission_path=mission_path, defer_trigger=defer_trigger,
                              cumulative_trial_path=cumulative_trial_path,
                              cumulative_trial_interval=cumulative_trial_interval,
                              cumulative_time_path=cumulative_time_path,
                              cumulative_time_mesh=cumulative_time_mesh,
                              keep_partial_logs=keep_partial_logs,
                              _on_run=_run_done, _on_run_start=on_run_start,
                              early_factory=early_factory, on_early=on_early)

    # The End-of-Run blocks were written as each run finished; only the
    # Final Results report is left, and it reads every run.
    total_steps = max(len(report_data), 1)
    if report_progress is not None:
        report_progress(total_steps, total_steps, "Final results report")
    final_results_lines = fold.finish(
        report_data, notes_sink=notes_sink,
        random_draws=(metadata_sink or {}).get("random_draws") if count_draws else None)
    # No `report_sink.extend(report_data)` here -- `report_data` IS
    # `report_sink` itself (see the assignment above), already populated
    # incrementally by the inner `run_simulation` call.
    return all_logs, end_of_run_lines, final_results_lines
