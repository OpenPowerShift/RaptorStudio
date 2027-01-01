"""A paused batch stepped by the debugger (issue #881): the events come from
the batch's own run, so its results are the same as without the pause."""
from __future__ import annotations

import random

import pytest

from raptor.core.debug.advance import AdvancePolicy, advance
from raptor.core.debug.batch_session import BatchSession, SoFar
from raptor.core.engine.errors import StopRun
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd

#: a time, a failure-count and a cycle termination; phases and capacity
MODELS = ["TwoBlockRedundancy", "FailSimOutOfSparesProbe", "CYCLESIM",
          "Phasing3", "Capacity2", "PhasingDemo"]


def _run(path, hooks=None, *, runs=4, seed=7):
    ao, cap, cost, reports = [], [], [], []
    logs, eor, fin = run_simulation_with_reports(
        load_rbd(path), num_runs=runs, seed=seed, date="today", ao_sink=ao,
        capacity_sink=cap, cost_sink=cost, report_sink=reports,
        **(hooks or {}))
    # the cost report's first line has the time of day
    cost = [ln for ln in cost if not ln.startswith("Interim Cost Report")]
    return [list(run) for run in logs], eor, fin, ao, cap, cost


class _Stepper:
    """Steps the run from inside the engine's hooks, as the debugger does
    from the window while the worker waits in them."""

    def __init__(self, path, seed, runs=4):
        self.session = BatchSession(load_rbd(path), num_runs=runs,
                                    finished_logs=None,
                                    go_to_next_run=lambda: None)
        self.random = random.Random(seed)
        self.stepped = self.ended = 0

    def on_run_start(self, driver):
        self.session.begin_run(driver)
        self._perhaps_step()

    def on_event(self, *_a):
        if not self.session.stepping:
            self.session.count_entry()
            self._perhaps_step()

    def _perhaps_step(self):
        if self.random.random() < 0.3:
            for _ in range(self.random.randrange(1, 40)):
                self.stepped += 1
                if not self.session.step():
                    break
        if self.session.run_was_ended:
            self.ended += 1
            raise StopRun()


@pytest.mark.parametrize("name", MODELS)
def test_a_stepped_batch_gives_the_same_results(name):
    path = f"tests/golden/{name}/input.rbd"
    plain = _run(path)
    for seed in range(3):
        stepper = _Stepper(path, seed)
        assert _run(path, {"on_event": stepper.on_event,
                           "on_run_start": stepper.on_run_start}) == plain
        assert stepper.stepped


def test_continue_runs_to_the_end_of_the_run_in_hand():
    path = "tests/golden/TwoBlockRedundancy/input.rbd"
    plain = _run(path)
    session = BatchSession(load_rbd(path), num_runs=4, finished_logs=None,
                           go_to_next_run=lambda: None)
    reasons = []

    def on_run_start(driver):
        session.begin_run(driver)
        reasons.append(advance(session, AdvancePolicy()).reason)

    assert _run(path, {"on_run_start": on_run_start}) == plain
    assert reasons == ["end"] * 4


def test_so_far_does_not_grow_with_its_list():
    lines = ["a", "b", "c"]
    view = SoFar(lines)
    lines += ["d", "e"]
    assert len(view) == 3 and list(view) == ["a", "b", "c"]
    assert view[1:] == ["b", "c"] and view[-1] == "c"
    with pytest.raises(IndexError):
        view[3]
