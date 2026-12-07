"""The downtime attribution replayed one run at a time as each run finishes
(`BatchAttribution`, fed by the runner's `on_run` hook) must give exactly the
result of replaying the whole batch afterwards (`attribute_batch` from the
logs and the capacity sink): same dicts, compared with ``==``."""
from __future__ import annotations

import gc
import threading
import tracemalloc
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
    "phasing3": "tests/golden/Phasing3/input.rbd",
}
RUNS = 3


def _batch(name, workers=1, capacity=True, **kw):
    rbd = load_model_file(REPO / MODELS[name])
    fold = batch_fold(rbd, capacity=capacity)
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


def test_the_fold_keeps_outage_intervals_off_the_trial_objects():
    """The per-element trial stays small; the intervals, steps and durations
    that grow with outages are in the spool `aggregate` reads once."""
    rbd, fold, _logs, _cap = _batch("two_block", capacity=False)
    assert fold._fold is not None
    assert len(fold.trials) == RUNS and len(fold.extras) == RUNS
    for trial in fold.trials:
        assert trial.kept == [] and trial.red == []
        assert trial.durations == [] and trial.sequence_steps == []
        # The per-element maps are in AttributionFold now, not the trial.
        assert trial.initiated == {} and trial.holding == {}
        assert trial.own_time == {} and trial.names == {}
    result = attribute_batch(rbd, None, folded=fold, units="h")
    assert result is not None
    assert result["outage_durations"]["count"] >= 0
    fold.extras.close()


def test_optional_rollups_do_not_keep_every_trial_map():
    """Hierarchies and phases used to keep `initiated`/`initiator_cause`
    and the phase maps on every trial (about 0.4 MB a run at 900 blocks).
    Their roll-ups are folded as the runs land now."""
    for name in ("hierarchy", "phasing3"):
        rbd, fold, _logs, _cap = _batch(name, capacity=False)
        for trial in fold.trials:
            for attr in ("initiated", "holding", "initiator_cause",
                         "own_time", "phase_time", "phase_red",
                         "phase_initiated", "phase_cause",
                         "phase_initiator_cause", "phase_started",
                         "phase_failures"):
                assert getattr(trial, attr) == {}
        result = attribute_batch(rbd, None, folded=fold, units="h")
        assert result is not None
        if name == "hierarchy":
            assert result["hierarchies"]
        else:
            assert result["phases"]
        fold.extras.close()


def _synthetic_trial(blocks: int):
    from raptor.api.insight.attribution import Initiated, TrialAttribution

    trial = TrialAttribution(span=87_600.0, red_time=100.0, outages=10,
                             failure_outages=5, start=0.0, end=87_600.0)
    for i in range(blocks):
        key = ("block", 10 + i)
        trial.names[key] = f"B{i}"
        trial.initiated[key] = Initiated(outages=1, failures=1, red_time=1.0)
        trial.holding[key] = 2.0
        trial.own_time[key] = {"run": 87_500.0, "repair": 100.0}
        trial.initiator_cause[key] = {"repair": 1.0}
    trial.phase_time = {"Launch": 40.0, "Cruise": 60.0}
    trial.phase_red = {"Launch": 4.0, "Cruise": 6.0}
    trial.phase_initiated = {"Launch": {("block", 10): 4.0},
                             "Cruise": {("block", 10): 6.0}}
    trial.phase_cause = {"Launch": {"repair": 4.0},
                         "Cruise": {"repair": 6.0}}
    return trial


def test_the_fold_does_not_grow_with_runs_times_elements():
    from raptor.api.insight.attribution import AttributionFold

    blocks = 300
    hierarchy = {
        "names": {1: "All"},
        "parent": {1: 0},
        "of": {("block", 10 + i): 1 for i in range(blocks)},
    }
    phases = [{"name": "Launch", "mission": True},
              {"name": "Cruise", "mission": True}]
    tracemalloc.start()
    fold = AttributionFold(phases=phases, hierarchies=hierarchy)
    try:
        for _ in range(10):
            fold.add(_synthetic_trial(blocks))
        gc.collect()
        after_ten = tracemalloc.get_traced_memory()[0]
        for _ in range(30):
            fold.add(_synthetic_trial(blocks))
        gc.collect()
        after_forty = tracemalloc.get_traced_memory()[0]
    finally:
        tracemalloc.stop()
    per_run = (after_forty - after_ten) / 30.0
    # The old per-element arrays and trial maps were ~15 KB a run here; the
    # incremental fold is a few hundred bytes.
    assert per_run < 3_000, per_run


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


# -- partial results while the batch runs (#435) ---------------------------

PARTIAL_MODELS = {**MODELS, "phasing3": "tests/golden/Phasing3/input.rbd"}


@pytest.mark.parametrize("name", ["two_block", "capacity", "hierarchy",
                                  "phasing3"])
def test_partial_after_k_runs_is_the_result_of_a_fold_of_those_k(name):
    """`partial()` after k runs is `result()` of a fold given only those k,
    and asking for partials changes neither later adds nor the final
    result."""
    rbd = load_model_file(REPO / PARTIAL_MODELS[name])
    fold = batch_fold(rbd, capacity=True)
    seen: list[RunDone] = []
    partials: list = []

    def on_run(done):
        seen.append(done)
        fold.add(done)
        partials.append(fold.partial(units="h"))
        partials.append(fold.partial(units="h"))    # twice: no side effect

    assert fold.partial(units="h") is None          # nothing replayed yet
    run_simulation_with_reports(rbd, RUNS, date="fixed", capacity_sink=[],
                                on_run=on_run)
    assert len(seen) == RUNS
    for k in range(1, RUNS + 1):
        alone = batch_fold(rbd, capacity=True)
        for done in seen[:k]:
            alone.add(done)
        expected = alone.result(units="h")
        assert expected is not None and expected["runs"] == k
        assert partials[2 * k - 2] == expected
        assert partials[2 * k - 1] == expected
    untouched = batch_fold(rbd, capacity=True)
    for done in seen:
        untouched.add(done)
    assert fold.result(units="h") == untouched.result(units="h")
    if name == "phasing3":
        # the mission-only block (#422/#436) rides on the partial too
        assert partials[0]["mission"]["excluded"] == ["D301-360_Orbit"]


def test_partial_is_none_once_the_fold_failed_or_was_stopped(monkeypatch):
    from raptor.api.insight import attribution
    rbd = load_model_file(REPO / MODELS["two_block"])
    abort = threading.Event()
    stopped = batch_fold(rbd, abort=abort)
    abort.set()
    run_simulation_with_reports(rbd, 1, date="fixed", on_run=stopped.add)
    assert stopped.cancelled and stopped.partial() is None

    def boom(*_a, **_k):
        raise RuntimeError("replay broke")

    failed = batch_fold(rbd)
    monkeypatch.setattr(attribution, "attribute_trial", boom)
    run_simulation_with_reports(rbd, 1, date="fixed", on_run=failed.add)
    assert failed.error is not None and failed.partial() is None


def test_a_failing_partial_is_logged_not_silenced(caplog):
    """The snapshot used to swallow the AttributeError of a `partial` that
    did not exist; a failure is now logged with its traceback, once."""
    from raptor.gui.ui.partial_results import PartialPublisher

    class Broken:
        calls = 0

        def add(self, done):
            pass

        def partial(self, *, units):
            Broken.calls += 1
            raise AttributeError("no partial")

    published: list = []
    publisher = PartialPublisher(published.append, total=2, fold=Broken())
    with caplog.at_level("ERROR", logger="raptor.gui.ui.partial_results"):
        first = publisher.snapshot()
        second = publisher.snapshot()
    assert first.attribution is None and second.attribution is None
    assert Broken.calls == 1
    records = [r for r in caplog.records
               if r.message == "partial downtime attribution failed"]
    assert len(records) == 1 and records[0].exc_info is not None
