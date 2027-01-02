"""Cores in plain sight, Run vs Animate, and the Sweep and Compare windows.

Animate is the one-core run you watch; Run with Animate off is a full-speed
background run on the cores in Simulate > Run > Cores. The count shows in
the ribbon box, the Run panel's ready line and the status bar.
"""
from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui

MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"


@pytest.fixture
def win(monkeypatch):
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    w = MainWindow()
    w._load_into_app(load_rbd(MODEL), MODEL)
    yield w
    for attr in ("_sweep_dialog", "_compare_dialog"):
        d = getattr(w, attr, None)
        if d is not None:
            d.close()
    w._dirty = False
    w.close()


def _wait(pred, seconds=60):
    app = QApplication.instance()
    end = time.monotonic() + seconds
    while not pred() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    assert pred()


def test_cores_choice(monkeypatch):
    from raptor.gui import cores
    monkeypatch.setattr(cores, "available", lambda: 8)
    monkeypatch.setattr(cores.settings, "get_int", lambda k, d=0: 0)
    assert cores.chosen() == 8                  # automatic: every core
    monkeypatch.setattr(cores.settings, "get_int", lambda k, d=0: 99)
    assert cores.chosen() == 8                  # capped at the machine
    assert "1 core" in cores.describe(True)
    assert "8 of 8" in cores.describe(False)


def test_the_core_count_is_shown_and_follows_animate(win):
    from raptor.gui import cores
    win._live_sim_action.setChecked(False)
    n = cores.chosen()
    assert win._cores_spin.isEnabled() and win._cores_spin.value() == n
    assert win._cores_chip.text() == f"{n}/{cores.available()} cores"
    assert f"{n} core{'s' if n != 1 else ''}" in win._run_panel._readiness.text()
    win._live_sim_action.setChecked(True)
    assert not win._cores_spin.isEnabled()
    assert "Animate" in win._cores_spin.toolTip()
    assert win._cores_chip.text() == f"1/{cores.available()} cores (Animate)"
    assert "1 core (Animate)" in win._run_panel._readiness.text()


def test_cores_has_one_editor_and_a_read_only_ribbon_mirror(win):
    from raptor.gui import cores
    from raptor.gui.ui import settings
    old = settings.get_int(cores.KEY, 0)
    try:
        assert win._cores_spin.isReadOnly()
        assert not win._run_panel._cores.isReadOnly()
        win._live_sim_action.setChecked(False)
        settings.set_value(cores.KEY, 1)
        win._sync_cores_box()
        assert win._cores_chip.text() == f"1/{cores.available()} cores"
        assert win._run_panel._cores.value() == 1
    finally:
        settings.set_value(cores.KEY, old)
        win._sync_cores_box()


def test_run_goes_to_the_background_unless_animating(win, monkeypatch):
    calls = []
    monkeypatch.setattr(win, "_start_background_run",
                        lambda n: calls.append(("bg", n)))
    win._live_sim_action.setChecked(False)
    win._on_run()
    assert calls and calls[0][0] == "bg"
    assert not getattr(win, "_run_full_speed", False)


def test_sweep_lists_rates_blocks_and_values():
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui.batch_dialogs import element_choices, sweep_values
    rbd = load_rbds("new_docs/models/HospitalPower.rbds")
    choices = dict(element_choices(rbd))
    assert choices["Expression  @GenMTBF"][0].path == "expression:GenMTBF"
    grid = choices["Block  Utility_Grid"]
    assert grid[0].path == "block:1.fail_params[0]"
    assert "linked to @UtilityMTBF" in grid[0].note
    assert sweep_values(1, 3, 5, False) == ["1", "1.5", "2", "2.5", "3"]
    assert sweep_values(1, 3, 9, True) == ["1", "2", "3"]


def test_best_is_every_tied_value():
    from raptor.gui.ui.batch_dialogs import best_indices, fmt
    assert best_indices([1.0, 1.0, 0.9], True) == {0, 1}
    assert best_indices([5.0, 5.0], False) == set()
    assert best_indices([None, 2.0, 3.0], False) == {1}
    assert fmt(0.99999) == "0.99999"


class _DoneJob:
    """A finished BatchJob's public shape, without running the engine."""

    done = True

    def __init__(self, results):
        self.results = results

    def is_running(self):
        return False

    def cleanup(self):
        pass


def _compare_summary(**extra):
    base = {"Availability": {"mean": 0.9}}
    base.update(extra)
    return base


def test_compare_shows_optional_capacity_and_cost_rows(win):
    """Capacity/cost rows appear when any compared run has them; a run
    with the analysis off leaves a blank, not a false zero (issue #209)."""
    from raptor.gui.ui.batch_dialogs import (CompareDialog, METRICS,
                                            OPTIONAL_METRICS)
    d = CompareDialog(win)
    try:
        d._files = ["b.rbd", "c.rbd"]
        d._job = _DoneJob([
            {"label": "A", "summary": _compare_summary(
                Units_Produced={"mean": 100.0},
                Mean_Flow={"mean": 10.0},
                Mean_Capacity={"mean": 12.0},
                Capacity_Weighted_Availability={"mean": 0.5},
                Lost_Flow={"mean": 5.0},
                Grand_Total={"mean": 100.0},
                System_Down_Cost={"mean": 20.0},
                System_Lost_Flow_Cost={"mean": 10.0}),
             "analyses": {"capacity": True, "cost": True}},
            {"label": "B", "summary": _compare_summary(),
             "analyses": {"capacity": False, "cost": False}},
            {"label": "C", "summary": _compare_summary(
                Units_Produced={"mean": 200.0},
                Mean_Flow={"mean": 20.0},
                Mean_Capacity={"mean": None},
                Capacity_Weighted_Availability={"mean": 0.8},
                Lost_Flow={"mean": 3.0},
                Grand_Total={"mean": 50.0},
                System_Down_Cost={"mean": 10.0},
                System_Lost_Flow_Cost={"mean": 4.0}),
             "analyses": {"capacity": True, "cost": True}},
        ])
        d._show_results()

        # cost rows name the model's currency: "Grand total ($)"
        headers = [d._table.verticalHeaderItem(r).text().removesuffix(" ($)")
                   for r in range(d._table.rowCount())]
        assert d._table.verticalHeaderItem(len(headers) - 1).text().endswith(" ($)")
        assert headers[:len(METRICS)] == [lbl for _, lbl, _ in METRICS]
        assert headers[len(METRICS):] == [
            lbl for _, lbl, _ in OPTIONAL_METRICS]
        rows = {label: i for i, label in enumerate(headers)}
        # B has no capacity analysis: the optional cells are blank. C has
        # the Mean capacity key with a None mean: that is undefined, "—".
        for label in ("Mean flow", "Lost flow", "Grand total",
                      "System down cost"):
            assert d._table.item(rows[label], 1).text() == "", label
        assert d._table.item(rows["Mean capacity"], 2).text() == "—"
        # C wins the higher-is-better flow row and the lower-is-better
        # lost-flow and down-cost rows.
        for label in ("Mean flow", "Lost flow", "System down cost"):
            assert d._table.item(rows[label], 2).font().bold(), label
            assert not d._table.item(rows[label], 1).font().bold(), label
        # Grand Total includes lost-flow cost only when capacity analysis
        # is on, so this mixed comparison has no "best".
        assert not d._table.item(rows["Grand total"], 2).font().bold()
        assert "Not comparable" in d._table.item(
            rows["Grand total"], 2).toolTip()

        csv_headers, csv_rows = d._csv()
        assert csv_headers == ["metric", "A", "B", "C"]
        metric_rows = {row[0]: row[1:] for row in csv_rows}
        assert metric_rows["Mean_Flow"] == ["10.0", "", "20.0"]
        assert metric_rows["Mean_Capacity"] == ["12.0", "", "—"]
        assert metric_rows["Grand_Total"] == ["100.0", "", "50.0"]
    finally:
        d.close()


def test_compare_hides_capacity_and_cost_without_analysis(win):
    from raptor.gui.ui.batch_dialogs import CompareDialog, METRICS
    d = CompareDialog(win)
    try:
        d._files = ["b.rbd"]
        d._job = _DoneJob([
            {"label": "A", "summary": _compare_summary()},
            {"label": "B", "summary": _compare_summary()},
        ])
        d._show_results()
        assert d._table.rowCount() == len(METRICS)
        assert [row[0] for row in d._csv()[1]] == [k for k, _, _ in METRICS]
    finally:
        d.close()


def test_compare_hides_optional_rows_with_no_real_value(win):
    """A key that is only ever None (undefined) does not make a row."""
    from raptor.gui.ui.batch_dialogs import CompareDialog, METRICS
    d = CompareDialog(win)
    try:
        d._files = ["b.rbd"]
        d._job = _DoneJob([
            {"label": "A", "summary": _compare_summary(
                Mean_Flow={"mean": None}, Grand_Total={"mean": None})},
            {"label": "B", "summary": _compare_summary(
                Mean_Flow={"mean": None}, Grand_Total={"mean": None})},
        ])
        d._show_results()
        assert d._table.rowCount() == len(METRICS)
        assert [row[0] for row in d._csv()[1]] == [k for k, _, _ in METRICS]
    finally:
        d.close()


def test_compare_grand_total_best_uses_analysis_flags(win):
    """Old batch entries without ``analyses`` fall back to their summary
    keys, so a capacity-on/off pair still suppresses Grand Total's best."""
    from raptor.gui.ui.batch_dialogs import CompareDialog
    d = CompareDialog(win)
    try:
        d._files = ["b.rbd"]
        d._job = _DoneJob([
            {"label": "A", "summary": _compare_summary(
                Mean_Flow={"mean": 10.0}, Grand_Total={"mean": 100.0})},
            {"label": "B", "summary": _compare_summary(
                Grand_Total={"mean": 50.0})},
        ])
        d._show_results()
        rows = {d._table.verticalHeaderItem(r).text().removesuffix(" ($)"): r
                for r in range(d._table.rowCount())}
        assert not d._table.item(rows["Grand total"], 1).font().bold()
        assert "Not comparable" in d._table.item(
            rows["Grand total"], 1).toolTip()
    finally:
        d.close()


def test_a_sweep_runs_on_a_copy(win, monkeypatch):
    from raptor.gui import cores
    monkeypatch.setattr(cores, "chosen", lambda: 1)
    d = win._open_sweep_dialog()
    assert d.select("Block  Block_1", "Failure") or d._choices
    d._trials.setValue(3)
    d._points.setValue(2)
    before = win._rbd.section("BLOCK_DATA").rows[1].get("FParam1")
    d._start()
    _wait(lambda: d._job.done)
    d._poll()
    assert len(d._job.results) == 2
    assert all(not r.get("error") for r in d._job.results), d._job.results
    assert d._table.rowCount() == 2
    assert d._chart.points
    assert win._rbd.section("BLOCK_DATA").rows[1].get("FParam1") == before


def test_sweep_table_columns_include_reliability_and_export_as_shown(
        win, monkeypatch, tmp_path):
    """#390: the sweep table had fixed columns, no reliability, and its
    export ignored what was on screen."""
    from raptor.gui.ui.batch_dialogs import SweepDialog
    d = SweepDialog(win)
    try:
        headers = [d._table.horizontalHeaderItem(c).text()
                   for c in range(d._table.columnCount())]
        assert "Reliability" in headers and "Availability" in headers
        d._job = _DoneJob([
            {"label": "1", "summary": {
                "Availability": {"mean": 0.9},
                "Reliability": {"mean": 0.8},
                "MTBDE": {"mean": 100.0},
                "MDT": {"mean": 10.0},
                "System_Failures": {"mean": 2.0}}},
        ])
        d._show_results()
        d._toggle_table_metric("Reliability", False)
        headers = [d._table.horizontalHeaderItem(c).text()
                   for c in range(d._table.columnCount())]
        assert "Reliability" not in headers
        csv_headers, rows = d._csv()
        assert "Reliability" not in csv_headers
        assert len(rows[0]) == len(csv_headers)

        from raptor.gui.ui import filedialogs
        out = tmp_path / "sweep.xlsx"
        monkeypatch.setattr(filedialogs, "getSaveFileName",
                            lambda *a, **k: (str(out), "Excel workbooks"))
        d._export()
        assert out.is_file()
        from openpyxl import load_workbook
        sheet = load_workbook(out).active
        written = [c.value for c in next(sheet.iter_rows(max_row=1))]
        assert written[0] == "Value"
        assert "Reliability" not in written
        assert "Availability" in written
    finally:
        d.close()


def test_sweep_export_says_error_where_the_table_does(win):
    """#458: a failed run showed "error" on screen but blank cells in CSV."""
    from raptor.gui.ui.batch_dialogs import SweepDialog
    d = SweepDialog(win)
    try:
        d._job = _DoneJob([
            {"label": "1", "summary": {
                "Availability": {"mean": 0.9},
                "Reliability": {"mean": 0.8},
                "MTBDE": {"mean": 100.0},
                "MDT": {"mean": 10.0},
                "System_Failures": {"mean": 2.0}}},
            {"label": "2", "error": "RuntimeError: boom"},
        ])
        d._show_results()
        headers, rows = d._csv()
        assert headers[0] == "Value"
        assert rows[0][0] == "1" and rows[0][1] != ""
        assert rows[1][0] == "2"
        assert rows[1][1:] == ["error"] * (len(headers) - 1)
        assert d._table.item(1, 1).text() == "error"
        assert d._table.item(1, 1).toolTip() == "RuntimeError: boom"
    finally:
        d.close()


def test_sweep_export_marks_an_undefined_measure(win):
    """A blank cell must not hide "no value"; the table shows an em dash."""
    from raptor.gui.ui.batch_dialogs import SweepDialog
    d = SweepDialog(win)
    try:
        d._job = _DoneJob([
            {"label": "1", "summary": {"Availability": {"mean": 0.9}}},
        ])
        d._show_results()
        headers, rows = d._csv()
        at = headers.index("MTBDE")
        assert rows[0][at] == "—"
        assert d._table.item(0, at).text() == "—"
    finally:
        d.close()


def test_compare_export_says_error_where_the_table_does(win):
    """#458: the Compare export had the same blank-column failure."""
    from raptor.gui.ui.batch_dialogs import CompareDialog
    d = CompareDialog(win)
    try:
        d._files = ["b.rbd"]
        d._job = _DoneJob([
            {"label": "A", "summary": _compare_summary()},
            {"label": "B", "error": "RuntimeError: boom"},
        ])
        d._show_results()
        headers, rows = d._csv()
        assert headers == ["metric", "A", "B"]
        assert all(row[2] == "error" for row in rows), rows
        assert d._table.item(0, 1).text() == "error"
    finally:
        d.close()


def test_compare_needs_another_model_then_runs(win, monkeypatch, tmp_path):
    import shutil
    from raptor.gui import cores
    monkeypatch.setattr(cores, "chosen", lambda: 1)
    d = win._open_compare_dialog()
    assert "at least one more" in d._plan.text()
    d.add_paths([MODEL])                     # this model: refused
    assert d._files == [] and "already" in d._plan.text()
    copy = tmp_path / "input.rbd"
    shutil.copy(MODEL, copy)
    d.add_paths([str(copy)])
    d._trials.setValue(3)
    d._start()
    _wait(lambda: d._job.done)
    d._poll()
    assert [r["label"] for r in d._job.results] == ["This model",
                                                    "input.rbd"]
    assert d._table.columnCount() == 2
    headers, rows = d._csv()
    assert headers[0] == "metric" and rows[0][0] == "Availability"


def test_a_multi_core_run_can_be_stopped_and_says_why_jump_is_off(
        win, monkeypatch):
    from raptor.gui import cores
    monkeypatch.setattr(cores, "chosen", lambda: 2)
    win._live_sim_action.setChecked(False)
    win._run_count_spin.setValue(400)
    win._run_count_spin.editingFinished.emit()   # a real edit now
    win._dirty = False                           # (no save-first prompt)
    win._on_run()
    try:
        assert win._command_state().run == "background"
        assert win._bg_state["workers"] == 2
        win._refresh_commands()
        assert win._stop_run_action.isEnabled()
        assert not win._jump_action.isEnabled()
        assert "several cores" in win._jump_action.toolTip()
    finally:
        win._stop_run_action.trigger()
        _wait(lambda: not win._run_in_progress)


def test_stopping_a_sweep_does_not_report_an_error(win, monkeypatch):
    """The point in flight when Stop is pressed used to come back as an
    "error" row (RunCancelledError) and count as a failure."""
    from raptor.gui.ui.batch_dialogs import BatchJob
    import threading
    job = BatchJob.__new__(BatchJob)
    job.results, job.done, job.current = [], False, ""
    job.abort = threading.Event()
    job.abort.set()
    import tempfile
    job._tmp = tempfile.TemporaryDirectory()
    job._models = [("1", win._model_for_engine(copy=True), [])]
    job.num_runs, job.workers = 2, 1
    job._work()
    assert job.results == [] and job.done


def test_sweep_values_are_round_and_bad_values_refused():
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui.batch_dialogs import (element_choices, invalid_value,
                                             sweep_values)
    assert sweep_values(500, 3000, 8, False)[1] == "857.143"
    rbd = load_rbds("new_docs/models/Espresso1.rbds")
    pump = dict(element_choices(rbd))["Block  Pump_A"][0]
    assert invalid_value(rbd, pump, ["100", "200"]) is None
    why = invalid_value(rbd, pump, ["100", "-5"])
    assert why and "-5" in why


def test_reopening_a_window_keeps_its_results_until_the_model_changes(win):
    d = win._open_sweep_dialog()
    d._trials.setValue(7)
    assert win._open_sweep_dialog() is d
    assert d._trials.value() == 7
    view = win._diagram_dock.view
    view.set_block_fail_params(next(iter(view.blocks)), [123, 0, 0])
    assert win._open_sweep_dialog() is not d


def test_compare_names_two_files_called_the_same(tmp_path):
    from raptor.gui.ui.batch_dialogs import model_labels
    a = tmp_path / "v1" / "m.rbds"
    b = tmp_path / "v2" / "m.rbds"
    assert model_labels([str(a), str(b), "x/other.rbds"]) == [
        "v1/m.rbds", "v2/m.rbds", "other.rbds"]


def test_the_trials_box_on_the_ribbon_is_a_read_only_mirror(win):
    spin = win._run_count_spin
    assert spin.isReadOnly()
    win._run_panel._trials.setValue(37)
    win._run_panel._trials.editingFinished.emit()
    assert win._current_experiment()["trials"] == 37
    assert spin.value() == 37


def test_compare_hands_a_model_to_the_differences_window(win, tmp_path):
    import shutil
    copy = tmp_path / "other.rbd"
    shutil.copy(MODEL, copy)
    d = win._open_compare_dialog()
    d.add_paths([str(copy)])
    d._list.setCurrentRow(1)
    assert d._whats_diff.isEnabled()
    d._open_differences()
    diff = win._diff_dialog
    assert diff._other.isChecked() and diff._other_path == str(copy)


def test_closing_a_running_sweep_leaves_it_ready_to_run_again(win, monkeypatch):
    """Closed while running, the window came back with Run greyed out and
    Stop live for good: the poll that resets them had been stopped."""
    from raptor.gui import cores
    monkeypatch.setattr(cores, "chosen", lambda: 1)
    d = win._open_sweep_dialog()
    d._trials.setValue(20_000)
    d._points.setValue(5)
    d._start()
    d.close()
    assert win._open_sweep_dialog() is d
    assert d._run_btn.isEnabled() and not d._stop_btn.isEnabled()
    assert d._progress.format().startswith("Stopped")


def test_running_banner_names_cores_as_the_setting_still_live(win, monkeypatch):
    """G13: the banner said every run setting was locked beside a Cores
    hint saying it "takes effect while the run is going"."""
    monkeypatch.setattr(win, "_run_or_step_active", lambda: True)
    monkeypatch.setattr(win, "_run_in_progress", True, raising=False)
    monkeypatch.setattr(win, "_bg_state", {"workers": 4, "done": False},
                        raising=False)
    win._update_readiness()
    text = win._run_panel._readiness.text()
    assert "Run settings except Cores are locked until it finishes." in text
    win._bg_state = {"workers": 1, "done": False}
    win._update_readiness()
    assert "Run settings are locked until it finishes." in \
        win._run_panel._readiness.text()
    monkeypatch.undo()          # before `win` closes: no run is left "on"


def test_a_background_run_with_an_element_cut_says_so(win, monkeypatch):
    """F5 runs in the background; its results carry the out-of-service note
    as the synchronous path's do, so a what-if is not taken for the model
    as built."""
    from raptor.core.fileio import out_of_service
    from raptor.gui import cores
    monkeypatch.setattr(cores, "chosen", lambda: 1)
    bid = int(float(win._rbd.sections["BLOCK_DATA"].rows[1]["ID"]))
    out_of_service.set_state(win._rbd, "block", bid, "cut")
    win._live_sim_action.setChecked(False)
    win._run_count_spin.setValue(20)
    win._run_count_spin.editingFinished.emit()
    win._dirty = False
    win._on_run()
    _wait(lambda: not win._run_in_progress)
    assert any(n.startswith("Note: Out of service:")
               for n in win._results._notes)


def _sweep_entry(label, cwa_sem, total_sem):
    return {"label": label, "summary": {
        "Availability": {"mean": 0.9, "sem": 0.01},
        "Capacity_Weighted_Availability": {"mean": 0.8 + float(label) / 100,
                                           "sem": cwa_sem},
        "Grand_Total": {"mean": 1000.0 * float(label), "sem": total_sem}}}


def _columns_action(d, label):
    return next(a for a in d._columns_btn.menu().actions()
                if a.text() == label)


def test_sweep_plot_offers_the_measures_added_with_columns(win):
    """#824: Plot offered only the standard measures, so a capacity or cost
    measure added to the table with Columns... could not be plotted."""
    from raptor.gui.ui.batch_dialogs import METRICS, SweepDialog
    d = SweepDialog(win)
    try:
        standard = [k for k, _, _ in METRICS]
        assert d.plot_metrics() == standard
        _columns_action(d, "Delivered capacity fraction").setChecked(True)
        _columns_action(d, "Grand total").setChecked(True)
        offered = [d._metric.itemData(i) for i in range(d._metric.count())]
        assert offered == standard + ["Capacity_Weighted_Availability",
                                      "Grand_Total"]
        assert d._metric.itemText(offered.index("Grand_Total")) == "Grand total"

        d._job = _DoneJob([_sweep_entry("1", 0.002, 50.0),
                           _sweep_entry("2", 0.004, 80.0)])
        d._metric.setCurrentIndex(offered.index("Grand_Total"))
        assert d._chart.y_label == "Grand total"
        assert d._chart.points == [(1.0, 1000.0, 50.0), (2.0, 2000.0, 80.0)]
        assert d._chart.has_band()
        lows, highs = d._chart._bands()
        assert lows == pytest.approx([1000 - 1.96 * 50, 2000 - 1.96 * 80])
        assert highs == pytest.approx([1000 + 1.96 * 50, 2000 + 1.96 * 80])
        d._chart.resize(400, 260)
        assert not d._chart.grab().isNull()
        # A cost's tick label fits left of the plot.
        wide = d._chart.fontMetrics().horizontalAdvance("1.81663e+06")
        assert d._chart.left_margin((1.81663e6,)) >= 26 + wide

        # Unticking another column keeps the plotted measure chosen.
        _columns_action(d, "Delivered capacity fraction").setChecked(False)
        assert d._metric.currentData() == "Grand_Total"
        assert "Capacity_Weighted_Availability" not in d.plot_metrics()
        # Unticking the plotted one goes back to Availability.
        _columns_action(d, "Grand total").setChecked(False)
        assert d._metric.currentData() == "Availability"
        assert d._chart.y_label == "Availability"
    finally:
        d.close()


def test_sweep_plot_draws_no_band_for_a_measure_without_an_se(win):
    """A measure whose runs give no standard error is a plain line: no
    band is invented for it, not even a zero-width one at some points."""
    from raptor.gui.ui.batch_dialogs import SweepDialog
    d = SweepDialog(win)
    try:
        _columns_action(d, "Delivered capacity fraction").setChecked(True)
        d._job = _DoneJob([_sweep_entry("1", None, None),
                           _sweep_entry("2", 0.004, None)])
        d._metric.setCurrentIndex(
            d._metric.findData("Capacity_Weighted_Availability"))
        assert [s for _, _, s in d._chart.points] == [None, 0.004]
        assert not d._chart.has_band()
        lows, highs = d._chart._bands()
        means = [m for _, m, _ in d._chart.points]
        assert lows == means and highs == means
        d._chart.resize(400, 260)
        assert not d._chart.grab().isNull()
    finally:
        d.close()


def test_a_spare_pool_can_be_swept():
    """#824: the Sweep could change blocks, nodes and rates but no spare
    pool. A pool offers its stock and the numbers of each ordering
    strategy that is on, as `--set pool:` paths."""
    from raptor.api.paths import planned_changes
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui.batch_dialogs import element_choices, invalid_value
    rbd = load_rbds("new_docs/models/DC1.rbds")      # RSO and ESO on, SLO off
    targets = dict(element_choices(rbd))["Spare pool  CRAC_Spares"]
    by_label = {t.label: t for t in targets}
    assert list(by_label) == [
        "Initial stock", "New spares per order", "New spares arrive every",
        "Emergency shipping time", "Spare purchase cost",
        "Emergency shipping cost"]
    stock = by_label["Initial stock"]
    assert (stock.path, stock.current, stock.integer, stock.lo) == (
        "pool:CRAC_Spares.stock", 3.0, True, 0)
    assert by_label["New spares arrive every"].current == 720.0
    # Every path is one `--set pool:` takes.
    for t in targets:
        cells = planned_changes(rbd, [f"{t.path}={int(t.current) + 1}"])
        assert len(cells["cells"]) == 1, t
    assert invalid_value(rbd, stock, ["0", "5"]) is None
    why = invalid_value(rbd, by_label["New spares per order"], ["0", "2"])
    assert why and "Can't sweep to 0" in why

    rbd.section("SPARE_POOL_DATA").rows[0]["SLO"] = "1"
    labels = [t.label for t in dict(element_choices(rbd))[
        "Spare pool  CRAC_Spares"]]
    assert {"Order level", "Order quantity", "SLO delivery time"} <= set(labels)


def test_a_spare_pool_sweep_runs(win, monkeypatch):
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui import cores
    monkeypatch.setattr(cores, "chosen", lambda: 1)
    path = "new_docs/models/DC1.rbds"
    win._load_into_app(load_rbds(path), path)
    d = win._open_sweep_dialog()
    assert d.select("Spare pool  CRAC_Spares", "Initial stock")
    d._from.setValue(0)
    d._to.setValue(2)
    assert d._values() == ["0", "1", "2"]
    d._trials.setValue(3)
    d._start()
    _wait(lambda: d._job.done)
    d._poll()
    assert [r["label"] for r in d._job.results] == ["0", "1", "2"]
    assert all(not r.get("error") for r in d._job.results), d._job.results
    assert d._chart.x_label == "CRAC_Spares — Initial stock"
    assert win._rbd.section("SPARE_POOL_DATA").rows[0]["Stock"] == "3"


def test_an_out_of_service_run_is_marked_wherever_its_results_are_read(win, monkeypatch):
    """#721: only the Summary table's notes said it. The Overview, the Story
    and Report Text had no word of it, the last status line said only
    "Completed 20 runs successfully", and the model id was the same."""
    from raptor.core.fileio import out_of_service
    from raptor.gui import cores, out_of_service_text
    monkeypatch.setattr(cores, "chosen", lambda: 1)
    win._live_sim_action.setChecked(False)
    win._run_count_spin.setValue(20)
    win._run_count_spin.editingFinished.emit()

    def run_it():
        win._dirty = False
        win._on_run()
        _wait(lambda: not win._run_in_progress)
        return win._results._manifest["model_hash"], win.statusBar().currentMessage()

    built, status = run_it()
    results = win._results
    assert "out of service" not in status and results._scope_banner.isHidden()
    bid = int(float(win._rbd.sections["BLOCK_DATA"].rows[1]["ID"]))
    out_of_service.set_state(win._rbd, "block", bid, "cut")
    with monkeypatch.context() as patch:        # in the window's language
        patch.setattr(out_of_service_text, "_state", lambda _state: "getrennt")
        _cut, status = run_it()
        assert "(getrennt) out of service" in status
        assert "(getrennt)" in results._scope_banner.text()
    cut, status = run_it()
    assert "Completed 20 runs" in status and "(cut) out of service" in status
    assert not results._scope_banner.isHidden()
    assert "Out of service:" in results._scope_banner.text()
    story = results._story_page._story
    assert story.findings[0].rule == "S-RUN-003"
    assert cut != built
    out_of_service.set_state(win._rbd, "block", bid, None)
    again, status = run_it()
    assert again == built and "out of service" not in status
    assert results._scope_banner.isHidden()
