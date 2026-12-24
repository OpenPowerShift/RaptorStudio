"""Multi-worker batch mode (independent stream segments)."""

from __future__ import annotations

import os
import pathlib

from raptor.core.engine.runner import run_simulation
from raptor.core.fileio.rbd import load_rbd

REPO = pathlib.Path(__file__).resolve().parents[2]
GOLD = os.path.join(REPO, "tests", "golden")


def test_parallel_deterministic_and_independent():
    rbd = load_rbd(os.path.join(GOLD, "HierarchyExample", "input.rbd"))
    seq = run_simulation(rbd, num_runs=3)
    par_a = run_simulation(rbd, num_runs=3, num_workers=2)
    par_b = run_simulation(rbd, num_runs=3, num_workers=2)
    assert len(par_a) == 3 and len(par_b) == 3
    # worker seeding is deterministic -> identical repeat runs
    assert par_a == par_b
    # independent segments mean different draws from the sequential run
    assert par_a[0] != seq[0]


def test_the_answer_does_not_depend_on_how_many_workers():
    """The split into stream segments is fixed, so 2 and 3 workers (or a
    4-core and an 8-core machine) give the same numbers."""
    rbd = load_rbd(os.path.join(GOLD, "TwoBlockRedundancy", "input.rbd"))
    two = run_simulation(rbd, num_runs=6, num_workers=2)
    three = run_simulation(rbd, num_runs=6, num_workers=3)
    assert two == three


def test_single_worker_matches_sequential():
    rbd = load_rbd(os.path.join(GOLD, "TwoBlockRedundancy",
                                "input.rbd"))
    seq = run_simulation(rbd, num_runs=2)
    one = run_simulation(rbd, num_runs=2, num_workers=1)
    assert seq == one


def test_reports_renumbered_after_merge():
    from raptor.core.engine.runner import run_simulation_with_reports
    sink = []
    run_simulation_with_reports(
        load_rbd(os.path.join(GOLD, "TwoBlockRedundancy", "input.rbd")),
        num_runs=4, date="fixed", report_sink=sink, num_workers=2)
    assert [r.run_number for r in sink] == [1, 2, 3, 4]


def test_pool_grant_wake_does_not_steal_repair_spare_wait():
    """A pool-grant wake must not resume a repair-spare wait whose own spare
    is still queued. The scheduler carries the granted request's kind on
    the interrupt (`Scheduler.interrupt(..., token=...)`), so only the
    matching wait consumes it."""
    from raptor.core.engine.runner import _run_chunk_worker
    from raptor.core.fileio.rbds import render_rbds
    from raptor.core.rng import _M

    rbd = load_rbd(os.path.join(GOLD, "PhasingDemo", "input.rbd"))
    # The split the bug was found under (4 workers x 8 chunks, before the
    # chunk count stopped depending on the workers); the chunk worker is
    # called directly, so the geometry is this test's own.
    runs, n_chunks = 300, 32
    stride = max(_M - 1, 1) // max(n_chunks, 1)
    base, extra = divmod(runs, n_chunks)
    # Chunk to exercise; fall back to a valid index if the split geometry
    # changes.
    target = next((i for i in range(n_chunks)
                   if (i + 1) * stride == 1677721575), min(24, n_chunks - 1))
    chunk = base + (1 if target < extra else 0)
    res = _run_chunk_worker((render_rbds(rbd), chunk, (target + 1) * stride,
                             10.0, 10.0, False, 0, ""))
    assert res["done"] == chunk


def test_shared_stream_jumped_exactly_once():
    """Two blocks sharing a `SysStream` alias the same `RandomGen` object
    (`make_rng`, stream>200), so the parallel stream-jump must advance
    each distinct underlying stream once, not once per consumer."""
    from raptor.core.engine.driver import build_engine_ctx
    from raptor.core.rng import _A, _M

    rbd = load_rbd(os.path.join(GOLD, "SharedStreamTie", "input.rbd"))
    _, base = build_engine_ctx(rbd, num_runs=1, stream_jump=0)
    _, jumped = build_engine_ctx(rbd, num_runs=1, stream_jump=12345)

    b0 = list(base.rng_fail_by_block.values())
    j0 = list(jumped.rng_fail_by_block.values())
    assert b0[0] is b0[1], "blocks must alias the same shared RandomGen"
    assert j0[0] is j0[1]

    expected = (pow(_A, 12345, _M) * b0[0].stream._x) % _M
    assert j0[0].stream._x == expected


def test_counting_stream_draws_the_same_numbers_as_the_plain_one():
    from raptor.core.rng import CountingStream, RaptorStream
    plain, counting = RaptorStream(12345, antithetic=True), CountingStream(12345, antithetic=True)
    assert [plain.uniform() for _ in range(50)] == [counting.uniform() for _ in range(50)]
    assert counting.draws == 50


def test_a_chunk_reports_how_many_draws_it_used_and_stays_in_its_segment():
    from raptor.core.engine.runner import _run_chunk_worker
    from raptor.core.fileio.rbds import render_rbds
    rbd = load_rbd(os.path.join(GOLD, "TwoBlockRedundancy", "input.rbd"))
    result = _run_chunk_worker((render_rbds(rbd), 2, 1000, 10.0, 720.0, False, 0, ""))
    assert 0 < result["max_draws"] < 1_000_000


def test_a_chunk_that_overruns_its_segment_is_refused():
    import pytest
    from raptor.core.engine.errors import StreamBudgetExceeded
    from raptor.core.engine.runner import check_chunk_draw_budget
    check_chunk_draw_budget(100, 100)
    with pytest.raises(StreamBudgetExceeded, match="not independent"):
        check_chunk_draw_budget(101, 100)


def test_count_stream_draws_swaps_each_shared_stream_once_and_leaves_wrapped_ones_alone() -> None:
    from types import SimpleNamespace

    from raptor.core.engine.driver import count_stream_draws
    from raptor.core.rng import CountingStream, RandomGen, RaptorStream

    shared = RandomGen(stream=RaptorStream(seed=7))
    own = RandomGen(stream=RaptorStream(seed=8))
    wrapped = SimpleNamespace(rng=own)          # not a `RandomGen`: what the /sd recorder returns
    ctx = SimpleNamespace(sys_streams={1: shared}, rng_fail_by_block={1: shared, 2: own},
                          rng_repair_by_block={3: wrapped}, rng_by_event={})
    counting = count_stream_draws(ctx)
    assert len(counting) == 2                    # `shared` reached three times, swapped once
    assert isinstance(shared.stream, CountingStream) and isinstance(own.stream, CountingStream)
    assert ctx.rng_repair_by_block[3] is wrapped


def test_progress_moves_between_chunk_merges():
    """Progress came only from merged chunks (in order), so a long run sat
    still; workers now count each finished run."""
    rbd = load_rbd(os.path.join(GOLD, "TwoBlockRedundancy", "input.rbd"))
    seen = []
    run_simulation(rbd, num_runs=40, num_workers=2,
                   progress=lambda d, t: seen.append(d))
    assert seen and seen[-1] == 40
    assert seen == sorted(seen)
    # "More than one update" is the property under test: progress must move
    # before the final chunk merge. How MANY distinct values arrive is
    # scheduling-dependent (a loaded machine delivers coarser batches), so
    # asserting a count made this fail under `pytest -n 8` while passing
    # alone -- see the flake note in CONTRIBUTING.
    assert len(set(seen)) >= 2


def test_stop_keeps_the_runs_of_a_chunk_still_in_flight(monkeypatch):
    """Stop used to keep only chunks that had finished. A big batch has few,
    large chunks, so stopping after 70,000 counted runs kept none of them
    ("no runs complete"). Workers now hand back the runs they had done."""
    from raptor.core.engine import runner
    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 2)
    rbd = load_rbd(os.path.join(GOLD, "TwoBlockRedundancy", "input.rbd"))
    seen: list[int] = []
    sink: list = []
    meta: dict = {}
    total = 200_000
    logs = run_simulation(rbd, num_runs=total, num_workers=2, _report_sink=sink,
                          progress=lambda d, t: seen.append(d),
                          stop_check=lambda: bool(seen) and seen[-1] >= 20,
                          metadata_sink=meta)
    assert 20 <= len(logs) < total              # runs of an unfinished chunk are kept
    assert len(sink) == len(logs)
    assert [row.run_number for row in sink] == list(range(1, len(sink) + 1))
    assert meta.get("stopped") is True


# --- the steering hooks and sinks of both run paths -------------------------------------------
class _FlagStub:
    """Stands in for a `multiprocessing.Event` / `Value` inside this process."""

    def __init__(self, is_set: bool = False) -> None:
        self.set_ = is_set
        self.value = 0

    def is_set(self) -> bool:
        return self.set_

    def set(self) -> None:
        self.set_ = True

    def get_lock(self):
        import contextlib
        return contextlib.nullcontext()


def _two_block():
    return load_rbd(os.path.join(GOLD, "TwoBlockRedundancy", "input.rbd"))


def test_progress_raising_run_aborted_stops_a_parallel_batch(monkeypatch):
    from raptor.core.engine import runner
    from raptor.core.engine.errors import RunAborted
    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 4)

    def stop_after_first(done, total):
        raise RunAborted()

    logs = run_simulation(_two_block(), num_runs=200_000, num_workers=2, progress=stop_after_first)
    assert len(logs) < 200_000


def test_pause_check_is_polled_while_a_parallel_batch_runs():
    polled = []
    run_simulation(_two_block(), num_runs=8, num_workers=2, pause_check=lambda: polled.append(1))
    assert polled


def test_a_parallel_batch_fills_every_output_sink():
    rbd = load_rbd(os.path.join(GOLD, "Capacity1", "input.rbd"))
    cap: list[str] = []
    ao: list[str] = []
    cost: list[str] = []
    meta: dict = {}
    run_simulation(rbd, num_runs=4, num_workers=2, _capacity_sink=cap, _ao_sink=ao, _cost_sink=cost,
                   metadata_sink=meta)
    assert cap and ao
    assert len(meta["negative_draws"]) == 4
    assert sum("End_of_Run_" in line for line in cap) == 4
    assert sum(line.startswith("SimulationTime") for line in cap) == 1


def test_a_worker_spools_its_capacity_rows_instead_of_returning_them(tmp_path):
    """Capacity rows grow with runs x sample intervals; a worker must hand
    back line counts and a file, not one list per run (the bug that made a
    parallel long-horizon batch hold a chunk's whole capacity output)."""
    from raptor.core.engine import runner
    from raptor.core.fileio.rbds import render_rbds

    rbd = load_rbd(os.path.join(GOLD, "Capacity1", "input.rbd"))
    payload = (render_rbds(rbd), 2, 1000, 10.0, 720.0, False, 0, "",
               None, None, None, (str(tmp_path),))
    result = runner._run_chunk_worker(payload)
    assert result["cap"] == []
    assert result["cap_path"]
    assert sum(result["cap_counts"]) > 0
    lines = pathlib.Path(result["cap_path"]).read_text().splitlines()
    assert len(lines) == sum(result["cap_counts"])
    os.remove(result["cap_path"])


def test_a_worker_spools_its_cost_rows_and_the_batch_reads_the_same(tmp_path):
    """The interim cost report is the largest recording: a worker hands back
    a file, and the merged report is the one the in-memory path gives."""
    from raptor.core.engine import runner
    from raptor.core.fileio.rbds import render_rbds
    from raptor.core.result_streams import ResultStream

    rbd = load_rbd(os.path.join(GOLD, "FactoryDemo", "input.rbd"))
    payload = (render_rbds(rbd), 2, 1000, 10.0, 100.0, False, 0, "",
               None, None, None, None, (str(tmp_path),))
    result = runner._run_chunk_worker(payload)
    assert result["cost"] == []
    assert os.path.getsize(result["cost_path"]) > 0
    os.remove(result["cost_path"])

    def batch(sink):
        run_simulation(rbd, num_runs=4, num_workers=2, _cost_sink=sink,
                       cost_plot_interval=100.0, seed=7)
        return [row for row in sink if not row.startswith("Interim Cost Report")]

    stream = ResultStream("cost", directory=str(tmp_path))
    try:
        rows = batch(stream)
        assert rows and rows == batch([])
        assert list(tmp_path.iterdir()) == [pathlib.Path(stream.path)]
    finally:
        stream.close()


def test_a_worker_without_its_spool_module_returns_rows_instead_of_failing(
        monkeypatch, tmp_path):
    """A GUI can outlive the checkout it started from. A worker spawned
    after an update must not fail the batch because the new runner's
    lazy ``run_figures`` import is absent from the old install; it falls
    back to returning full rows, which the parent already supports."""
    import builtins

    from raptor.core.engine import runner
    from raptor.core.fileio.rbds import render_rbds

    real_import = builtins.__import__

    def blocked_import(name, *args, **kwargs):
        if name == "raptor.core.engine.run_figures":
            raise ModuleNotFoundError(
                "No module named 'raptor.core.engine.run_figures'", name=name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked_import)
    payload = (render_rbds(_two_block()), 2, 1000, 10.0, 720.0,
               False, 0, "", None, None, (str(tmp_path),))
    result = runner._run_chunk_worker(payload)
    assert result["done"] == 2
    assert result["reports_file"] is None
    assert len(result["reports"]) == 2


def test_a_worker_told_to_stop_hands_back_only_the_runs_it_finished(monkeypatch):
    from raptor.core.engine import runner
    from raptor.core.fileio.rbds import render_rbds
    payload = (render_rbds(_two_block()), 5, 1000, 10.0, 720.0, False, 0, "")
    monkeypatch.setattr(runner, "_STOP_FLAG", _FlagStub(is_set=True))
    result = runner._run_chunk_worker(payload)
    assert result["done"] == 0 and result["logs"] == [] and result["negative_draws"] == []


def test_a_worker_counts_its_runs_and_raises_the_runaway_flag(monkeypatch):
    from raptor.core.engine import runner
    from raptor.core.fileio.rbds import render_rbds

    class Runaway(runner.SingleRunDriver):
        def finalize(self, *a, **k):
            out = super().finalize(*a, **k)
            self.hit_safety_bound = True
            return out

    runaway, counter = _FlagStub(), _FlagStub()
    monkeypatch.setattr(runner, "SingleRunDriver", Runaway)
    monkeypatch.setattr(runner, "_RUNAWAY_FLAG", runaway)
    monkeypatch.setattr(runner, "_RUNS_DONE", counter)
    result = runner._run_chunk_worker((render_rbds(_two_block()), 2, 1000, 10.0, 720.0, False, 0, ""))
    assert runaway.is_set() and result["runaway"] == 2 and counter.value == 2


def test_the_worker_start_up_records_its_flags():
    from raptor.core.engine import runner
    saved = (runner._RUNAWAY_FLAG, runner._RUNS_DONE, runner._STOP_FLAG)
    try:
        flag, counter, stop = _FlagStub(), _FlagStub(), _FlagStub()
        runner._init_chunk_worker(flag, counter, stop)
        assert (flag, counter, stop) == (runner._RUNAWAY_FLAG, runner._RUNS_DONE, runner._STOP_FLAG)
    finally:
        runner._RUNAWAY_FLAG, runner._RUNS_DONE, runner._STOP_FLAG = saved


def test_a_sequential_batch_honours_skip_stop_and_progress_abort():
    from raptor.core.engine.errors import RunAborted
    rbd = _two_block()

    skips = iter([True])
    kept = run_simulation(rbd, num_runs=3, skip_check=lambda: next(skips, False), stop_check=lambda: False)
    assert len(kept) == 2                       # the first run was abandoned, the rest went on

    stopped = run_simulation(rbd, num_runs=50, stop_check=lambda: True)
    assert len(stopped) < 50

    def abort(done, total):
        raise RunAborted()
    aborted = run_simulation(rbd, num_runs=50, progress=abort)
    assert len(aborted) == 1


def test_a_chunk_builds_interim_cost_rows_only_when_asked():
    """A worker used to build the interim cost tables of every run and then
    throw them away: on a long horizon that took more time than the run
    itself, so a parallel batch ran slower than a sequential one (#674)."""
    from raptor.core.engine import runner
    from raptor.core.fileio.rbds import render_rbds

    text = render_rbds(load_rbd(os.path.join(GOLD, "NestedHierarchyCost", "input.rbd")))
    head = (text, 2, 1000, 10.0, 720.0, False, 0, "", None, None, None, None, None)
    assert runner._run_chunk_worker((*head, False))["cost"] is None
    assert runner._run_chunk_worker((*head, True))["cost"]
    # An older payload, without the field, keeps the old behaviour.
    assert runner._run_chunk_worker(head)["cost"]


def test_a_parallel_batch_asks_its_chunks_for_cost_exactly_when_it_was_asked(monkeypatch):
    """Asking for interim cost can change the draw order of a phased model,
    so the chunks must ask exactly when the parent did."""
    from raptor.core.engine import runner

    seen: list[bool] = []
    real = runner._run_chunks_in_pool

    def spy(mp_ctx, payloads, *a, **k):
        seen.extend(p[13] for p in payloads)
        return real(mp_ctx, payloads, *a, **k)

    monkeypatch.setattr(runner, "_run_chunks_in_pool", spy)
    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 2)
    rbd = load_rbd(os.path.join(GOLD, "NestedHierarchyCost", "input.rbd"))
    run_simulation(rbd, num_runs=2, num_workers=2)
    assert seen == [False, False]
    seen.clear()
    run_simulation(rbd, num_runs=2, num_workers=2, _cost_sink=[])
    assert seen == [True, True]


def test_a_chunk_samples_the_availability_plot_only_when_asked():
    """A chunk sampled the plot every interval of every run and threw the
    rows away when nobody asked for them: about a third of the time of an
    importance variant batch on a long horizon (#674)."""
    from raptor.core.engine import runner
    from raptor.core.fileio.rbds import render_rbds

    text = render_rbds(_two_block())
    head = (text, 2, 1000, 10.0, 720.0, False, 0, "",
            None, None, None, None, None, False, None)
    assert runner._run_chunk_worker((*head, False))["ao"] == []
    assert runner._run_chunk_worker((*head, True))["ao"]
    # An older payload, without the field, keeps the old behaviour.
    assert runner._run_chunk_worker(head)["ao"]


def test_a_parallel_batch_asks_its_chunks_for_the_plot_exactly_when_asked(monkeypatch):
    from raptor.core.engine import runner

    seen: list[bool] = []
    real = runner._run_chunks_in_pool

    def spy(mp_ctx, payloads, *a, **k):
        seen.extend(p[15] for p in payloads)
        return real(mp_ctx, payloads, *a, **k)

    monkeypatch.setattr(runner, "_run_chunks_in_pool", spy)
    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 2)
    run_simulation(_two_block(), num_runs=2, num_workers=2)
    assert seen == [False, False]
    seen.clear()
    ao: list[str] = []
    run_simulation(_two_block(), num_runs=2, num_workers=2, _ao_sink=ao)
    assert seen == [True, True] and len(ao) > 1


def test_a_store_that_keeps_few_logs_still_hands_every_run_to_the_fold(tmp_path, monkeypatch):
    """The downtime attribution replays every run's log. With the store's
    "first N runs" limit applied in each worker, every chunk kept only its
    first N, so the GUI's drivers of a 1,000-trial batch on several cores
    came from 64 trials (one a chunk) and said so in no way."""
    from raptor.core.engine import runner
    from raptor.core.event_log_store import EventLogStore

    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 4)
    store = EventLogStore(str(tmp_path), keep=1)
    seen: list[int] = []
    run_simulation(_two_block(), num_runs=8, num_workers=2, logs_store=store,
                   _on_run=lambda done: seen.append(len(done.logs)))
    assert len(seen) == 8
    assert all(n > 0 for n in seen)          # every run's full log
    assert len(store) == 8 and store.kept_runs == 1   # the limit still holds
