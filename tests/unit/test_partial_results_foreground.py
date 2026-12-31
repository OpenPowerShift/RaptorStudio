"""Partial results in an Animate (one-core, foreground) run, the pane's text
while a batch runs, and how often a running batch's charts are redrawn
(issue #662)."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui import partial_results
from raptor.gui.ui.partial_results import (
    PARTIAL_REFRESH, ApplyThrottle, PartialPublisher,
)

from tests.unit.test_driver_pass import FIXTURE

RUNS = 6
IDLE = "No results yet — click Run (F5)."
RUNNING = "Running — results appear here as the first runs finish."


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp):
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    settings.set_value("startup/show_start_page", False)
    win = MainWindow()
    rbd = load_rbd(FIXTURE)
    rbd.section("SYSTEM_DATA").rows[0]["NumRuns"] = str(RUNS)
    win._load_into_app(rbd, None)
    win.show()
    win._live_sim_action.setChecked(True)
    qapp.processEvents()
    yield win
    win._dirty = False
    win.close()
    win.deleteLater()
    qapp.processEvents()


class _Clock:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_an_animate_run_draws_the_runs_so_far(window, qapp, monkeypatch):
    """The Charts page of an animated run used to stay on "No results yet
    — click Run (F5)." until the whole batch was over."""
    for cls in (PartialPublisher, ApplyThrottle):
        monkeypatch.setattr(cls, "MIN_INTERVAL", 0.0)
        monkeypatch.setattr(cls, "COST_FACTOR", 0.0)
    # Slow enough for the window to draw between the runs.
    monkeypatch.setattr(window, "_effective_event_delay", lambda: 0.002)
    results = window._results
    page = results._charts_page
    seen = []
    original = results.show_partial

    def show_partial(snap, **kwargs):
        original(snap, **kwargs)
        if snap is not None:
            seen.append((snap.done, page.partial,
                         results._placeholder.isVisible()))

    monkeypatch.setattr(results, "show_partial", show_partial)
    texts = []
    set_running = results.set_running

    def running(options):
        set_running(options)
        texts.append(results._placeholder.text())

    monkeypatch.setattr(results, "set_running", running)
    window._on_run()
    qapp.processEvents()
    assert texts[0] == RUNNING
    # Unthrottled here: the runs were drawn as they landed, in order, and
    # none twice. (Two that land between two pictures are drawn as one.)
    drawn = [done for done, _p, _v in seen]
    assert len(drawn) >= 2, drawn
    assert drawn == sorted(set(drawn)) and drawn[-1] <= RUNS
    assert all(partial == (done, RUNS) for done, partial, _v in seen)
    assert not any(visible for *_rest, visible in seen)
    # The final results replace the partial ones.
    assert page.partial is None and not page.partial_label.isVisible()
    assert results._placeholder.text() == IDLE


def test_the_pane_says_a_batch_is_running(qapp):
    from raptor.gui.ui.results import ResultsDock
    dock = ResultsDock()
    try:
        assert dock._placeholder.text() == IDLE
        dock.clear(keep_chart_state=True)
        dock.set_running({"attribution": True})
        assert dock._placeholder.text() == RUNNING
        dock.end_partial()
        assert dock._placeholder.text() == IDLE
        dock.set_running({})
        dock.clear()
        assert dock._placeholder.text() == IDLE
    finally:
        dock.deleteLater()


def test_a_running_batch_is_redrawn_at_most_every_ten_seconds(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(partial_results.time, "monotonic", clock)
    assert PARTIAL_REFRESH == 10.0
    throttle = ApplyThrottle()
    assert throttle.due()                 # the first runs are drawn at once
    throttle.done(clock.now)
    clock.now += 9.9
    assert not throttle.due()
    clock.now += 0.2
    assert throttle.due()


def test_snapshots_are_built_no_more_often_than_they_are_drawn(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(partial_results.time, "monotonic", clock)
    published = []
    rows: list = []

    class Done:
        row = object()

    # Shared with the engine, which appends each row before the hook runs.
    publisher = PartialPublisher(published.append, total=100, batch=rows)

    def land():
        rows.append(Done.row)
        publisher.on_run(Done())

    land()
    assert [snap.done for snap in published] == [1]
    for _ in range(9):
        clock.now += 1.0
        land()
    assert len(published) == 1
    clock.now += 1.1
    land()
    assert [snap.done for snap in published] == [1, 11]
