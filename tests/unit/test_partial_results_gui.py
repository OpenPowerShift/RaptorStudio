"""Partial charts while a background batch runs (issue #388): the Charts page
draws the runs finished so far, says so, and the final results replace them.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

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
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def no_throttle(monkeypatch):
    for cls in (partial_results.PartialPublisher, partial_results.ApplyThrottle):
        monkeypatch.setattr(cls, "MIN_INTERVAL", 0.0)
        monkeypatch.setattr(cls, "COST_FACTOR", 0.0)


def _gate_at(monkeypatch, position):
    """Hold the worker at run `position`'s replay (0-based), after the runs
    before it landed and were published. One core: a parallel batch's live
    charts do not wait for this replay (`test_a_parallel_batch_...`)."""
    from raptor.gui import cores
    monkeypatch.setattr(cores, "chosen", lambda: 1)
    release = threading.Event()
    reached = threading.Event()
    original = BatchAttribution.add

    def add(self, done):
        if done.position == position:
            reached.set()
            release.wait(60)
        return original(self, done)

    monkeypatch.setattr(BatchAttribution, "add", add)
    return release, reached


@pytest.fixture
def gate(monkeypatch):
    """Hold the worker at the third run's replay, after two runs landed.

    Always released at teardown, so a failing assertion can never leave the
    worker blocked."""
    release, reached = _gate_at(monkeypatch, 2)
    yield release, reached
    release.set()


@pytest.fixture
def gate_after_one(monkeypatch):
    """As `gate`, after one run landed."""
    release, reached = _gate_at(monkeypatch, 1)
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
        _partial_at(qapp, page, reached, 2)
        win._results._tabs.setCurrentWidget(page)       # opened mid-run
        _wait(qapp, lambda: page.partial_label.isVisible()
              and "2 of 6" in page.partial_label.text(), what="2 of 6 partial")
        assert page.partial_label.text().startswith(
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


def test_a_parallel_batch_previews_runs_as_they_finish(qapp, no_throttle,
                                                      monkeypatch):
    """The charts of a parallel batch do not wait for its first chunk to be
    merged: they draw each run its worker has finished, and say it is an
    approximate preview."""
    from raptor.core.engine import runner
    from raptor.gui import cores
    monkeypatch.setattr(cores, "chosen", lambda: 2)
    # One chunk of every run, so nothing can be merged before the last one.
    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 1)
    release, reached = threading.Event(), threading.Event()
    original = partial_results.PartialPublisher.on_early
    told = []

    def on_early(self, summary):
        original(self, summary)
        told.append(summary)
        if len(told) == 2:
            reached.set()
            release.wait(60)

    monkeypatch.setattr(partial_results.PartialPublisher, "on_early", on_early)
    win = _window(qapp)
    page = win._results._charts_page
    try:
        win._results_dock.show()
        win._start_background_run(RUNS)
        _wait(qapp, lambda: reached.is_set() and page.partial == (2, RUNS),
              what="a preview of 2 runs")
        assert len(win._bg_state["report_data"]) == 0      # none merged yet
        assert page.partial_text() == "Approximate preview: 2 of 6 runs so far"
        assert "availability can read slightly high" in page.partial_label.toolTip()
        # The status bar counts the same runs, with nothing merged yet.
        shown = [s.row.availability for s in told]
        _wait(qapp, lambda: win._summary_labels["Ao"].text()
              == f"Ao {sum(shown) / 2:.9f}", what="the readouts of 2 runs")
        page.select(TITLE)
        qapp.processEvents()
        assert _outcome_runs(page) == 2
        release.set()
        _finish(win, qapp)
        assert page.partial is None and not page.partial_label.toolTip()
        assert _outcome_runs(page) == RUNS
        rows = win._bg_state["report_data"].compact_rows()
        mean = sum(row.availability for row in rows) / RUNS
        assert win._summary_labels["Ao"].text() == f"Ao {mean:.9f}"
    finally:
        release.set()
        _close(win, qapp)


def test_live_previews_can_be_switched_off(qapp, no_throttle, monkeypatch):
    from raptor.gui import cores
    from raptor.gui.ui import settings
    monkeypatch.setattr(cores, "chosen", lambda: 2)
    real = settings.get_bool
    monkeypatch.setattr(settings, "get_bool", lambda key, default=False: (
        False if key == "execution/live_previews" else real(key, default)))
    win = _window(qapp)
    page = win._results._charts_page
    try:
        win._start_background_run(RUNS)
        while win._bg_poll.isActive():
            assert page.partial is None
            qapp.processEvents()
            time.sleep(0.01)
        qapp.processEvents()
        assert win._bg_state.get("partial") is None
        assert win._bg_state["attribution"]["runs"] == RUNS
        assert _outcome_runs(page) in (RUNS, -1)
    finally:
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
        # One rebuild, one chart: the rest are built when their card or
        # row is opened, not while the reader waits for the results.
        page = dock._charts_page
        unbuilt = [entry.title for entry in page._entries.values()
                   if not entry.missing and entry.build is not None
                   and entry.title not in page._specs]
        assert unbuilt
        page.select(unbuilt[0])
        qapp.processEvents()
        assert unbuilt[0] in page._specs
    finally:
        dock.deleteLater()
        qapp.processEvents()


# -- the downtime drivers on partial results (#435) ------------------------

DRIVERS = "Who causes the downtime"
#: the "Why it goes down" charts, drawn from the attribution
DRIVER_CHARTS = ("downtime-pareto", "downtime-waterfall", "downtime-treemap",
                 "outage-anatomy", "ensemble-ribbon", "outage-histogram",
                 "frequency-duration")


def _partial_at(qapp, page, reached, done):
    _wait(qapp, lambda: reached.is_set() and page.partial == (done, RUNS),
          what=f"{done} of {RUNS} partial")


def test_driver_charts_are_partial_mid_run_then_final(qapp, no_throttle, gate):
    """The partial snapshot carries the attribution of the runs so far: the
    driver charts are listed, drawn from those runs and marked partial, and
    the final result replaces them."""
    release, reached = gate
    win = _window(qapp)
    page = win._results._charts_page
    try:
        win._results_dock.show()
        win._start_background_run(RUNS)
        _partial_at(qapp, page, reached, 2)
        attribution = page._inputs["attribution"]
        assert attribution is not None and attribution["runs"] == 2
        assert DRIVERS in page.titles()
        assert page.select(DRIVERS)
        qapp.processEvents()
        spec = page.selected_spec()
        assert spec is not None and spec.title == DRIVERS
        assert "Partial: 2 of 6 runs" in (spec.subtitle or "")
        release.set()
        _finish(win, qapp)
        assert page.partial is None
        assert page._inputs["attribution"]["runs"] == RUNS
        assert page.selected_title() == DRIVERS
        final = page.selected_spec()
        assert final is not None and final is not spec
        assert "Partial" not in (final.subtitle or "")
    finally:
        release.set()
        _close(win, qapp)


def test_driver_charts_draw_from_a_one_run_partial(qapp, no_throttle,
                                                   gate_after_one, caplog):
    """No driver chart may raise on one run: a builder may say why it cannot
    draw (a ValueError, shown as the reason), but nothing is logged as a
    failure."""
    release, reached = gate_after_one
    win = _window(qapp)
    page = win._results._charts_page
    try:
        win._results_dock.show()
        win._start_background_run(RUNS)
        _partial_at(qapp, page, reached, 1)
        assert page._inputs["attribution"]["runs"] == 1
        with caplog.at_level("ERROR"):
            for key in DRIVER_CHARTS:
                assert page.select(key), key
                qapp.processEvents()
        failures = [r for r in caplog.records
                    if r.getMessage().startswith("could not build")]
        assert not failures, [r.getMessage() for r in failures]
        drawn = [key for key in DRIVER_CHARTS
                 if key not in page._build_errors]
        assert "downtime-pareto" in drawn
    finally:
        release.set()
        _close(win, qapp)


def test_the_drivers_tab_shows_the_batch_and_offers_no_log_it_already_has(
        qapp, no_throttle, gate):
    """The Results clear at run start used to leave the Drivers tab on its
    "Turn on Detailed event log and run" state for the whole batch, though
    the log was already recording. It now says the drivers are filling in,
    then draws the runs finished so far."""
    release, reached = gate
    win = _window(qapp)
    drivers = win._results._drivers_page
    try:
        win._results_dock.show()
        win._start_background_run(RUNS)
        assert drivers.turn_on.isHidden()
        _partial_at(qapp, win._results._charts_page, reached, 2)
        assert drivers.attribution() is not None
        assert drivers.attribution()["runs"] == 2
        assert not drivers.turn_on.isVisibleTo(drivers)
        release.set()
        _finish(win, qapp)
        assert drivers.attribution()["runs"] == RUNS
    finally:
        release.set()
        _close(win, qapp)


def test_a_partial_batch_feeds_the_interim_cost_charts(qapp):
    """Cost plot rows arrive per run: the cost charts over time must draw
    them during the batch, not wait for the final result."""
    from raptor.gui.ui.results import ResultsDock
    path = (ROOT / "tests" / "golden" / "Capacity1" / "legacy"
            / "rpt_interim_cost_capacity1.txt")
    lines = path.read_text(encoding="utf-8").splitlines()
    dock = ResultsDock()
    try:
        dock.show_partial(None, cost_lines=lines)
        assert len(dock._charts_page._cost_runs) == 10
        dock._charts_page.set_inputs(
            partial=(1, 10),
            run_options={"cost": True, "cost_plot": True})
        assert not dock._charts_page.missing_reason("cost-cumulative")
        assert dock._charts_page._entries["cost-cumulative"].action == ""
    finally:
        dock.deleteLater()
        qapp.processEvents()


def test_partial_year_windows_draw_before_the_batch_ends(qapp):
    """The outage record of the runs so far can fill the year charts while
    the rest of the batch is still running."""
    from raptor.api.insight.periods import HOURS_PER_YEAR
    from raptor.gui.ui.results import ResultsDock
    dock = ResultsDock()
    try:
        dock._charts_page.set_series([], [{
            "t": [0.0, HOURS_PER_YEAR, 2 * HOURS_PER_YEAR],
            "flow": [10.0, 8.0, 10.0],
            "capacity": [10.0, 10.0, 10.0],
        }])
        attribution = {
            "outages": {"runs": [
                {"start": 0.0, "end": 2 * HOURS_PER_YEAR,
                 "red": [10.0, 20.0]},
            ]},
            "capacity": {"generated": 10.0},
        }
        periods = dock._partial_periods(partial_results.PartialResults(
            done=1, total=2, report_data=[], attribution=attribution,
            units="hours"))
        assert periods is not None
        assert periods["periods_per_run"] == 2
        assert periods["capacity"]["by_index"]
    finally:
        dock.deleteLater()
        qapp.processEvents()


def test_the_phases_control_works_on_partials_and_carries_to_the_final(
        qapp, no_throttle, gate):
    """Phasing3 has a non-mission phase: the Phases control shows on the
    partial charts, Mission only redraws them, and the choice holds when the
    run's final result replaces the partial one (#436)."""
    from raptor.core.fileio.rbd import load_rbd
    from tests.unit.test_driver_pass import REPO
    release, reached = gate
    win = _window(qapp)
    win._load_into_app(load_rbd(os.path.join(
        REPO, "tests/golden/Phasing3/input.rbd")), None)
    page = win._results._charts_page
    try:
        win._results_dock.show()
        win._start_background_run(RUNS)
        _partial_at(qapp, page, reached, 2)
        assert page._inputs["attribution"].get("mission") is not None
        assert page.select("downtime-pareto")
        qapp.processEvents()
        assert not page.phases_box.isHidden() and page.phases_box.isEnabled()
        page.phases_box.setCurrentIndex(page.phases_box.findData("mission"))
        qapp.processEvents()
        spec = page.selected_spec()
        assert "Mission phases only" in spec.caption
        assert "Partial: 2 of 6 runs" in (spec.subtitle or "")
        release.set()
        _finish(win, qapp)
        assert page.partial is None
        assert page._inputs["attribution"]["runs"] == RUNS
        assert page.phases_box.currentData() == "mission"
        final = page.selected_spec()
        assert "Mission phases only" in final.caption
        assert "Partial" not in (final.subtitle or "")
    finally:
        release.set()
        _close(win, qapp)


@pytest.mark.parametrize("chosen", ["Overview", "Drivers"])
def test_a_batch_leaves_the_page_on_screen_alone(qapp, no_throttle, gate,
                                                 chosen):
    """The first partial result used to bring Charts to the front, where
    the batch then ended."""
    release, reached = gate
    win = _window(qapp)
    tabs = win._results._tabs

    def shown():
        return tabs.tabText(tabs.currentIndex())
    try:
        win._results_dock.show()
        assert shown() == "Overview"
        tabs.setCurrentIndex(next(i for i in range(tabs.count())
                                  if tabs.tabText(i) == chosen))
        win._start_background_run(RUNS)
        _partial_at(qapp, win._results._charts_page, reached, 2)
        qapp.processEvents()
        assert shown() == chosen
        release.set()
        _finish(win, qapp)
        assert shown() == chosen
    finally:
        release.set()
        _close(win, qapp)


def test_live_logs_come_forward_only_for_stepping(qapp):
    from raptor.gui.ui.results import ResultsDock
    dock = ResultsDock()
    logs = [["Begin_Run_1", "0.000000 Type Element Good"]]
    dock.show_live_logs(logs, 3, bring_forward=False)      # an animated run
    assert dock._tabs.currentWidget() is dock._overview_page
    dock.show_live_logs(logs, 3)
    assert dock._tabs.currentWidget() is dock._event_page
