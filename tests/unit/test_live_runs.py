"""A parallel batch tells a live view of each run as its worker finishes it
(`raptor.api.insight.live_runs`), without touching the results.

Nothing here may import `raptor.gui`: one such import marks the whole module
`gui`, and the engine coverage tier then runs none of it.
"""
from __future__ import annotations

import pathlib

import pytest

from raptor.api.insight.attribution import batch_fold
from raptor.api.insight.live_runs import (
    FEWEST_POINTS, MOST_POINTS, SummaryFactory, points_per_run,
)
from raptor.core.engine import runner
from raptor.core.engine.runner import run_simulation
from raptor.core.fileio.rbd import load_rbd
from raptor.core.fileio.rbds import render_rbds

#: Each of the two workers may have one summary still on its way when the
#: batch ends. The batch does not wait for it: the results take over.
LATE = 2
GOLD = pathlib.Path(__file__).resolve().parents[1] / "golden"
RUNS = 6


def _batch(rbd, **early):
    ao: list[str] = []
    rows: list = []
    done: list = []
    logs = run_simulation(rbd, num_runs=RUNS, num_workers=2, _ao_sink=ao,
                          _report_sink=rows, seed=11, _on_run=done.append,
                          _capacity_sink=[], **early)
    return logs, ao, [row.availability for row in rows], done


def test_each_run_is_told_at_most_once_and_the_results_do_not_change():
    rbd = load_rbd(str(GOLD / "Capacity1" / "input.rbd"))
    told: list = []
    plain = _batch(rbd)
    fed = _batch(rbd, early_factory=SummaryFactory(points=50),
                 on_early=told.append)
    assert plain[:3] == fed[:3]
    assert RUNS - LATE <= len(told) <= RUNS
    assert len(set(fed[2])) == RUNS             # so each run can be told apart
    heard = [s.row.availability for s in told]
    assert len(set(heard)) == len(heard) and set(heard) <= set(fed[2])
    assert all(len(s.ao) == 1 and len(s.cap) == 1 for s in told)


def test_a_live_fold_agrees_with_the_final_one():
    rbd = load_rbd(str(GOLD / "Capacity1" / "input.rbd"))
    told: list = []
    _logs, _ao, rows, done = _batch(rbd, early_factory=SummaryFactory(),
                                   on_early=told.append)
    final, live = batch_fold(rbd), batch_fold(rbd)
    heard = {summary.row.availability for summary in told}
    for availability, run in zip(rows, done, strict=True):
        if availability in heard:
            final.add(run)
    for summary in reversed(told):          # the order does not matter
        live.add_replayed(summary.trial)
    a, b = final.result(), live.partial()
    assert a["runs"] == b["runs"] == len(told) >= RUNS - LATE
    assert abs(a["system"]["red_time"]["mean"]
               - b["system"]["red_time"]["mean"]) < 1e-9
    assert {e["name"] for e in a["elements"]} == {e["name"] for e in b["elements"]}


def test_runs_are_told_before_their_chunk_is_merged(monkeypatch):
    """The point of it: one chunk each, and still a run at a time."""
    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 2)
    rbd = load_rbd(str(GOLD / "Capacity1" / "input.rbd"))
    order: list[str] = []
    run_simulation(rbd, num_runs=300, num_workers=2, _report_sink=[],
                   _on_run=lambda _done: order.append("merged"),
                   early_factory=SummaryFactory(),
                   on_early=lambda _summary: order.append("told"))
    assert order[0] == "told"
    assert order.count("merged") == 300


def test_a_broken_view_does_not_fail_the_batch():
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    logs = run_simulation(rbd, num_runs=4, num_workers=2,
                          early_factory=_Broken(), on_early=lambda _s: None)
    assert len(logs) == 4


class _Broken:
    def __call__(self, rbd):
        raise RuntimeError("no view today")


def test_a_bigger_batch_keeps_fewer_points_a_run():
    assert points_per_run(10) == MOST_POINTS
    assert points_per_run(1_000_000) == FEWEST_POINTS
    assert FEWEST_POINTS <= points_per_run(3_000) < MOST_POINTS


def test_a_live_view_does_not_make_the_chunks_build_cost_rows():
    """Cost rows take longer than the run on a long horizon, and asking for
    them can change a phased model's draw order: only the batch asks."""
    text = render_rbds(load_rbd(str(GOLD / "NestedHierarchyCost" / "input.rbd")))
    head = (text, 2, 1000, 10.0, 720.0, False, 0, "", None, None, None, None, None)
    queue = _Heard()
    runner._EARLY_QUEUE, before = queue, runner._EARLY_QUEUE
    try:
        quiet = runner._run_chunk_worker((*head, False, SummaryFactory()))
        assert quiet["cost"] is None
        assert len(queue.heard) == 2 and not any(s.cost for s in queue.heard)
        queue.heard.clear()
        assert runner._run_chunk_worker((*head, True, SummaryFactory()))["cost"]
        assert len(queue.heard) == 2 and all(s.cost for s in queue.heard)
    finally:
        runner._EARLY_QUEUE = before


class _Heard:
    def __init__(self) -> None:
        self.heard: list = []

    def put(self, summary) -> None:
        self.heard.append(summary)


# The same, in this process: a sequential batch, and a worker's own code.

def _undated(rows):
    """Cost rows without the report's heading: it holds the time of day, so
    two equal batches differ when a second passes between them."""
    kept = [row for row in rows if not row.startswith("Interim Cost Report for ")]
    assert len(kept) < len(rows)
    return kept


def _alone(rbd, **early):
    ao: list[str] = []
    rows: list = []
    cost: list[str] = []
    logs = run_simulation(rbd, num_runs=3, num_workers=1, seed=11, _ao_sink=ao,
                          _cost_sink=cost, _report_sink=rows,
                          _capacity_sink=[], **early)
    return logs, ao, _undated(cost), [row.availability for row in rows]


@pytest.fixture(scope="module")
def costed():
    return load_rbd(str(GOLD / "NestedHierarchyCost" / "input.rbd"))


def test_a_sequential_batch_tells_every_run_in_order(costed):
    told: list = []
    plain = _alone(costed)
    fed = _alone(costed, early_factory=SummaryFactory(), on_early=told.append)
    assert fed == plain and plain[1] and plain[2]
    assert [s.row.availability for s in told] == plain[3]
    assert all(s.cost for s in told)


class _BreaksAfterOne:
    """Makes one summary, then fails."""

    def __init__(self) -> None:
        self.asked = 0

    def __call__(self, rbd):
        return self

    def summarise(self, *_run):
        self.asked += 1
        if self.asked > 1:
            raise RuntimeError("no view today")
        return "first"


def test_a_view_that_breaks_leaves_a_sequential_batch_alone(costed):
    plain = _alone(costed)
    told: list = []
    assert _alone(costed, early_factory=_Broken(), on_early=told.append) == plain
    assert told == []
    maker = _BreaksAfterOne()
    assert _alone(costed, early_factory=maker, on_early=told.append) == plain
    assert told == ["first"] and maker.asked == 2       # and not asked again


def _chunk(rbd, factory):
    head = (render_rbds(rbd), 3, 1000, 10.0, 720.0, False, 0, "",
            None, None, None, None, None)
    result = runner._run_chunk_worker((*head, True, factory))
    return result["ao"], _undated(result["cost"])


def test_a_view_that_breaks_in_a_worker_leaves_its_chunk_alone(costed, monkeypatch):
    heard = _Heard()
    monkeypatch.setattr(runner, "_EARLY_QUEUE", heard)
    plain = _chunk(costed, None)
    assert plain[1]
    assert _chunk(costed, _Broken()) == plain
    assert heard.heard == []
    assert _chunk(costed, _BreaksAfterOne()) == plain
    assert heard.heard == ["first"]


def test_the_row_tee_passes_rows_on_and_keeps_them_until_taken():
    sink = ["header"]
    tee = runner._RowTee(sink)
    tee.append("a")
    tee.extend(row for row in ("b", "c"))
    assert sink == ["header", "a", "b", "c"] and len(tee) == 4
    assert tee.take() == ["a", "b", "c"]
    assert tee.take() == [] and len(tee) == 4


def test_a_live_view_needs_nothing_else_recorded():
    rbd = load_rbd(str(GOLD / "Capacity1" / "input.rbd"))
    told: list = []
    plain = run_simulation(rbd, num_runs=2, num_workers=1, seed=11)
    assert run_simulation(rbd, num_runs=2, num_workers=1, seed=11,
                          early_factory=SummaryFactory(),
                          on_early=told.append) == plain
    assert len(told) == 2
    assert all(s.ao == [] and s.cost == [] and s.cap for s in told)


def test_a_worker_nobody_listens_to_makes_no_summary(monkeypatch):
    monkeypatch.setattr(runner, "_EARLY_QUEUE", None)
    maker = _BreaksAfterOne()
    runner._EarlyRuns(maker, None).send("run")
    assert maker.asked == 0


def test_a_batch_that_has_enough_stops_without_anyone_asking_why(costed):
    logs = run_simulation(costed, num_runs=50, num_workers=1, seed=11,
                          enough_check=lambda done: True)
    assert 0 < len(logs) < 50
    assert logs == run_simulation(costed, num_runs=len(logs), num_workers=1,
                                  seed=11)


def test_a_worker_stopped_while_it_waits_for_a_core_keeps_its_runs(
        costed, monkeypatch):
    whole = _chunk(costed, None)
    answers = iter([True, True, False])
    monkeypatch.setattr(runner, "_take_run_permit", lambda: next(answers))
    ao, cost = _chunk(costed, None)
    assert 0 < len(ao) < len(whole[0]) and ao == whole[0][:len(ao)]
    assert cost == whole[1][:len(cost)]
