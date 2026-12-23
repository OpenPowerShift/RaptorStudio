"""A parallel batch tells a live view of each run as its worker finishes it
(`raptor.api.insight.live_runs`), without touching the results."""
from __future__ import annotations

import pathlib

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


def test_the_first_preview_waits_for_every_worker_but_not_long(monkeypatch):
    from types import SimpleNamespace

    from raptor.gui.ui import partial_results

    clock = [100.0]
    monkeypatch.setattr(partial_results, "time",
                        SimpleNamespace(monotonic=lambda: clock[0]))
    shown: list = []

    def publisher():
        return partial_results.PartialPublisher(
            shown.append, total=50, workers=3, batch=[])

    def run():
        return SimpleNamespace(row=object(), trial=None, ao=[{"t": [1]}],
                               cap=[], cost=[])

    first = publisher()
    first.on_early(run())
    first.on_early(run())
    assert not shown
    first.on_early(run())                   # one from each worker
    assert [snap.done for snap in shown] == [3]
    assert shown[0].preview and len(shown[0].ao_runs) == 3

    shown.clear()
    slow = publisher()
    slow.on_early(run())
    clock[0] += partial_results.FIRST_PREVIEW + 0.1
    slow.flush()
    assert [snap.done for snap in shown] == [1]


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
