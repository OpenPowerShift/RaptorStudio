"""The downtime attribution replayed one run at a time as each run finishes
(`BatchAttribution`, fed by the runner's `on_run` hook) must give exactly the
result of replaying the whole batch afterwards (`attribute_batch` from the
logs and the capacity sink): same dicts, compared with ``==``."""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from raptor.api.insight.attribution import BatchAttribution, attribute_batch, batch_fold
from raptor.api.insight.capacity_attribution import CapacityFold, capacity_runs
from raptor.api.progress import Cancelled
from raptor.core.engine import runner
from raptor.core.engine.runner import RunDone, run_simulation_with_reports
from raptor.core.fileio.model_file import load_model_file

REPO = Path(__file__).resolve().parents[3]
MODELS = {
    "two_block": "tests/golden/TwoBlockRedundancy/input.rbd",
    "hierarchy": "tests/golden/HierarchyExample/input.rbd",
    "capacity": "tests/golden/Capacity1/input.rbd",
    "cyclesim": "tests/golden/CYCLESIM/input.rbd",
    "cost": "tests/golden/NestedHierarchyCost/input.rbd",
}
RUNS = 3


def _batch(name, workers=1, **kw):
    rbd = load_model_file(REPO / MODELS[name])
    fold = batch_fold(rbd, capacity=True)
    cap: list[str] = []
    logs, _eor, _fin = run_simulation_with_reports(
        rbd, RUNS, date="fixed", capacity_sink=cap,
        cost_sink=[] if name == "cost" else None, num_workers=workers,
        on_run=fold.add, **kw)
    return rbd, fold, logs, cap


@pytest.mark.parametrize("workers", [1, 2], ids=["sequential", "parallel"])
@pytest.mark.parametrize("name", sorted(MODELS))
def test_the_fold_is_the_replay_of_the_whole_batch(name, workers, monkeypatch):
    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 3)
    rbd, fold, logs, cap = _batch(name, workers)
    replay = attribute_batch(rbd, logs, capacity_lines=cap, units="h")
    assert replay is not None
    assert attribute_batch(rbd, None, folded=fold, units="h") == replay


def test_no_event_log_gives_no_attribution_either_way():
    rbd, fold, logs, cap = _batch("capacity", collect_logs=False)
    assert not any(logs)
    assert attribute_batch(rbd, logs, capacity_lines=cap) is None
    assert attribute_batch(rbd, None, folded=fold) is None


def test_a_stopped_batch_folds_its_partial_log_as_the_replay_does():
    calls = {"n": 0}

    def stop_check():
        calls["n"] += 1
        return calls["n"] > 60

    rbd, fold, logs, cap = _batch("capacity", stop_check=stop_check,
                                  keep_partial_logs=True)
    assert 0 < len(logs) < RUNS + 1
    assert attribute_batch(rbd, None, folded=fold) == attribute_batch(
        rbd, logs, capacity_lines=cap)


def _fields(track):
    return (track.flow_points, track.generated, dict(track.standalone),
            dict(track.dependencies), track.rule, track.notes)


def test_each_run_s_track_is_its_slice_of_the_whole_sink():
    rbd = load_model_file(REPO / MODELS["capacity"])
    seen: list[RunDone] = []
    cap: list[str] = []
    run_simulation_with_reports(rbd, RUNS, date="fixed", capacity_sink=cap,
                                collect_logs=False, on_run=seen.append)
    fold = CapacityFold(rbd)
    per_run = [fold.track(done.cap_lines) for done in seen]
    whole = capacity_runs(rbd, cap)
    assert whole is not None and len(whole) == RUNS
    assert [_fields(t) for t in per_run] == [_fields(t) for t in whole]


def test_a_run_without_a_track_shifts_the_pairing_as_the_batch_does():
    """The batch pairs logs and tracks by position after parsing the sink, so
    a run with no flow rows hands its slot to the next run's track. The fold
    must pair the same way, not by run."""
    rbd = load_model_file(REPO / MODELS["capacity"])
    seen: list[RunDone] = []
    run_simulation_with_reports(rbd, RUNS, date="fixed", capacity_sink=[],
                                on_run=seen.append)
    dropped = [seen[0]._replace(cap_lines=None), *seen[1:]]
    sink = ["SimulationTime        Flow       Capacity"]
    for k, done in enumerate(dropped):
        sink += [*(done.cap_lines or []), "", "*" * 30 + f"End_of_Run_{k + 1}" + "*" * 30, ""]
    fold = BatchAttribution(rbd, capacity=True)
    for done in dropped:
        fold.add(done)
    replay = attribute_batch(rbd, [d.logs for d in dropped], capacity_lines=sink)
    assert fold.result(units="") == replay


def test_stop_during_the_batch_cancels_the_fold():
    rbd = load_model_file(REPO / MODELS["two_block"])
    abort = threading.Event()
    fold = batch_fold(rbd, abort=abort)

    def progress(done, total):
        if done == 1:
            abort.set()

    run_simulation_with_reports(rbd, RUNS, date="fixed", on_run=fold.add,
                                progress=progress)
    with pytest.raises(Cancelled):
        attribute_batch(rbd, None, folded=fold)


def test_a_failure_while_folding_never_fails_the_batch(monkeypatch):
    from raptor.api.insight import attribution
    rbd = load_model_file(REPO / MODELS["two_block"])
    fold = batch_fold(rbd)

    def boom(*_a, **_k):
        raise RuntimeError("replay broke")

    monkeypatch.setattr(attribution, "attribute_trial", boom)
    logs, _eor, fin = run_simulation_with_reports(rbd, RUNS, date="fixed",
                                                  on_run=fold.add)
    assert len(logs) == RUNS and fin
    with pytest.raises(RuntimeError, match="replay broke"):
        attribute_batch(rbd, None, folded=fold)
