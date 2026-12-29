"""Analyse tab: What If, Sensitivity and the three optimisers run in the
background on a copy, show what they measured, and Apply writes the chosen
change into the model as one undo step."""
from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui

SPEC = {
    "blocks": [
        {"name": "Pump", "fail_dist": "Weibull", "fail_params": [2.0, 100.0, 0.0],
         "repair_dist": "Fixed", "repair_params": [5, 0, 0],
         "uses_pm": 1, "pm_freq": 400.0, "pm_dist": "Fixed", "pm_params": [2, 0, 0],
         "pm_cost": 1.0, "pm_fixed_cost": 10.0, "rep_fixed_cost": 100.0,
         "spare_pool": "Seals", "sp_type": "Pooled",
         "resource1_name": "Crew", "num_res": 1, "res1_rep": 1},
        {"name": "Valve", "fail_dist": "Exponential", "fail_params": [400],
         "repair_dist": "Exponential", "repair_params": [2]}],
    "spare_pools": [{"name": "Seals", "stock": 0, "rso": 1, "new_spares": 1,
                     "arrive_every": 200.0}],
    "resources": [{"name": "Crew", "num_in": 1}],
    "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
    "links": [{"from": "Start", "to": "Pump"}, {"from": "Pump", "to": "Valve"},
              {"from": "Valve", "to": "End"}],
    "experiment": {"trials": 4, "termination_type": "TimeSim", "term_condition": 1000.0},
}


@pytest.fixture
def win(tmp_path):
    from raptor.api import build
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    settings.set_value("files/save_before_run", "never")
    w = MainWindow()
    w._load_into_app(build.build_from_spec(SPEC), str(tmp_path / "m.rbd"))
    yield w
    w._dirty = False
    w.close()


def _run(dlg, seconds: float = 180.0) -> None:
    assert dlg.start(), dlg.caption.text()
    assert not dlg._run_btn.isEnabled() and dlg._stop_btn.isEnabled()
    end = time.monotonic() + seconds
    while dlg._job is not None and not dlg._job.done and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.02)
    dlg._poll()
    assert dlg._job.error is None, dlg._job.error
    assert dlg._run_btn.isEnabled() and not dlg._stop_btn.isEnabled()


def _rows(w, section):
    # pool and resource rows have no ID; BLOCK_DATA's ID 0 is the template
    return [r for r in w._diagram_dock.view._rbd_ref.section(section).rows
            if str(r.get("ID", "x")) != "0"]


def _pump(w):
    return next(r for r in _rows(w, "BLOCK_DATA") if r.get("blockName") == "Pump")


def test_the_analyse_tab_holds_the_analyses(win):
    from raptor.gui.command_table import LAYOUT
    page = next(p for p in LAYOUT if p.title == "Analyse")
    ids = [b.id for g in page.groups for b in g.items if hasattr(b, "id")]
    for cid in ("analyse.whatif", "sim.recommend", "analyse.sensitivity", "sim.sweep",
                "analyse.optimise_spares", "analyse.optimise_pm",
                "analyse.optimise_crews", "sim.compare"):
        assert cid in ids
    assert win._whatif_action.text() == "What If…"


def test_what_if_labels_the_scope_and_the_block_picker(win):
    """G46: "Block" labelled the scope box ("Whole model"); the picker that
    chooses the block had no label. The separator rule is ; everywhere."""
    from PySide6.QtWidgets import QLabel
    from raptor.gui.ui.whatif_dialog import SCENARIO_TIPS
    dlg = win._open_whatif_dialog()
    buddies = {lbl.text(): lbl.buddy() for lbl in dlg.findChildren(QLabel)
               if lbl.buddy() is not None}
    assert buddies["Scope"] is dlg._scope
    assert buddies["Block"] is dlg._block
    # no hierarchies here: the scope box, and so its label, are hidden
    scope = next(lbl for lbl in dlg.findChildren(QLabel) if lbl.text() == "Scope")
    assert scope.isHidden() == dlg._scope.isHidden()
    assert dlg.scenarios.horizontalHeaderItem(1).text() == \
        "Changes (separate with ;)"
    assert "separated with ;" in SCENARIO_TIPS[1]
    assert "Pump_A," not in SCENARIO_TIPS[1]
    dlg.close()


def test_what_if_compares_a_preset_and_applies_it(win):
    dlg = win._open_whatif_dialog()
    assert win._open_whatif_dialog() is dlg
    assert dlg.start() is False and "Add a scenario" in dlg.caption.text()
    dlg._block.setCurrentText("Pump")
    labels = [dlg._preset.itemText(i) for i in range(dlg._preset.count())]
    assert "half the repair time" in labels and "one more spare" in labels
    dlg._preset.setCurrentText("half the repair time")
    dlg._add_preset()
    dlg._trials.setValue(4)
    _run(dlg)
    assert dlg.table.rowCount() == 2
    assert dlg.table.item(0, 0).text() == "Base"
    assert dlg.table.item(1, 0).text() == "Pump: half the repair time"
    assert "pts" in dlg.table.item(1, 2).text()
    assert "Availability" in dlg.result_text()
    dlg.table.selectRow(1)
    assert dlg._apply_btn.isEnabled()
    assert dlg.apply_selected()
    assert float(_pump(win)["RParam1"]) == pytest.approx(2.5)
    assert not dlg._apply_btn.isEnabled()
    win._undo_stack.undo()
    assert float(_pump(win)["RParam1"]) == pytest.approx(5.0)


def test_sensitivity_draws_the_tornado_and_applies_the_better_end(win):
    dlg = win._open_sensitivity_dialog()
    dlg._top.setValue(3)
    dlg._trials.setValue(4)
    _run(dlg)
    rows = dlg.chart.rows
    assert rows and rows == sorted(rows, key=lambda r: -(r["swing"] or 0))
    assert "swing" in dlg.result_text()
    chosen = dlg.selection()
    if chosen is not None:                      # an end that improves the metric
        assert dlg.apply_selected()
        win._undo_stack.undo()


def test_spares_optimiser_recommends_and_applies_a_stock(win):
    dlg = win._open_optimise_spares()
    dlg._target.setValue(50.0)
    dlg._budget.setValue(3)
    dlg._trials.setValue(4)
    _run(dlg)
    # G10: row 0 is today's stock, read against the recommendation
    assert dlg.table.rowCount() == len(dlg.result["points"]) + 1 >= 2
    assert dlg.table.item(0, 0).text().startswith("Today")
    dlg.table.selectRow(0)
    assert dlg.selection() is None and not dlg._apply_btn.isEnabled()
    assert dlg.result["recommended"] is not None
    bold = next(i for i in range(1, dlg.table.rowCount()) if dlg.table.item(i, 0).font().bold())
    dlg.table.selectRow(bold)
    _key, _label, changes = dlg.selection()
    assert all(c.startswith("pool:Seals.") for c in changes)
    if any(c != "pool:Seals.stock=0" for c in changes):
        assert dlg.apply_selected()
        pool = next(r for r in _rows(win, "SPARE_POOL_DATA") if r.get("PoolName") == "Seals")
        assert int(float(pool["Stock"])) == dlg.result["recommended"]["stocks"]["Seals"]
        win._undo_stack.undo()


def test_pm_optimiser_lists_each_block(win):
    dlg = win._open_optimise_pm()
    dlg._trials.setValue(3)
    _run(dlg)
    blocks = [dlg.table.item(i, 0).text() for i in range(dlg.table.rowCount())]
    assert "Pump" in blocks
    assert dlg.caption.text()
    # the formula's screen and the simulated verdict are named apart
    headers = [dlg.table.horizontalHeaderItem(c).text() for c in range(dlg.table.columnCount())]
    assert headers == ["Block", "Formula screen", "Best simulated option",
                       "Its availability", "Recommendation"]
    pump = blocks.index("Pump")
    assert dlg.table.item(pump, 1).text() in ("PM may pay", "PM cannot pay", "not enough data")
    assert dlg.table.item(pump, 4).text().startswith(("change to", "keep as is", "not simulated"))


def test_crew_optimiser_applies_the_size(win):
    dlg = win._open_optimise_crews()
    dlg._target.setValue(50.0)
    dlg._extra.setValue(1)
    dlg._trials.setValue(3)
    _run(dlg)
    assert dlg.table.item(0, 0).text() == "Crew"
    units = int(dlg.table.item(0, 1).text())
    _key, _label, changes = dlg.selection()
    assert changes == [f"resource:Crew.units={units}"]
    if units != 1:
        assert dlg.apply_selected()
        crew = next(r for r in _rows(win, "RESOURCE_DATA") if r.get("PoolName") == "Crew")
        assert int(float(crew["NumIn"])) == units
        win._undo_stack.undo()


def test_a_model_without_pools_says_so(tmp_path):
    from raptor.api import build
    from raptor.gui.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    w = MainWindow()
    spec = {**SPEC, "spare_pools": [], "resources": [],
            "blocks": [{k: v for k, v in b.items()
                        if k not in ("spare_pool", "sp_type", "resource1_name", "num_res",
                                     "res1_rep")} for b in SPEC["blocks"]]}
    w._load_into_app(build.build_from_spec(spec), str(tmp_path / "n.rbd"))
    try:
        spares = w._open_optimise_spares()
        assert spares.start() is False and "no finite spare pool" in spares.caption.text()
        crews = w._open_optimise_crews()
        assert crews.start() is False and "no repair resource" in crews.caption.text()
    finally:
        w._dirty = False
        w.close()


def test_trials_to_precision_sizes_the_next_run(win):
    from raptor.gui.command_table import LAYOUT
    page = next(p for p in LAYOUT if p.title == "Simulate")
    assert "sim.precision" in [b.id for g in page.groups for b in g.items if hasattr(b, "id")]
    win._run_panel._precision_btn.click()
    dlg = win._precision_dialog
    dlg._target.setValue(30.0)
    dlg._max.setValue(400)
    _run(dlg)
    result = dlg.result
    assert dlg.table.rowCount() == len(result.history) >= 1
    assert result.trials == result.history[-1]["trials"]
    assert "unavailability" in dlg.caption.text()
    if result.trials != int(win._current_experiment()["trials"]):
        assert dlg.apply_selected()
        assert int(win._current_experiment()["trials"]) == result.trials
        assert win._run_panel._trials.value() == result.trials
        win._undo_stack.undo()
        assert int(win._current_experiment()["trials"]) == 4


def test_undoing_a_run_setting_puts_the_experiment_back_too(win):
    # undo used to restore NumRuns but leave the experiment (which the panel
    # and the next run read) at the new value
    win._set_exp_field("trials", 77)
    assert int(win._current_experiment()["trials"]) == 77
    win._undo_stack.undo()
    assert int(win._current_experiment()["trials"]) == 4
    assert win._run_panel._trials.value() == 4
    assert int(float(win._rbd.section("SYSTEM_DATA").rows[0]["NumRuns"])) == 4
    win._undo_stack.redo()
    assert int(win._current_experiment()["trials"]) == 77
    assert win._run_panel._trials.value() == 77


def test_estimate_from_experience_writes_the_law_as_one_undo_step(win):
    from PySide6.QtWidgets import QPushButton
    view = win._diagram_dock.view
    valve = next(bid for bid, b in view.blocks.items() if b.name == "Valve")
    win._inspector.show_block(valve, view.blocks)
    win._inspector.ensure_all_tabs_built()
    buttons = [b for b in win._inspector.findChildren(QPushButton)
               if b.text() == "Estimate from experience…"]
    assert len(buttons) == 2                        # failure and repair
    next(b for b in buttons if "share fails" in b.toolTip()).click()
    dlg = win._experience_dialog
    assert dlg.block_id == valve and dlg.use == "fail"
    assert not dlg.apply_btn.isEnabled()            # no ages yet
    dlg.set_answers([(10, 300), (50, 100)])
    assert dlg.fit is None and "inconsistent" in dlg.summary.text()
    dlg.set_answers([(10, 100), (50, 300)])
    assert dlg.fit["law"] == "weibull" and "wears out" in dlg.summary.text().lower()
    assert dlg.apply()
    row = next(r for r in _rows(win, "BLOCK_DATA") if r.get("blockName") == "Valve")
    assert int(float(row["FDist"])) == 15
    assert float(row["FParam1"]) == pytest.approx(dlg.fit["params"]["shape"], rel=1e-5)
    win._undo_stack.undo()
    row = next(r for r in _rows(win, "BLOCK_DATA") if r.get("blockName") == "Valve")
    assert int(float(row["FDist"])) == 4 and float(row["FParam1"]) == pytest.approx(400)


def test_a_stopped_study_says_its_results_are_partial_and_cannot_be_applied(win):
    dlg = win._open_whatif_dialog()
    dlg._block.setCurrentText("Pump")
    dlg._preset.setCurrentText("half the repair time")
    dlg._add_preset()
    dlg._trials.setValue(2)
    _run(dlg)
    dlg._job.abort.set()                # as if Stop came before the end
    dlg._poll()
    assert dlg._progress.format() == "Stopped: partial results"
    assert dlg.caption.text().startswith("Stopped before the end")
    dlg.table.selectRow(1)
    assert not dlg._apply_btn.isEnabled()


def test_a_failed_study_shows_the_message_not_the_exception_class(win):
    from raptor.gui.ui.analysis_dialog import AnalysisJob

    def work(ws, mid, progress, abort):
        raise ValueError("no input could be varied in this model")
    job = AnalysisJob(win._rbd, work)
    job.start()
    job.wait(10)
    assert job.error == "no input could be varied in this model"


def test_a_hollow_tornado_bar_cannot_be_applied(win):
    dlg = win._open_sensitivity_dialog()
    row = {"input": {"name": "Pump repair", "low": {"path": "x"}, "high": {"path": "y"}},
           "low": {"effect": -0.01}, "high": {"effect": 0.02}, "swing": 0.03,
           "_lower_better": False}
    dlg.chart.set_rows([{**row, "distinguishable": False}], True)
    dlg.chart.selected = 0
    assert dlg.selection() is None
    assert "noise" in dlg._apply_btn.toolTip()
    dlg.chart.set_rows([{**row, "distinguishable": True}], True)
    dlg.chart.selected = 0
    chosen = dlg.selection()
    assert chosen is not None and chosen[0] == ("Pump repair", "high")
    assert dlg._apply_btn.toolTip() == ""


def test_turn_on_and_run_is_one_undo_step_and_runs(win, monkeypatch):
    runs = []
    monkeypatch.setattr(win, "_run_simulation", lambda: runs.append(1))
    stack = win._diagram_dock.view._stack
    before = stack.index()
    win._results.enable_requested.emit(["capacity_plot", "importance"])
    experiment = win._current_experiment()
    assert "capacity" in experiment["analyses"] and experiment["recording"]["capacity_plot"]
    assert experiment["importance"] == "both"
    assert stack.index() == before + 1 and runs == [1]
    assert win._run_panel._recording_checks["capacity_plot"].isChecked()
    stack.undo()
    experiment = win._current_experiment()
    assert "capacity" not in experiment["analyses"]
    assert not experiment["recording"]["capacity_plot"] and experiment["importance"] != "both"


def test_turning_on_a_recording_alone_is_still_undoable(win, monkeypatch):
    monkeypatch.setattr(win, "_run_simulation", lambda: None)
    stack = win._diagram_dock.view._stack
    before = stack.index()
    win._results.enable_requested.emit(["availability_plot"])
    assert win._current_experiment()["recording"]["ao_plot"]
    assert stack.index() == before + 1
    stack.undo()
    assert not win._current_experiment()["recording"]["ao_plot"]


def test_the_repair_dialog_speaks_of_repairs_throughout(win):
    view = win._diagram_dock.view
    valve = next(bid for bid, b in view.blocks.items() if b.name == "Valve")
    win._open_experience_dialog(valve, "repair")
    dlg = win._experience_dialog
    assert dlg.apply_btn.text() == "Use as Valve's repair law"
    assert dlg.chart.use == "repair"
    win._open_experience_dialog(valve, "fail")
    assert win._experience_dialog.apply_btn.text() == "Use as Valve's failure law"


def test_apply_is_ready_the_moment_the_job_is_done(win, monkeypatch):
    """The worker thread outlives its `done` flag by a moment; a button
    check in that moment kept Apply greyed out (seen on CI)."""
    dlg = win._open_whatif_dialog()
    dlg._block.setCurrentText("Pump")
    dlg._preset.setCurrentText("half the repair time")
    dlg._add_preset()
    dlg._trials.setValue(4)
    _run(dlg)
    monkeypatch.setattr(dlg._job, "is_running", lambda: True)
    dlg.table.selectRow(1)
    dlg.sync_buttons()
    assert dlg._apply_btn.isEnabled()


def test_a_study_says_it_runs_on_a_copy_and_when_the_model_changed(win):
    """U20: nothing said whether the model was frozen while a study ran,
    or that an edit made meanwhile is not in the result."""
    dlg = win._open_whatif_dialog()
    dlg._block.setCurrentText("Pump")
    dlg._preset.setCurrentText("half the repair time")
    dlg._add_preset()
    dlg._trials.setValue(4)
    assert dlg.start()
    assert not dlg._copy_note.isHidden() and "keep editing" in dlg._copy_note.text()
    win._model_revision = getattr(win, "_model_revision", 0) + 1    # an edit meanwhile
    dlg.finish()
    assert dlg.model_changed_since_run()
    assert not dlg._copy_note.isHidden() and "edited while this ran" in dlg._copy_note.text()
    _run(dlg)                                   # run again: current, so the note goes
    assert not dlg.model_changed_since_run() and dlg._copy_note.isHidden()


def test_a_study_says_how_long_is_left(win):
    """U18: the main run said "Approximately N left"; the studies did not."""
    import threading

    from raptor.gui.ui.run_eta import RunEstimate

    dlg = win._open_whatif_dialog()
    job = type("Job", (), {"done": False, "done_count": 2, "total": 8,
                           "label": "scenario 2 of 8", "abort": threading.Event()})()
    dlg._job = job
    dlg._eta = RunEstimate(started=time.monotonic() - 60.0)    # 2 steps in a minute
    dlg._poll()
    assert dlg.caption.text().startswith("Scenario 2 of 8…")
    assert "Approximately 3 minutes left" in dlg.caption.text()
    dlg._job = None


def test_what_if_plays_the_selected_scenario_before_and_after(win, tmp_path):
    from raptor.gui.ui.whatif_dialog import open_whatif
    dlg = open_whatif(win)
    dlg.add_scenario("Pump: faster repair", ["block:Pump.repair_params=1,0,0"])
    dlg.add_scenario("Nothing", ["block:Pump.pm_cost=1"])
    dlg._trials.setValue(12)
    assert not dlg._play_btn.isEnabled() and dlg.play_selected() is None
    _run(dlg)
    dlg.table.selectRow(0)
    assert not dlg._play_btn.isEnabled(), "Base has no before and after"
    dlg.table.selectRow(2)
    assert not dlg._play_btn.isEnabled(), "a scenario without effect has nothing to play"
    dlg.table.selectRow(1)
    assert dlg._play_btn.isEnabled()
    player = dlg.play_selected()
    assert player.windowTitle() == "Before and After"
    assert player.recommend_button.isHidden()
    assert player._scenes[0].key == "today" and player._scenes[1].key == "after"
    assert "Pump: faster repair" in player._scenes[1].say
    page = tmp_path / "change.html"
    player.save_web_page(str(page))
    assert "12 runs of each design" in page.read_text(encoding="utf-8")
    # a second press replaces the window instead of stacking another
    assert dlg.play_selected() is not player and not player.isVisible()
    dlg._change_player.close()
    dlg.close()


def test_what_if_offers_the_measure_and_every_surface_follows_it(tmp_path):
    """#801: a phased model was judged on availability alone, Reliability was
    only in the copied text, and that text gave 1 SE beside the table's 2."""
    import re

    from raptor.api import build
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    settings.set_value("files/save_before_run", "never")
    spec = {**SPEC, "phases": [
        {"name": "Ground", "dist": 19, "params": (20.0, 0.0, 0.0), "mission": 0},
        {"name": "Flight", "dist": 19, "params": (50.0, 0.0, 0.0), "mission": 1}]}
    w = MainWindow()
    w._load_into_app(build.build_from_spec(spec), str(tmp_path / "p.rbd"))
    try:
        dlg = w._open_whatif_dialog()
        assert not dlg._measure.isEnabled()
        dlg.add_scenario("Better pump", ["block:Pump.fail_params=2,500,0"])
        dlg._trials.setValue(30)
        _run(dlg)
        assert dlg._measure.currentData() == "reliability"
        assert dlg.table.horizontalHeaderItem(1).text() == "Reliability"
        assert "in reliability" in dlg.caption.text()
        table = dlg.table.item(1, 2).text()
        copied = next(ln for ln in dlg.result_text().split("Better pump", 1)[1].splitlines()
                      if "Reliability" in ln)
        shown, text = (re.search(r"± ([\d.]+)", t).group(1) for t in (table, copied))
        assert float(shown) == pytest.approx(float(text), rel=0.05)
        # another measure needs no new run, and changes the table, the
        # sentence and the copied text together
        job = dlg._job
        dlg._measure.setCurrentIndex(dlg._measure.findData("availability"))
        dlg._measure.activated.emit(dlg._measure.currentIndex())
        assert dlg._job is job
        assert dlg.table.horizontalHeaderItem(1).text() == "Availability"
        assert dlg.table.currentRow() == 1
        assert "in availability" in dlg.caption.text()
        assert dlg.caption.text().splitlines()[0] in dlg.result_text()
        # the time down is in the model's unit, not in points, and lower is better
        dlg._measure.setCurrentIndex(dlg._measure.findData("mdt"))
        dlg._measure.activated.emit(dlg._measure.currentIndex())
        assert "pts" not in dlg.table.item(1, 2).text()
        assert "%" not in dlg.table.item(0, 1).text()
        dlg.close()
    finally:
        w._dirty = False
        w.close()


def test_what_if_applies_the_scenario_picked_last_in_either_table(win):
    """#721: a click in the scenarios table left the first result selected,
    so Apply wrote another scenario than the one on the reader's row."""
    dlg = win._open_whatif_dialog()
    dlg.add_scenario("Faster", ["block:Pump.repair_params=1,0,0"])
    dlg.add_scenario("Longer", ["block:Pump.fail_params=2,500,0"])
    dlg._trials.setValue(4)
    _run(dlg)
    dlg.scenarios.setCurrentCell(0, 1)
    assert dlg.selection()[1] == "Faster"
    dlg.scenarios.setCurrentCell(1, 0)
    assert dlg.selection()[1] == "Longer" and dlg._apply_btn.isEnabled()
    dlg.table.selectRow(1)                      # and the other way
    assert dlg.scenarios.currentRow() == 0 and dlg.selection()[1] == "Faster"
    # a scenario changed since the run has no result to apply
    dlg.scenarios.item(1, 1).setText("block:Pump.fail_params=2,900,0")
    dlg.scenarios.setCurrentCell(1, 1)
    assert dlg.selection() is None and not dlg._apply_btn.isEnabled()
    dlg.close()


def test_an_edited_scenario_has_no_result_to_apply(win):
    """Apply wrote the change that was measured, not the one now in the row:
    editing the row being looked at did not let go of its result."""
    dlg = win._open_whatif_dialog()
    dlg.add_scenario("Longer", ["block:Pump.fail_params=2,500,0"])
    dlg._trials.setValue(4)
    _run(dlg)
    assert dlg.selection()[1] == "Longer" and dlg._apply_btn.isEnabled()
    dlg.scenarios.item(0, 1).setText("block:Pump.fail_params=2,900,0")
    assert dlg.selection() is None and not dlg._apply_btn.isEnabled()
    dlg.scenarios.item(0, 1).setText("block:Pump.fail_params=2,500,0")
    assert dlg.selection() is not None and dlg._apply_btn.isEnabled()
    dlg.close()


def test_the_metric_box_keeps_the_notes_and_leads_the_story(win):
    from raptor.api.scenarios.runner import LABELS
    from raptor.gui.ui import whatif_dialog
    assert whatif_dialog.MEASURES == LABELS
    dlg = win._open_whatif_dialog()
    dlg.add_scenario("Faster", ["block:Pump.repair_params=1,0,0"])
    dlg._trials.setValue(12)
    _run(dlg)
    assert any("2 standard errors" in label.text() and not label.isHidden()
               for label in dlg.findChildren(whatif_dialog.QLabel)
               if label is not dlg.caption)

    def choose(key):
        dlg._measure.setCurrentIndex(dlg._measure.findData(key))
        dlg._measure_chosen(0)
    choose("mdt")
    assert dlg._selected_change().field == "mdt"
    assert dlg.apply_selected()
    choose("availability")
    assert dlg._selected_change().field == "availability"
    text = dlg.caption.text()
    assert text.startswith("Applied Faster") and "availability" in text
    win._undo_stack.undo()
    dlg.close()


def test_the_crew_preset_reads_with_a_plural_name(win):
    dlg = win._open_whatif_dialog()
    dlg._block.setCurrentText("Pump")
    labels = [dlg._preset.itemText(i) for i in range(dlg._preset.count())]
    assert "one more unit of Crew" in labels
    dlg.close()
