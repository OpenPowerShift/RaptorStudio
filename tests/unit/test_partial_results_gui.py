"""Partial charts while a background batch runs (issue #388): the Charts page
draws the runs finished so far, says so, and the final results replace them.
"""
from __future__ import annotations

import os
import threading
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from raptor.api.insight.attribution import BatchAttribution, attribute_batch
from raptor.gui.ui import partial_results
from raptor.gui.ui.charts_page import ChartsPage

from tests.unit.test_driver_pass import _window

RUNS = 6
TITLE = "Run-to-run outcome"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def no_throttle(monkeypatch):
    for cls in (partial_results.PartialPublisher, partial_results.ApplyThrottle):
        monkeypatch.setattr(cls, "MIN_INTERVAL", 0.0)
        monkeypatch.setattr(cls, "COST_FACTOR", 0.0)


@pytest.fixture
def gate(monkeypatch):
    """Hold the worker at the third run's replay, after two runs landed.

    Always released at teardown, so a failing assertion can never leave the
    worker blocked."""
    release = threading.Event()
    reached = threading.Event()
    original = BatchAttribution.add

    def add(self, done):
        if done.position == 2:
            reached.set()
            release.wait(60)
        return original(self, done)

    monkeypatch.setattr(BatchAttribution, "add", add)
    yield release, reached
    release.set()


def _wait(qapp, condition, timeout=60.0, what="condition"):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        qapp.processEvents()
        time.sleep(0.01)


def _outcome_runs(page) -> int:
    spec = page._specs.get(TITLE)
    return len(spec.series[0]["values"]) if spec is not None else -1


def _finish(win, qapp):
    _wait(qapp, lambda: not win._bg_poll.isActive(), what="the poll to stop")
    qapp.processEvents()


def _close(win, qapp):
    if win._bg_poll.isActive():
        state = win._bg_state or {}
        if state.get("stop_ev") is not None:
            state["stop_ev"].set()
        _wait(qapp, lambda: not win._bg_poll.isActive(), what="a stopped poll")
    win._dirty = False
    win.close()
    win.deleteLater()
    qapp.processEvents()


def test_partial_charts_then_final(qapp, no_throttle, gate):
    release, reached = gate
    win = _window(qapp)
    page = win._results._charts_page
    try:
        win._results_dock.show()
        win._start_background_run(RUNS)
        _wait(qapp, lambda: reached.is_set() and page.partial_label.isVisible()
              and "2 of 6" in page.partial_label.text(), what="2 of 6 partial")
        assert page.partial == (2, RUNS)
        assert page.partial_label.text() == (
            "Partial: 2 of 6 runs, updating as runs finish")
        page.select(TITLE)
        qapp.processEvents()
        assert _outcome_runs(page) == 2
        assert "Partial: 2 of 6" in (page.chart.spec().subtitle or "")
        release.set()
        _finish(win, qapp)
        assert page.partial is None and not page.partial_label.isVisible()
        assert _outcome_runs(page) == RUNS
        assert "Partial" not in (page._specs[TITLE].subtitle or "")
        assert win._bg_state["attribution"]["runs"] == RUNS
    finally:
        release.set()
        _close(win, qapp)


def test_stop_keeps_the_attribution_of_the_runs_kept(qapp, no_throttle, gate,
                                                     monkeypatch):
    """Stop used to throw the downtime replay away; the runs folded so far
    are kept, and equal a replay of the same logs (a partial one included).

    One core, so the stop really lands mid-batch: the gate holds the
    sequential batch between runs 3 and 4. On the parallel path the other
    workers keep going while the gate holds the merge, and a starved worker
    (a busy CI runner) can finish run 3 after runs 4-6, so all six are
    merged together and the batch honestly ends complete and not stopped.
    The parallel path's Stop is tested in test_parallel_runs.py."""
    from raptor.gui import cores
    monkeypatch.setattr(cores, "chosen", lambda: 1)
    release, reached = gate
    win = _window(qapp)
    try:
        win._results_dock.show()
        win._start_background_run(RUNS)
        _wait(qapp, reached.is_set, what="the third run")
        win._bg_state["stop_ev"].set()
        release.set()
        _finish(win, qapp)
        state = win._bg_state
        logs = state["result"][0]
        attribution = state["attribution"]
        assert attribution is not None
        assert 0 < len(logs) < RUNS + 1
        assert state["workers"] == 1
        assert bool(state["run_metadata"].get("stopped"))
        replay = attribute_batch(win._last_run_model, logs,
                                 capacity_lines=state["streams"].get("capacity"),
                                 units=state["result"][8])
        assert attribution == replay
        assert attribution["runs"] == len([log for log in logs if log])
    finally:
        release.set()
        _close(win, qapp)


def test_a_result_set_rebuilds_the_chart_list_once(qapp, monkeypatch):
    from tests.unit.test_driver_pass import FIXTURE
    from raptor.core.engine.runner import run_simulation_with_reports
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.results import ResultsDock
    rbd = load_rbd(FIXTURE)
    reports: list = []
    logs, eor, fin = run_simulation_with_reports(rbd, 3, date="fixed",
                                                 report_sink=reports)
    attribution = attribute_batch(rbd, logs, units="hours")
    dock = ResultsDock()
    calls = []
    original = ChartsPage._rebuild_now

    def spy(self):
        calls.append(1)
        return original(self)

    monkeypatch.setattr(ChartsPage, "_rebuild_now", spy)
    try:
        dock.set_results(logs, eor, fin, report_data=reports, units="hours",
                         rbd=rbd, attribution=attribution)
        assert len(calls) == 1
    finally:
        dock.deleteLater()
        qapp.processEvents()
