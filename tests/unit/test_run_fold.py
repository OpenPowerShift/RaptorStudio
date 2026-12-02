"""The End-of-Run report is built one run at a time as each run finishes
(`runner._RunFold`), not in a loop after the batch. The text must be what the
old end-of-batch loop gave: here it is checked against that loop, rebuilt
from the batch's own `RunReportData` afterwards, for sequential and
parallel batches, a stopped batch, and a parallel batch whose chunks finish
in reverse order."""
from __future__ import annotations

import multiprocessing
import threading

import pytest

from raptor.core.engine import runner
from raptor.core.engine.errors import RunAborted
from raptor.core.engine.load import load_model
from raptor.core.engine.reports import build_end_of_run_report, build_final_results_report
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.model_file import load_model_file

MODELS = {
    "two_block": ("tests/golden/TwoBlockRedundancy/input.rbd", False),
    "hierarchy": ("tests/golden/HierarchyExample/input.rbd", False),
    "capacity": ("tests/golden/Capacity1/input.rbd", False),
    "cyclesim": ("tests/golden/CYCLESIM/input.rbd", False),
    "cost": ("tests/golden/NestedHierarchyCost/input.rbd", True),
}
RUNS = 4


def _expected(rbd, data, date):
    """The old end-of-batch loop (and the Final Results call it made)."""
    model = load_model(rbd)
    eor = [f"End_Of_Run Report for {rbd.file_name}  {date}", ""]
    for run_data in data:
        eor.extend(build_end_of_run_report(run_data, model.blocks_by_id))
    final = build_final_results_report(
        data, model.blocks_by_id, rbd.file_name, model.run_length, date,
        termination_type=model.termination_type,
        stats_reset=any(rd.stats_start_time > 0.0 for rd in data),
        start_stats=model.stats_start_time)
    return eor, final


def _run(path, cost, workers, **kw):
    rbd = load_model_file(path)
    data: list = []
    seen: list = []
    logs, eor, final = run_simulation_with_reports(
        rbd, RUNS, date="fixed", report_sink=data, capacity_sink=[],
        cost_sink=[] if cost else None, num_workers=workers,
        on_run=seen.append, **kw)
    return rbd, data, seen, logs, eor, final


@pytest.mark.parametrize("workers", [1, 2], ids=["sequential", "parallel"])
@pytest.mark.parametrize("name", sorted(MODELS))
def test_each_run_s_report_is_what_the_end_of_batch_loop_gave(name, workers,
                                                             monkeypatch):
    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 4)
    path, cost = MODELS[name]
    rbd, data, seen, logs, eor, final = _run(path, cost, workers)
    assert len(data) == RUNS
    assert (eor, final) == _expected(rbd, data, "fixed")
    # one hook call per run, in run order, numbered as the reports are
    assert [d.position for d in seen] == list(range(RUNS))
    assert [d.row.run_number for d in seen] == list(range(1, RUNS + 1))
    assert [d.logs for d in seen] == logs


@pytest.mark.parametrize("workers", [1, 2], ids=["sequential", "parallel"])
def test_a_stopped_batch_reports_only_the_runs_it_kept(workers, monkeypatch):
    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 4)

    def stop_after_two(done, total):
        if done >= 2:
            raise RunAborted()

    rbd, data, seen, _logs, eor, final = _run(
        MODELS["two_block"][0], False, workers, progress=stop_after_two)
    if workers == 1:
        assert len(data) == 2
    assert (eor, final) == _expected(rbd, data, "fixed")
    assert [d.row for d in seen] == data


def test_a_run_stop_abandons_is_handed_over_as_interrupted():
    """Stop mid-run with `keep_partial_logs`: the partial log is kept (the
    downtime replay reads it), so the hook hears of it, with no report."""
    rbd = load_model_file(MODELS["two_block"][0])
    calls = {"n": 0}

    def stop_check():
        calls["n"] += 1
        return calls["n"] > 40

    data: list = []
    seen: list = []
    logs, eor, final = run_simulation_with_reports(
        rbd, RUNS, date="fixed", report_sink=data, stop_check=stop_check,
        keep_partial_logs=True, on_run=seen.append)
    assert seen and seen[-1].interrupted and seen[-1].row is None
    assert [d.logs for d in seen] == logs
    assert len(data) == len(logs) - 1
    assert (eor, final) == _expected(rbd, data, "fixed")


# --- a parallel batch whose chunks finish in reverse order ------------------

class _Result:
    def __init__(self, ctx, index, value):
        self._ctx, self._index, self._value = ctx, index, value

    def wait(self, timeout=None):
        with self._ctx.lock:
            self._ctx.clock += 1

    def ready(self):
        # the last chunk handed out is ready first, the first one last
        return self._ctx.clock >= self._ctx.handed - self._index

    def get(self):
        assert self.ready()
        self._ctx.ready_order.append(self._index)
        return self._value


class _Pool:
    def __init__(self, ctx):
        self._ctx = ctx

    def apply_async(self, fn, args):
        index = self._ctx.handed
        self._ctx.handed += 1
        return _Result(self._ctx, index, fn(*args))

    def terminate(self):
        pass

    def close(self):
        pass

    def join(self):
        pass


class _ReverseCtx:
    """A multiprocessing context that runs each chunk in this process and
    makes the results ready in reverse order."""

    def __init__(self):
        self.lock = threading.Lock()
        self.clock = 0
        self.handed = 0
        self.ready_order: list[int] = []

    def Event(self):
        return threading.Event()

    def Value(self, typecode, value):
        return multiprocessing.Value(typecode, value)

    def Semaphore(self, n):
        return threading.Semaphore(n)

    def Pool(self, workers, initializer=None, initargs=()):
        # no initializer: the worker globals stay unset in this process
        return _Pool(self)


def test_chunks_finishing_out_of_order_are_merged_in_order(monkeypatch):
    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 4)
    path = MODELS["capacity"][0]
    _rbd, _ref_data, _seen, ref_logs, ref_eor, ref_final = _run(path, False, 4)

    fake = _ReverseCtx()
    monkeypatch.setattr(multiprocessing, "get_context", lambda *_a: fake)
    rbd, data, seen, logs, eor, final = _run(path, False, 4)
    assert fake.ready_order == [3, 2, 1, 0]
    assert [d.position for d in seen] == list(range(RUNS))
    assert logs == ref_logs
    assert (eor, final) == (ref_eor, ref_final)
    assert (eor, final) == _expected(rbd, data, "fixed")
