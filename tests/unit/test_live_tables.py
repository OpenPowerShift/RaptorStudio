"""While a batch runs, the Tables and Drivers tabs show the runs so far and
say they are preliminary; and the recorded plots are read on the batch's own
thread, never on the window's (a click then waited for the whole of it).
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from raptor.api.insight.attribution import attribute_batch
from raptor.api.insight.hierarchy import hier_shares
from raptor.api.insight.live_runs import SummaryFactory
from raptor.api.insight.periods import (
    HOURS_PER_YEAR, CapacityWindows, PeriodSpec, period_summary,
)
from raptor.api.series import parse_ao_lines, parse_capacity_lines
from raptor.core.engine.run_figures import RunBatch
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.prepared_results import prepare
from raptor.gui.ui.results_graphs_mixin import ResultsGraphsMixin

from tests.unit.test_partial_results_gui import (  # noqa: F401 - fixtures
    RUNS, _close, _finish, _wait, gate, no_throttle, qapp,
)
from tests.unit.test_driver_pass import _window

GOLD = Path(__file__).resolve().parents[1] / "golden"


def _batch(**kw):
    out = {"ao": [], "cap": [], "cost": [], "rows": RunBatch()}
    rbd = load_rbd(str(GOLD / "Capacity1" / "input.rbd"))
    out["logs"], out["eor"], out["fin"] = run_simulation_with_reports(
        rbd, 4, report_sink=out["rows"], ao_sink=out["ao"],
        capacity_sink=out["cap"], cost_sink=out["cost"], seed=7,
        date="then", **kw)
    out["rbd"] = rbd
    return out


def _no_clock(lines):
    """The interim cost report's first line carries the time of day."""
    return list(lines)[1:]


def test_a_one_core_batch_hands_over_each_runs_plots():
    plain, seen = _batch(), []
    fed = _batch(early_factory=SummaryFactory(attribution=False),
                 on_early=seen.append)
    # Feeding a view changes nothing in the results.
    for key in ("logs", "eor", "fin", "ao", "cap"):
        assert list(plain[key]) == list(fed[key]), key
    assert _no_clock(plain["cost"]) == _no_clock(fed["cost"])
    assert len(seen) == 4
    assert [r for s in seen for r in s.ao] == parse_ao_lines(fed["ao"], max_points=240)
    assert [r for s in seen for r in s.cap] == parse_capacity_lines(
        fed["cap"], max_points=240)


def test_prepared_results_are_what_the_dock_works_out_itself():
    b = _batch()
    attribution = attribute_batch(b["rbd"], b["logs"], capacity_lines=b["cap"],
                                  units="hours")
    done = []
    got = prepare(ao_lines=b["ao"], cap_lines=b["cap"], cost_lines=b["cost"],
                  eor_lines=b["eor"], attribution=attribution, units="hours",
                  report_data=b["rows"], stage=lambda d, t, _l: done.append((d, t)))
    parse = ResultsGraphsMixin._parse_plot
    assert got.ao_runs == parse(b["ao"], "ao", 240)
    assert got.cap_runs == parse(b["cap"], "cap", 240)
    assert got.cost_runs == ResultsGraphsMixin._parse_cost(b["cost"], b["eor"])
    generated = float((attribution.get("capacity") or {}).get("generated") or 0.0)
    assert got.periods == period_summary(
        attribution["outages"], PeriodSpec(HOURS_PER_YEAR),
        capacity_runs=parse_capacity_lines(b["cap"]), generated=generated,
        rows=True, units="hours")
    assert got.hier_shares == hier_shares(list(b["rows"]))
    assert done[0] == (0, 4) and done[-1] == (4, 4)


def test_year_windows_folded_run_by_run_match_the_whole_list():
    outages = {"runs": [{"start": 0.0, "end": 200.0, "red": [10.0, 30.0]}] * 2}
    runs = [{"t": [0.0, 50.0, 200.0], "flow": [10.0, 5.0, 10.0]},
            {"t": [0.0, 120.0, 200.0], "flow": [10.0, 0.0, 10.0]}]
    spec = PeriodSpec(100.0)
    folded = CapacityWindows(10.0, outages, spec)
    for run in runs:
        folded.add(run)
    whole = period_summary(outages, spec, capacity_runs=runs, generated=10.0, rows=True)
    assert whole["capacity"]["by_index"]
    assert period_summary(outages, spec, capacity_windows=folded, generated=10.0,
                          rows=True) == whole
    folded.add(runs[0])                 # one run too many: not this record's
    assert folded.finish() is None


def _titles(dock):
    return [dock._details_tabs.tabText(i) for i in range(dock._details_tabs.count())]


def test_tables_and_drivers_are_preliminary_until_the_batch_ends(
        qapp, no_throttle, gate):                               # noqa: F811
    release, reached = gate
    win = _window(qapp)
    dock = win._results
    try:
        win._results_dock.show()
        assert dock._tabs.indexOf(dock._details_holder) == 2
        assert dock._tabs.tabText(2) == "Tables"
        win._start_background_run(RUNS)
        _wait(qapp, lambda: reached.is_set()
              and "2 of 6" in dock._charts_page.partial_label.text(),
              what="2 of 6 partial")
        note = dock._tables_note
        # Nobody is looking at the tables: nothing was built.
        assert not _titles(dock)
        dock._tabs.setCurrentWidget(dock._details_holder)
        qapp.processEvents()
        assert _titles(dock)[0] == "Summary" and "Weak Link" in _titles(dock)
        assert list(dock._detail_tables) == ["SUMMARY"]        # the open one only
        assert note.chip.isVisible() and note.chip.text() == "Preliminary"
        assert "2 of 6" in note.text.text()
        # The same words on all three pages, the wait for the next included.
        _wait(qapp, lambda: note.text.text()
              == dock._charts_page.partial_label.text()
              == dock._drivers_page.preview_note.text.text(), what="one note")
        # Opening another sub-tab fills it in.
        logistics = _titles(dock).index("Logistics")
        dock._details_tabs.setCurrentIndex(logistics)
        _wait(qapp, lambda: "LOGISTICS" in dock._detail_tables, what="Logistics")
        assert dock._details_tabs.currentIndex() == logistics
        # It is not a result set yet: nothing to export, print or save.
        assert not dock.has_results() and not dock._final_lines
        release.set()
        _finish(win, qapp)
        assert not note.isVisible() and not note.text.text()
        assert not dock._drivers_page.preview_note.isVisible()
        assert {"SUMMARY", "LOGISTICS"} <= set(dock._detail_tables)
        assert dock._details_tabs.tabText(
            dock._details_tabs.currentIndex()) == "Logistics"
        assert dock.run_count() == RUNS
    finally:
        release.set()
        _close(win, qapp)


def test_end_now_leaves_no_preliminary_tables(qapp, no_throttle, gate):  # noqa: F811
    release, reached = gate
    win = _window(qapp)
    dock = win._results
    try:
        win._results_dock.show()
        win._start_background_run(RUNS)
        _wait(qapp, lambda: reached.is_set()
              and "2 of 6" in dock._charts_page.partial_label.text(),
              what="2 of 6 partial")
        dock._tabs.setCurrentWidget(dock._details_holder)
        qapp.processEvents()
        assert _titles(dock)
        win._end_bg_run_now()
        qapp.processEvents()
        assert not _titles(dock) and not dock._tables_note.text.text()
        dock._show_live_tables()                # a late timer finds nothing
        assert not _titles(dock)
    finally:
        release.set()
        _close(win, qapp)


@pytest.mark.parametrize("cores", [1, 2])
def test_the_window_never_reads_the_recorded_plots(qapp, no_throttle,   # noqa: F811
                                                   monkeypatch, cores):
    from raptor.gui import cores as chosen
    monkeypatch.setattr(chosen, "chosen", lambda: cores)
    readers = []
    for name in ("_parse_plot", "_parse_cost"):
        original = getattr(ResultsGraphsMixin, name)

        def spy(*args, _original=original, **kw):
            readers.append(threading.current_thread())
            return _original(*args, **kw)
        monkeypatch.setattr(ResultsGraphsMixin, name, staticmethod(spy))
    win = _window(qapp)
    try:
        win._start_background_run(3)
        _finish(win, qapp)
        assert win._results.run_count() == 3
        assert readers and threading.main_thread() not in readers
    finally:
        _close(win, qapp)
