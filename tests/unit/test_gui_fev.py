"""Failure Effects View in the main window: entering it without a run, clicking
elements, the phase arrows and erasers, hatching, and the Interactive Log
(which must write the same bytes as a real session)."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from raptor.core.fileio.rbd import load_rbd

GOLD = Path(__file__).resolve().parents[1] / "golden"
PHASED = GOLD / "FevPhasing3"


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    w.resize(1600, 900)
    w.show()
    qapp.processEvents()
    path = str(PHASED / "input.rbd")
    w._load_into_app(load_rbd(path), path)
    w._dirty = False
    qapp.processEvents()
    yield w
    w._invalidate_step_session()
    w._dirty = False
    w.close()


def _id(win, name):
    return win._fev.block_by_name(name).id


def _inspector_rows(win):
    return win._fev_inspector._rows


def _by_what_happened(win):
    win._fev_inspector._group.setCurrentIndex(1)


def test_the_fev_inspector_shows_the_structured_state(win):
    win._fev_view_action.setChecked(True)
    _by_what_happened(win)
    assert win._fev_inspector_dock.isVisible()
    rows = _inspector_rows(win)
    titles = [row.element for row in rows if row.heading]
    assert titles == ["SYSTEM", "FAILURES", "EFFECTS", "CAPACITY"]
    assert any(row[:3] == ("System", "Phase", "1 of 5") for row in rows)
    win._on_fev_phase_next()
    rows = _inspector_rows(win)
    assert any(row[:3] == ("System", "Phase", "2 of 5") for row in rows)
    # Category is in the copied text only: the section rows say it, and
    # its column cut every Detail short in a 340 px panel.
    table = win._fev_inspector._table
    assert table.isColumnHidden(0)
    assert table.item(0, 1).text() == "SYSTEM"
    assert table.horizontalScrollBarPolicy() == \
        Qt.ScrollBarPolicy.ScrollBarAlwaysOff

    # A click updates the table in place: Thermal is failed, and the
    # effects/capacity sections follow the new state.
    win._on_fev_target_clicked(_id(win, "Thermal"), "click")
    rows = _inspector_rows(win)
    assert any(row[:3] == ("Failed components", "Thermal", "Repairing")
               for row in rows)
    assert any(row.category.endswith(("components", "failures"))
               and row.element == "Attitude" for row in rows)


def test_the_fev_inspector_copy_buttons_copy_tsv_and_the_summary(win):
    from PySide6.QtWidgets import QApplication

    win._fev_view_action.setChecked(True)
    _by_what_happened(win)
    inspector = win._fev_inspector
    inspector.copy_all()
    copied = QApplication.clipboard().text()
    assert copied.startswith("Category\tElement\tState\tHierarchy\tDetail")
    assert "SYSTEM" in copied and "FAILURES" in copied

    row = next(i for i, values in enumerate(_inspector_rows(win))
               if values[1] == "Status")
    inspector._table.selectRow(row)
    inspector.copy_selected()
    selected = QApplication.clipboard().text()
    assert selected.startswith("Category\tElement\tState\tHierarchy\tDetail")
    assert "System\tStatus\t" in selected
    assert "FAILURES" not in selected

    inspector.copy_summary()
    assert "FAILURES" in QApplication.clipboard().text()


def test_leaving_fev_hides_the_inspector_and_restores_the_inspector_dock(win):
    win._fev_view_action.setChecked(True)
    assert win._fev_inspector_dock.isVisible()
    win._fev_view_action.setChecked(False)
    assert not win._fev_inspector_dock.isVisible()
    assert win._inspector_dock.isVisible()
    assert not win._fev_inspector_toggle_action.isEnabled()


def test_right_click_on_a_row_can_go_to_the_element(win, monkeypatch):
    win._fev_view_action.setChecked(True)
    inspector = win._fev_inspector
    row = next(i for i, values in enumerate(_inspector_rows(win))
               if values[1] == "SolarP_500W")
    captured = []
    monkeypatch.setattr(inspector, "_exec_menu",
                        lambda menu, pos: captured.append(menu))
    item = inspector._table.item(row, 1)       # Element (Category is hidden)
    inspector._show_context_menu(
        inspector._table.visualItemRect(item).center())
    menu = captured[0]
    actions = {action.text(): action for action in menu.actions()
               if action.text()}
    assert actions["Go to element"].isEnabled()
    seen = []
    inspector.locate_requested.connect(
        lambda kind, oid: seen.append((kind, oid)))
    actions["Go to element"].trigger()
    assert seen == [("block", win._fev.block_by_name("SolarP_500W").id)]


def test_go_to_element_enters_the_hierarchy_and_selects_the_block(win):
    win._fev_view_action.setChecked(True)
    block = win._fev.block_by_name("SolarP_500W")
    win._on_fev_element_locate("block", block.id)
    view = win._diagram_dock.view
    assert view._current_parent != 0
    assert block.id in view._block_items
    assert any(getattr(item, "_block_id", None) == block.id
               for item in view._scene.selectedItems())


def test_go_to_element_from_the_panel_makes_the_element_glow(win):
    win._fev_view_action.setChecked(True)
    block = win._fev.block_by_name("SolarP_500W")
    win._fev_inspector._go_to(("block", block.id))
    assert win._diagram_dock.view.highlight == ("block", block.id, None)


def _solar_farm(win, *failed):
    win._fev_inspector._group.setCurrentIndex(0)     # the choice is remembered
    from raptor.core.fileio.model_file import load_model_file
    win._load_into_app(load_model_file("new_docs/models/SolarFarm1.rbds"), None)
    win._dirty = False
    win._fev_view_action.setChecked(True)
    for name in failed:
        win._on_fev_target_clicked(_id(win, name), "click")
    return win._fev_inspector


def test_the_rows_are_grouped_by_hierarchy_in_natural_order(win):
    """#891: each hierarchy with its own state, then what is wrong in it."""
    panel = _solar_farm(win, "Inverter_10", "Comb_07_02", "Comb_07_01")
    headings = [(r.element, r.state, r.locator and r.locator[0])
                for r in panel._rows if r.heading]
    assert headings[0] == ("SYSTEM", "", None)
    assert headings[-1] == ("CAPACITY", "", None)
    assert ("Station_07", "Degraded", "hier") in headings
    assert headings.index(("Station_07", "Degraded", "hier")) < \
        headings.index(("Station_10", "Down", "hier"))
    at = next(i for i, r in enumerate(panel._rows) if r.element == "Station_07")
    assert [r.element for r in panel._rows[at + 1:at + 3]] == \
        ["Comb_07_01", "Comb_07_02"]
    assert panel._rows[at + 1].where == "Station_07"
    assert panel._table.isColumnHidden(3)        # the headings say it

    panel._group.setCurrentIndex(1)
    assert not panel._table.isColumnHidden(3)
    failed = [(r.element, r.where) for r in panel._rows
              if r.category == "Failed components"]
    assert failed == [("Comb_07_01", "Station_07"), ("Comb_07_02", "Station_07"),
                      ("Inverter_10", "Station_10")]


def test_the_choice_of_groups_is_remembered(win):
    from raptor.gui.ui.fev_inspector import FevInspectorDock
    win._fev_inspector._group.setCurrentIndex(1)
    assert FevInspectorDock()._group.currentData() is False
    win._fev_inspector._group.setCurrentIndex(0)
    assert FevInspectorDock()._group.currentData() is True


def test_the_filter_keeps_the_headings_of_what_it_shows(win):
    from PySide6.QtWidgets import QApplication
    panel = _solar_farm(win, "Comb_07_01", "Inverter_10")
    panel._filter.setText("station_07 repairing")
    shown = [r.element for i, r in enumerate(panel._rows)
             if not panel._table.isRowHidden(i)]
    assert shown == ["Station_07", "Comb_07_01"]
    assert panel._filter_note.text().startswith("1 of ")
    panel.copy_all()                 # the rows shown, as the button says
    copied = QApplication.clipboard().text()
    assert "Comb_07_01" in copied and "Inverter_10" not in copied
    # a click on the canvas fills the table again: the filter still holds
    win._on_fev_target_clicked(_id(win, "Comb_07_02"), "click")
    shown = [r.element for i, r in enumerate(panel._rows)
             if not panel._table.isRowHidden(i)]
    assert shown == ["Station_07", "Comb_07_01", "Comb_07_02"]
    panel._filter.clear()
    assert not any(panel._table.isRowHidden(i) for i in range(len(panel._rows)))


def test_a_model_with_no_hierarchy_offers_no_grouping_by_it(win):
    from raptor.core.fileio.model_file import load_model_file
    win._load_into_app(load_model_file("tests/golden/TwoBlockRedundancy/input.rbd"), None)
    win._dirty = False
    win._fev_view_action.setChecked(True)
    panel = win._fev_inspector
    assert panel._group.isHidden() and panel._table.isColumnHidden(3)
    assert "FAILURES" in [r.element for r in panel._rows]


def test_the_view_panels_toggle_controls_the_fev_inspector(win):
    """View > Panels has the same checkable entry as every other dock; it
    only makes sense while the Failure Effects View is enabled."""
    action = win._fev_inspector_toggle_action
    assert not action.isEnabled() and not action.isChecked()
    win._fev_view_action.setChecked(True)
    assert action.isEnabled() and action.isChecked()
    action.setChecked(False)
    assert not win._fev_inspector_dock.isVisible()
    assert action.isEnabled()          # can be brought back while FEV is open
    action.setChecked(True)
    assert win._fev_inspector_dock.isVisible()
    win._fev_view_action.setChecked(False)
    assert not action.isEnabled() and not action.isChecked()


def test_it_opens_without_a_run_and_closes(win):
    assert win._fev is None
    win._fev_view_action.setChecked(True)
    assert win._fev is not None and win._fev.phase_number == 1
    assert win._fev_erase_all_action.isEnabled()
    assert win._fev_phase_next_action.isEnabled()
    # A new run or step remains available from FEV; MainWindow leaves FEV
    # first.
    assert win._run_action.isEnabled()
    assert win._step_action.isEnabled()
    assert "Failure Effects View is open" not in win._run_action.toolTip()
    win._fev_view_action.setChecked(False)
    assert win._fev is None
    assert win._run_action.isEnabled()


def test_starting_a_step_leaves_fev(win):
    """Step starts a simulation, so it closes Failure Effects View first.

    Leaving both modes open let the step's live colours repaint the canvas
    while the FEV toggle and panel still showed the old hand-set state."""
    win._fev_view_action.setChecked(True)
    assert win._fev is not None
    win._step_action.trigger()
    assert win._fev is None
    assert not win._fev_view_action.isChecked()
    assert not win._fev_inspector_dock.isVisible()
    assert not win._diagram_dock.view._fev_view_open
    assert win._diagram_dock.view._fev_armed_mode is None
    assert win._step_session is not None
    assert not win._run_action.isEnabled()
    assert win._step_finish_action.isEnabled()


def test_next_time_also_leaves_fev(win):
    """The other step commands start a session through the same builder."""
    win._fev_view_action.setChecked(True)
    assert win._fev is not None
    win._step_next_time_action.trigger()
    assert win._fev is None
    assert win._step_session is not None


def test_the_entry_progress_bar_reports_determinate_work(win, monkeypatch):
    """A slow engine build must show a real percentage, not a frozen window.
    The dialog is created only after the short build threshold so a normal
    model does not flash a modal panel."""
    from raptor.gui.ui.fev_mixin import _FevProgress

    progress = _FevProgress(win)
    progress.report("Reading blocks", 50, 100)       # still under threshold
    assert progress._dialog is None
    monkeypatch.setattr("time.monotonic", lambda: progress._started + 1.0)
    progress.report("Reading blocks", 50, 100)
    assert progress._dialog is not None
    assert progress._dialog.value() == 28           # 1 + 54 * 0.5
    progress.report("Analysing paths", 100, 100)
    assert progress._dialog.value() == 90           # 55 + 35
    progress.close()
    assert progress._dialog is None


def test_the_canvas_reports_colouring_progress(win):
    """Preparing the view paints every visible item; a large level must be
    able to keep its progress window alive while that happens."""
    win._fev_view_action.setChecked(True)
    seen = []
    view = win._diagram_dock.view
    view.update_live_states(
        win._fev.model.blocks_by_id, model=win._fev.model,
        progress=lambda stage, done, total:
        seen.append((stage, done, total)))
    assert seen
    assert seen[-1][0] == "Colouring the diagram"
    assert seen[-1][1] == seen[-1][2]


def test_a_click_fails_a_block_and_the_canvas_follows(win):
    win._fev_view_action.setChecked(True)
    win._on_fev_phase_next()
    assert win._fev.phase_number == 2
    view = win._diagram_dock.view
    # The phase-1 Cut blocks come back hatched (induced) in phase 2.
    hatched = {b.name for b in win._fev.fev_dep_group}
    assert {"SolarP_500W", "BatteriesNiCd", "Bus_UR"} <= hatched
    win._on_fev_target_clicked(_id(win, "Thermal"), "click")
    assert win._fev.system_color.value == "Red"
    # Attitude is induced to fail by the system going Red: drawn hatched.
    assert _id(win, "Attitude") in view._block_items
    assert view._block_items[_id(win, "Attitude")]._fev_hatch
    assert not view._block_items[_id(win, "Thermal")]._fev_hatch
    assert "System Red" in win._statusbar.currentMessage()
    win._on_fev_erase_phase()
    assert win._fev.system_color.value == "Green"
    assert win._fev.phase_number == 2
    win._on_fev_erase_all()
    assert win._fev.phase_number == 1


def test_fail_and_repair_buttons_open_the_view_and_arm_the_click(win):
    win._on_fev_fail()
    assert win._fev is not None
    assert win._diagram_dock.view._fev_armed_mode == "fail"
    win._on_fev_target_clicked(_id(win, "Thermal"), "fail")
    assert win._fev.block_by_name("Thermal").op_status.value == "Repairing"
    assert win._diagram_dock.view._fev_armed_mode == "click"     # back to plain clicking
    win._on_fev_target_clicked(_id(win, "Thermal"), "repair")
    assert win._fev.block_by_name("Thermal").op_status.value == "Running"


def test_editing_the_model_leaves_the_view(win):
    win._fev_view_action.setChecked(True)
    win._invalidate_step_session()           # what any edit does
    assert win._fev is None
    assert not win._fev_view_action.isChecked()


def test_the_interactive_log_matches_the_real_one(win, tmp_path, monkeypatch):
    from raptor.gui.ui import filedialogs as fdg
    log = tmp_path / "log.txt"
    monkeypatch.setattr(fdg, "getSaveFileName", lambda *a, **k: (str(log), ""))
    win._fev_view_action.setChecked(True)
    win._on_fev_log_open()
    assert win._fev_log_write_action.isEnabled()
    win._on_fev_log_write()                                   # W1
    win._on_fev_phase_next(); win._on_fev_log_write()         # W2
    win._on_fev_target_clicked(_id(win, "Thermal"), "click"); win._on_fev_log_write()   # W3
    win._on_fev_erase_phase(); win._on_fev_log_write()        # W4
    win._on_fev_phase_next(); win._on_fev_log_write()         # W5
    win._on_fev_phase_next(); win._on_fev_log_write()         # W6
    win._on_fev_phase_prev(); win._on_fev_log_write()         # W7
    win._on_fev_erase_all(); win._on_fev_log_write()          # W8
    win._on_fev_log_close()
    real = PHASED / "legacy" / "fevlog_FevPhasing3.txt"
    assert log.read_bytes() == real.read_bytes()
    assert not win._fev_log_write_action.isEnabled()


def test_a_model_fev_cannot_start_is_reported_not_crashed(win, monkeypatch):
    from raptor.core.engine.errors import UnrunnableModel
    from raptor.core.engine.model_checks import ModelProblem
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))

    def boom(_rbd, **_kwargs):
        raise UnrunnableModel([ModelProblem("model", "nope")])
    monkeypatch.setattr("raptor.core.engine.fev.FevSession", boom)
    win._fev_view_action.setChecked(True)
    assert win._fev is None and shown
    assert not win._fev_view_action.isChecked()


def test_go_to_phase_lists_every_phase_and_goes_straight_there(win, monkeypatch):
    win._fev_view_action.setChecked(True)
    seen = {}

    def choose(labels, current):
        seen["labels"], seen["current"] = labels, current
        return 4
    monkeypatch.setattr(win, "_choose_fev_phase", choose)
    assert win._fev_goto_phase_action.isEnabled()
    win._fev_goto_phase_action.trigger()
    assert win._fev.phase_number == 4 and seen["current"] == 1
    assert len(seen["labels"]) == len(win._fev.model.phases)
    assert seen["labels"][0].startswith("001  ")
    # cancelling changes nothing; going to the phase it is already in is allowed
    monkeypatch.setattr(win, "_choose_fev_phase", lambda labels, current: None)
    win._fev_goto_phase_action.trigger()
    assert win._fev.phase_number == 4
    monkeypatch.setattr(win, "_choose_fev_phase", lambda labels, current: 1)
    win._fev_goto_phase_action.trigger()
    assert win._fev.phase_number == 1


def test_right_click_in_failure_effects_view_shows_the_originals_menu(win, monkeypatch):
    shown = []
    monkeypatch.setattr(win, "_exec_fev_menu", lambda menu, pos: shown.append(menu))
    view = win._diagram_dock.view
    # not in FEV: the ordinary canvas menu, not this one
    win._fev_view_action.setChecked(True)
    view.fev_menu_requested.emit(None)
    assert len(shown) == 1
    menu = shown[0]
    items = {a.text(): a.isEnabled() for a in menu.actions() if a.text()}
    assert list(items) == ["Clear Failures", "Reset All", "Status…", "Write to Log", "Home", "Up",
                           "Zoom to Selection", "Breakpoints"]
    # no log open, a phased model, at the top level
    assert items["Write to Log"] is False and items["Clear Failures"] is True
    assert items["Home"] is False and items["Up"] is False
    # an entry does what the ribbon's does
    win._on_fev_phase_next()
    assert win._fev.phase_number == 2
    menu.run(next(a for a in menu.actions() if a.text() == "Reset All"))
    assert win._fev.phase_number == 1


def test_the_canvas_hands_a_right_click_to_the_fev_menu_only_while_it_is_open(win, monkeypatch):
    monkeypatch.setattr(win, "_exec_fev_menu", lambda menu, pos: None)   # never a real QMenu.exec
    from PySide6.QtCore import QPointF

    class _Ev:
        accepted = False

        def position(self):
            return QPointF(10, 10)

        def accept(self):
            self.accepted = True
    view = win._diagram_dock.view
    got = []
    view.fev_menu_requested.connect(got.append)
    win._fev_view_action.setChecked(True)
    ev = _Ev()
    view._show_context_menu(ev)
    assert len(got) == 1 and ev.accepted


def test_a_click_on_a_cold_standby_block_says_why_nothing_happens(qapp, win):
    """#767: the status bar said only "Gen_A — System Green"."""
    from raptor.core.fileio.model_file import load_model_file
    win._load_into_app(load_model_file("new_docs/models/Hospital3Fixed.rbds"), None)
    win._dirty = False
    win._fev_view_action.setChecked(True)
    win._on_fev_target_clicked(_id(win, "Gen_A"), "click")
    assert "Gen_A is Standby" in win._statusbar.currentMessage()
    win._on_fev_target_clicked(_id(win, "Mains"), "click")
    assert "System Yellow" in win._statusbar.currentMessage()
