"""A batch's event logs on disk (`raptor.core.event_log_store`), and the run
paths that use it so a large batch does not hold every run in memory."""
from __future__ import annotations

import gc
import os
import tracemalloc
import weakref
from pathlib import Path

import pytest

from raptor.core.engine.eventlog import (
    EventLogFileLines,
    LogLine,
    format_event_log_file,
    format_event_log_line,
)
from raptor.core.event_log_store import (
    DroppedLogs,
    EventLogStore,
    has_lines,
    nonempty_count,
    nonempty_runs,
    read_detached,
    total_lines,
)

REPO = Path(__file__).resolve().parent.parent.parent
EVENTS_MODEL = REPO / "tests" / "golden" / "LadL8CEvents" / "input.rbd"
CAPACITY_MODEL = REPO / "tests" / "golden" / "Capacity2" / "input.rbd"


def _run(n: int) -> list[str]:
    return [format_event_log_line(float(i), "Block", f"B{i}", "Failed", "--",
                                  element_id=i) for i in range(n)]


# -- the store ---------------------------------------------------------------

def test_lines_come_back_with_their_fields():
    store = EventLogStore()
    store.append(_run(3))
    store.append(["plain text"])
    back = store[0]
    assert back == _run(3)
    assert all(isinstance(line, LogLine) for line in back)
    assert [line.element for line in back] == [("block", i) for i in range(3)]
    assert back[2].time == 2.0 and back[2].action == "Failed"
    assert store[1] == ["plain text"] and type(store[1][0]) is str
    store.close()


def test_it_reads_like_a_list_of_runs():
    store = EventLogStore()
    for n in (2, 0, 5):
        store.append(_run(n))
    assert len(store) == 3 and bool(store)
    assert [len(run) for run in store] == [2, 0, 5]
    assert store[-1] == _run(5) and store[1] == []
    assert store[0:2] == [_run(2), []]
    with pytest.raises(IndexError):
        store[3]
    assert store.total_lines == 7 and store.line_count(1) == 0
    assert total_lines(store) == 7 and has_lines(store)
    assert nonempty_count(store) == 2
    assert [len(run) for run in nonempty_runs(store)] == [2, 5]
    store.close()


def test_a_read_run_can_be_changed_without_changing_the_store():
    store = EventLogStore()
    store.append(_run(2))
    store[0].append("extra")
    assert store[0] == _run(2)
    store.close()


def test_helpers_take_plain_lists_too():
    logs = [_run(1), [], _run(2)]
    assert total_lines(logs) == 3 and has_lines(logs)
    assert nonempty_count(logs) == 2
    assert not has_lines([[], []]) and total_lines(None) == 0


def test_keep_stores_only_the_first_runs_and_counts_the_rest():
    store = EventLogStore(keep=2)
    for n in (2, 3, 4):
        store.append(_run(n))
    assert len(store) == 3
    assert store.kept_runs == 2 and store.dropped_runs == 1
    assert [len(run) for run in store] == [2, 3, 0]
    assert store.total_lines == 5 and store.line_count(2) == 0
    assert store[2] == []
    store.close()


def test_keep_zero_stores_no_log_but_keeps_run_positions():
    store = EventLogStore(keep=0)
    store.append(_run(2))
    assert len(store) == 1 and store[0] == []
    assert store.kept_runs == 0 and store.dropped_runs == 1
    assert not store.has_lines and store.total_lines == 0
    store.close()


def test_a_worker_s_kept_runs_survive_adoption():
    worker = EventLogStore(keep=1)
    worker.append(_run(2))
    worker.append(_run(3))
    path, index = worker.detach()
    parent = EventLogStore(keep=1)
    parent.adopt(path, index)
    assert parent.kept_runs == 1 and parent.dropped_runs == 1
    assert [len(run) for run in parent] == [2, 0]
    parent.close()


def test_filtered_keeps_the_same_retention_rule():
    store = EventLogStore(keep=1)
    store.append(_run(2))
    store.append(_run(3))
    filtered = store.filtered(lambda lines: lines)
    assert filtered.kept_runs == 1 and filtered.dropped_runs == 1
    assert [len(run) for run in filtered] == [2, 0]
    filtered.close()
    store.close()


def test_close_and_garbage_collection_remove_the_file():
    store = EventLogStore()
    store.append(_run(1))
    path = store.path
    assert os.path.exists(path)
    store.close()
    assert not os.path.exists(path) and store[0] == []
    other = EventLogStore()
    other.append(_run(1))
    path = other.path
    del other
    gc.collect()
    assert not os.path.exists(path)


def test_a_worker_s_file_is_handed_over_and_removed():
    worker = EventLogStore()
    worker.append(_run(2))
    worker.append(_run(1))
    path, index = worker.detach()
    assert os.path.exists(path)
    assert [len(run) for run in read_detached(path, index)] == [2, 1]
    assert not os.path.exists(path)

    worker = EventLogStore()
    worker.append(_run(4))
    parent = EventLogStore()
    parent.append(_run(1))
    parent.adopt(*worker.detach())
    assert [len(run) for run in parent] == [1, 4] and parent.total_lines == 5
    assert parent[1] == _run(4)
    parent.close()


def test_filtered_applies_to_each_run():
    store = EventLogStore()
    store.extend([_run(3), _run(1)])
    out = store.filtered(lambda run: run[:1])
    assert [len(run) for run in out] == [1, 1]
    store.close()
    out.close()


def test_dropped_logs_count_runs_and_keep_nothing():
    dropped = DroppedLogs()
    dropped.append(_run(5))
    dropped.append(_run(2))
    assert len(dropped) == 2 and dropped[1] == [] and list(dropped) == [[], []]
    assert not has_lines(dropped) and total_lines(dropped) == 0


def test_the_event_log_file_view_can_be_read_twice():
    store = EventLogStore()
    store.extend([_run(2), _run(1)])
    view = EventLogFileLines(store, "m.rbds", "DATE")
    expected = format_event_log_file([_run(2), _run(1)], "m.rbds", "DATE")
    assert list(view) == expected and list(view) == expected
    store.close()


# -- the engine --------------------------------------------------------------

def _model(path: Path):
    from raptor.core.fileio.rbd import load_rbd
    return load_rbd(str(path))


@pytest.mark.parametrize("workers", [1, 2])
def test_a_store_holds_what_the_list_held(workers):
    from raptor.core.engine.runner import run_simulation_with_reports
    rbd = _model(EVENTS_MODEL)
    seen_list: list = []
    seen_store: list = []
    plain = run_simulation_with_reports(
        rbd, num_runs=4, date="D", num_workers=workers,
        on_run=lambda d: seen_list.append(list(d.logs)))
    store = EventLogStore()
    stored = run_simulation_with_reports(
        rbd, num_runs=4, date="D", num_workers=workers, logs_store=store,
        on_run=lambda d: seen_store.append(list(d.logs)))
    assert stored[0] is store
    assert list(store) == [list(run) for run in plain[0]]
    assert [line.element for line in store[1]] == [line.element for line in plain[0][1]]
    assert seen_store == seen_list
    assert stored[1:] == plain[1:]
    store.close()


@pytest.mark.parametrize("workers", [1, 2])
def test_dropped_logs_still_reach_the_run_hook(workers):
    from raptor.core.engine.runner import run_simulation_with_reports
    rbd = _model(EVENTS_MODEL)
    seen: list = []
    dropped = DroppedLogs()
    run_simulation_with_reports(rbd, num_runs=3, num_workers=workers,
                                logs_store=dropped,
                                on_run=lambda d: seen.append(len(d.logs)))
    assert len(dropped) == 3 and not has_lines(dropped)
    assert len(seen) == 3 and all(seen)


def test_finished_runs_are_not_kept(monkeypatch):
    """Every run's whole engine state (its driver) used to be kept to the
    end of the batch to read one flag: about 55 MB a run on a 900-block
    model."""
    from raptor.core.engine import runner
    alive: list = []
    real = runner.SingleRunDriver

    class Tracked(real):  # type: ignore[misc,valid-type]
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            alive.append(weakref.ref(self))

    monkeypatch.setattr(runner, "SingleRunDriver", Tracked)
    ends: list[int] = []

    def on_run(_done):
        gc.collect()
        ends.append(sum(1 for ref in alive if ref() is not None))

    runner.run_simulation_with_reports(_model(EVENTS_MODEL), num_runs=5,
                                       on_run=on_run, collect_logs=False)
    # while each run is handed over only its own driver (and at most the
    # one before it, until the loop moves on) is alive
    assert len(alive) == 5 and max(ends) <= 2


def test_capacity_rows_are_written_as_each_run_ends():
    from raptor.core.engine.runner import run_simulation_with_reports
    sink: list[str] = []
    sizes: list[int] = []
    run_simulation_with_reports(_model(CAPACITY_MODEL), num_runs=3,
                                capacity_sink=sink,
                                on_run=lambda _d: sizes.append(len(sink)))
    assert sizes[0] > 0 and sizes == sorted(sizes) and sizes[-1] == len(sink)
    assert sink[0].startswith("SimulationTime")
    assert sum(1 for row in sink if "End_of_Run_" in row) == 3


def test_a_stored_batch_keeps_its_logs_out_of_memory():
    from raptor.core.engine.runner import run_simulation_with_reports
    rbd = _model(EVENTS_MODEL)

    def retained(**kwargs) -> int:
        gc.collect()
        tracemalloc.start()
        out = run_simulation_with_reports(rbd, num_runs=12, **kwargs)
        gc.collect()
        current, _peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        del out
        return current

    in_memory = retained()
    store = EventLogStore()
    on_disk = retained(logs_store=store)
    assert store.total_lines > 0
    assert on_disk < in_memory / 3, (on_disk, in_memory)
    store.close()


# -- the API -----------------------------------------------------------------

def _workspace_run(tmp_path, **kwargs):
    from raptor.api import run as api_run
    from raptor.api.workspace import Workspace
    ws = Workspace(tmp_path)
    mid = ws.open_model(EVENTS_MODEL)["model_id"]
    # `validated`: this Raptor 7 golden names dependency targets it does not
    # have, which validation refuses; only the logs matter here
    result = api_run.run(ws, mid, num_runs=3, confirm_long_run=True,
                         date="D", validated=True, **kwargs)
    return ws, result, ws.root / "runs" / result.run_id


def test_the_api_writes_the_event_log_from_its_store(tmp_path):
    import json

    from raptor.core.engine.report_rows import tags_of
    from raptor.core.engine.runner import run_simulation_with_reports
    _ws, result, folder = _workspace_run(tmp_path, collect_events=True)
    logs, _eor, _fin = run_simulation_with_reports(_model(EVENTS_MODEL),
                                                   num_runs=3, date="D")
    text = (folder / "events.txt").read_text().split("\n")
    expected = format_event_log_file(logs, "input.rbd", "X")
    assert text[3:] == [str(x) for x in expected][3:]
    assert json.loads((folder / "events_ids.json").read_text()) == tags_of(expected)
    # the End-of-Run report is read from the run folder, not held
    assert result.end_of_run == (folder / "end_of_run.txt").read_text()
    assert result.end_of_run.strip()
    assert not list(tmp_path.glob(".spool-*"))


def test_attribution_without_the_event_log_keeps_no_log(tmp_path, monkeypatch):
    from raptor.api import run as api_run
    passed: dict = {}
    real = api_run._run_simulation

    def spy(*args, **kwargs):
        passed["store"] = kwargs.get("logs_store")
        return real(*args, **kwargs)

    monkeypatch.setattr(api_run, "_run_simulation", spy)
    _ws, _result, folder = _workspace_run(tmp_path, attribution=True)
    assert isinstance(passed["store"], DroppedLogs)
    assert (folder / "attribution.json").is_file()
    assert not (folder / "events.txt").exists()
