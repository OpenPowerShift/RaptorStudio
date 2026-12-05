"""`run_simulation_with_reports` options and the worker's disk spool, run
through the engine tier (no GUI import, so the coverage floors see them),
and the conditional-life bisection's iteration caps."""
from __future__ import annotations

import math
import os
from pathlib import Path

from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd

GOLD = Path(__file__).resolve().parents[1] / "golden"


def _two_block():
    return load_rbd(os.path.join(GOLD, "TwoBlockRedundancy", "input.rbd"))


def test_count_draws_works_without_a_metadata_sink():
    """The draw count needs somewhere to keep its tally; with no sink the
    runner makes its own instead of failing."""
    _logs, eor, fin = run_simulation_with_reports(
        _two_block(), 2, collect_logs=False, count_draws=True, date="fixed")
    assert eor and fin


def test_end_of_run_text_goes_to_the_sink_and_progress_is_reported():
    """With a sink, the End_Of_Run text goes there (the returned list is
    empty: the GUI keeps it off the heap). Each run's block is written as
    the run finishes, so the only report step left to announce is the Final
    Results report."""
    sink: list[str] = []
    steps: list[tuple[int, int, str]] = []
    _logs, eor, fin = run_simulation_with_reports(
        _two_block(), 3, collect_logs=False, date="fixed",
        end_of_run_sink=sink,
        report_progress=lambda done, total, label: steps.append((done, total, label)))
    assert eor == [] and fin
    assert sink[0].startswith("End_Of_Run Report for")
    assert steps == [(3, 3, "Final results report")]


def test_a_worker_spools_its_availability_rows_to_disk(tmp_path):
    """A chunk whose parent keeps the availability plot on disk writes its
    rows to a file beside it and hands back only the path."""
    from raptor.core.engine import runner
    from raptor.core.fileio.rbds import render_rbds
    payload = (render_rbds(_two_block()), 2, 1000, 10.0, 720.0, False, 0, "",
               str(tmp_path))
    result = runner._run_chunk_worker(payload)
    assert result["ao"] == [] and result["ao_path"]
    spooled = Path(result["ao_path"])
    assert spooled.is_file() and spooled.stat().st_size > 0


def test_bisection_stops_at_its_caps_when_the_survival_function_never_answers(monkeypatch):
    """A survival function that never compares (NaN) must not hang the
    run: the bracket stops growing after its cap and the halving stops
    after its own, still returning a finite time past the age."""
    from raptor.core.analytical import survival
    from raptor.core.engine import conditional_life
    monkeypatch.setattr(survival, "sf", lambda code, p, t: math.nan)
    t = conditional_life._bisect(11, [1.5, 100.0, 0.0], 50.0, 0.25)
    assert math.isfinite(t) and t >= 50.0


def test_halving_stops_at_its_cap_next_to_zero(monkeypatch):
    """At age 0 with the target already met everywhere, the halving walks
    toward 0, where doubles never run out; it stops at 200 steps with a
    time still past the age."""
    from raptor.core.analytical import survival
    from raptor.core.engine import conditional_life
    monkeypatch.setattr(survival, "sf", lambda code, p, t: 0.0)
    t = conditional_life._bisect(11, [1.5, 100.0, 0.0], 0.0, 0.25)
    assert t == 2.0 ** -200


def test_parallel_capacity_lines_keep_one_block_per_run():
    """Workers used to hand back their runs' capacity lines without the
    End_of_Run markers, so every run of a chunk parsed as one: lost
    capacity under -j 4 read 37 % high. The merged lines must be the file
    the sequential path writes, run for run (header, rows, marker)."""
    from raptor.api.series import parse_capacity_runs
    rbd = load_rbd(os.path.join(GOLD, "Capacity1", "input.rbd"))
    sequential: list[str] = []
    run_simulation_with_reports(rbd, 6, collect_logs=False, date="fixed",
                                capacity_sink=sequential)
    parallel: list[str] = []
    run_simulation_with_reports(rbd, 6, collect_logs=False, date="fixed",
                                capacity_sink=parallel, num_workers=2)
    assert len(parse_capacity_runs("\n".join(sequential))) == 6
    assert len(parse_capacity_runs("\n".join(parallel))) == 6
    assert parallel[0] == sequential[0] == "SimulationTime        Flow       Capacity"
    markers = [line for line in parallel if "End_of_Run_" in line]
    assert [m.strip("*") for m in markers] == [f"End_of_Run_{i}" for i in range(1, 7)]


def test_a_live_logs_sink_receives_each_run():
    """The live Event Log panel's rows hook is fed the same run logs the
    batch returns, as each run ends."""
    from raptor.core.engine.runner import run_simulation
    live: list[list[str]] = []
    logs = run_simulation(_two_block(), 3, logs_sink=live)
    assert len(logs) == 3 and live == logs
    assert all(live)


def test_a_capacity_sink_stays_empty_without_capacity_data():
    """A capacity sink is not given a header or separators for a model
    whose runs have no capacity report: an empty file means no capacity
    data, not an invented one."""
    from raptor.core.engine.runner import run_simulation
    capacity: list[str] = []
    logs = run_simulation(_two_block(), 2, _capacity_sink=capacity)
    assert len(logs) == 2
    assert capacity == []


def test_stop_between_runs_is_reported_in_metadata():
    from raptor.core.engine.runner import run_simulation
    meta: dict = {}
    logs = run_simulation(_two_block(), 3, stop_check=lambda: True,
                          metadata_sink=meta)
    assert logs == []
    assert meta.get("stopped") is True and meta.get("runs_completed") == 0


def test_progress_abort_is_reported_in_metadata():
    """A GUI Stop raised from the after-run progress hook keeps the run
    that just finished and records the stopped batch."""
    from raptor.core.engine.errors import RunAborted
    from raptor.core.engine.runner import run_simulation
    meta: dict = {}

    def abort(_done, _total):
        raise RunAborted()

    logs = run_simulation(_two_block(), 3, progress=abort,
                          metadata_sink=meta)
    assert len(logs) == 1
    assert meta.get("stopped") is True and meta.get("runs_completed") == 1


def test_a_parallel_runaway_reaches_the_metadata(monkeypatch):
    """A worker that hits the anti-runaway bound must not be silent: the
    parent records the count in `metadata_sink` after the parallel merge."""
    from raptor.core.engine.runner import run_simulation
    monkeypatch.setenv("RAPTOR_SAFETY_BOUND", "500")
    rbd = _two_block()
    row = rbd.section("SYSTEM_DATA").rows[0]
    row["TerminationType"], row["TermCondition"] = "FailSim", "1000000"
    meta: dict = {}
    logs = run_simulation(rbd, 4, num_workers=2, collect_logs=False,
                          metadata_sink=meta)
    assert len(logs) == 4
    assert meta.get("runaway_runs", 0) >= 1


def test_a_worker_spools_its_event_logs_to_disk(tmp_path, monkeypatch):
    """The parent gives a worker a spool directory instead of taking every
    run's log back over the process boundary; the worker hands back the
    file, and reading it removes it."""
    from raptor.core.engine import runner
    from raptor.core.event_log_store import read_detached
    from raptor.core.fileio.rbds import render_rbds
    monkeypatch.setattr(runner, "_PERMITS", None)
    payload = (render_rbds(_two_block()), 2, 1000, 10.0, 720.0, True, 0,
               "", None, (str(tmp_path),))
    result = runner._run_chunk_worker(payload)
    assert result["logs"] == [] and result["logs_file"]
    runs = list(read_detached(*result["logs_file"]))
    assert len(runs) == 2 and all(runs)
    assert not Path(result["logs_file"][0]).exists()


def test_a_worker_waiting_for_a_core_stops_without_running(monkeypatch):
    """Stop while a worker is waiting for a run permit: it must return an
    empty chunk rather than run anyway."""
    from raptor.core.engine import runner
    from raptor.core.fileio.rbds import render_rbds

    class _NoPermit:
        def acquire(self, timeout=None):
            return False

    class _Stopped:
        def is_set(self):
            return True

    monkeypatch.setattr(runner, "_PERMITS", _NoPermit())
    monkeypatch.setattr(runner, "_STOP_FLAG", _Stopped())
    result = runner._run_chunk_worker(
        (render_rbds(_two_block()), 2, 1000, 10.0, 720.0, False, 0, ""))
    assert result["done"] == 0 and result["logs"] == []


def test_skip_and_mid_run_stop_are_counted_in_metadata():
    """A skipped run and a Stop that lands inside a run are both visible
    in the metadata a GUI uses to explain the batch."""
    from raptor.core.engine.runner import run_simulation

    skipped_meta: dict = {}
    skips = iter([True])
    kept = run_simulation(_two_block(), 3,
                          skip_check=lambda: next(skips, False),
                          stop_check=lambda: False,
                          metadata_sink=skipped_meta)
    assert len(kept) == 2 and skipped_meta.get("skipped") == 1

    stopped_meta: dict = {}
    calls = 0

    def stop_mid_run() -> bool:
        nonlocal calls
        calls += 1
        return calls > 1

    stopped = run_simulation(_two_block(), 3, stop_check=stop_mid_run,
                             metadata_sink=stopped_meta)
    assert stopped == [] and stopped_meta.get("stopped") is True
