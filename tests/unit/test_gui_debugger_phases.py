"""GUI coverage for the conditional debugger phases (expressions, chips, watch, groups)."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from raptor.core.debug.breakpoints import BreakpointSpec
from raptor.core.debug.expr import compile_expression
from raptor.core.debug.model_index import DebugScope
from raptor.core.debug.refs import ElementKind
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.breakpoint_dialog import BreakpointDialog
from raptor.gui.ui.breakpoints_panel import GROUP_ROLE
from raptor.gui.ui.expression_help import ExpressionHelpDialog
from raptor.gui.ui.group_dialog import GroupDialog
from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui

MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"
HIER = "tests/golden/HierarchyExample/input.rbd"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    w._load_into_app(load_rbd(MODEL), MODEL)
    qapp.processEvents()
    w._set_exp_field("trials", 2)
    w._dirty = False
    yield w
    if w._step_continue_state is not None:
        w._discard_step_continue()
        w._wait_step_continue(10.0)
    w._run_in_progress = False
    w._dirty = False
    w._debug_dirty = False
    w.close()


def _wait(w, qapp, seconds=20.0):
    deadline = time.monotonic() + seconds
    while w._step_continue_state is not None and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert w._step_continue_state is None


def _compiled_spec(win, expr, **kw):
    idx = win._debug_index()
    c = compile_expression(expr, idx)
    return BreakpointSpec(expression=c.source, compiled=c,
                          targets=c.targets(), **kw)


def _dialog(win, **kw):
    dlg = BreakpointDialog(win, all_refs=win._all_element_refs(),
                           state_policy=win._block_state_policy(), **kw)
    win._configure_dialog(dlg)
    return dlg


def test_simple_presets_build_compiled_expressions(win):
    dlg = _dialog(win)
    assert dlg.pause_radio.isChecked() and not dlg.log_radio.isChecked()
    blk = next(r for r in win._all_element_refs()
               if r.kind is ElementKind.BLOCK and r.id == 4)
    dlg._select_ref(blk)
    dlg._refresh_states()
    dlg.name_edit.setText("Block 4 fails")
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None and spec.compiled is not None
    assert spec.expression == 'entered(block(4), Failed)'
    assert dlg.error.text() == ""
    for preset, expected in (
            ("system_colour", 'system.color == Red'),
            ("time", "time >= 100"),
            ("run", "run == 2"),
            ("capacity_lost", "")):
        d = _dialog(win)
        d.preset_combo.setCurrentIndex(d.preset_combo.findData(preset))
        expr, err = d._build_simple_expression()
        if preset == "capacity_lost":
            assert "Capacity Analysis is off" in err
        else:
            assert err == "" and expr == expected
    # New spec survives persist/reload and fires on Continue.
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._load_breakpoints_from_model()
    assert win._breakpoints_specs[0].compiled is not None
    assert win._breakpoints_specs[0].expression == 'entered(block(4), Failed)'


def test_advanced_editor_completion_options_builder_and_help(win):
    dlg = _dialog(win)
    dlg.advanced_radio.setChecked(True)
    dlg.expr_edit.setPlainText('block(4).state == "Bogus"')
    assert dlg.expr_edit.compiled is None
    assert "is not a block state" in dlg.expr_error.text()
    assert not dlg.ok_button.isEnabled()
    dlg.expr_edit.setPlainText("block(4).")
    dlg.expr_edit.setFocus()
    dlg.expr_edit.moveCursor(dlg.expr_edit.textCursor().MoveOperation.End)
    labels = [s.label for s in dlg.expr_edit._make_suggestions()]
    assert ".state" in labels and ".active" in labels
    dlg.expr_edit.show_options()
    assert dlg.expr_edit._popup_visible
    dlg.expr_edit.close_popup()
    # Builder inserts a condition at the caret/end.
    dlg.expr_edit.setPlainText("")
    dlg.builder_button.setChecked(True)
    assert dlg.builder_frame.isVisibleTo(dlg)
    b = dlg.builder_pane
    b.subject_combo.setCurrentIndex(b.subject_combo.findData(ElementKind.BLOCK))
    ti = next(i for i in range(b.target_combo.count())
              if b.target_combo.itemData(i) is not None
              and b.target_combo.itemData(i).key == ("block", 4))
    b.target_combo.setCurrentIndex(ti)
    b.field_combo.setCurrentIndex(b.field_combo.findData("state"))
    vi = b.combo_value.findData("Failed")
    if vi < 0:
        vi = next(i for i in range(b.combo_value.count())
                  if "Failed" in b.combo_value.itemText(i))
    b.combo_value.setCurrentIndex(vi)
    b._emit_condition()
    assert dlg.expr_edit.compiled is not None
    assert "block(4).state" in dlg.expr_edit.toPlainText()
    help_dlg = ExpressionHelpDialog(win)
    assert "Expression help" in help_dlg.windowTitle()
    help_dlg.search_edit.setText("entered")
    assert help_dlg.search_edit.text() == "entered"
    help_dlg.close()


def test_token_click_swaps_state_and_property(win):
    dlg = _dialog(win)
    dlg.advanced_radio.setChecked(True)
    dlg.expr_edit.setPlainText('block(4).state == "Repairing"')
    assert dlg.expr_edit.compiled is not None
    state_tok = next(t for t in dlg.expr_edit._tokens if t.kind == "state")
    dlg._exec_menu = lambda menu: next(
        a for a in menu.actions() if a.data() == "Failed")
    dlg._edit_token(state_tok)
    assert dlg.expr_edit.toPlainText() == 'block(4).state == "Failed"'
    assert dlg.expr_edit.compiled is not None
    prop_tok = next(t for t in dlg.expr_edit._tokens if t.kind == "property")
    dlg._exec_menu = lambda menu: next(
        a for a in menu.actions() if a.data() == ".name")
    dlg._edit_token(prop_tok)
    assert dlg.expr_edit.toPlainText() == 'block(4).name == "Failed"'
    assert dlg.expr_edit.compiled is not None


def test_evaluate_now_needs_a_paused_session(win):
    blk = next(r for r in win._all_element_refs()
               if r.kind is ElementKind.BLOCK and r.id == 4)
    dlg = _dialog(win, targets=[blk])
    assert not dlg.evaluate_button.isEnabled()
    dlg.advanced_radio.setChecked(True)
    dlg.expr_edit.setPlainText('block(4).state == "Running"')
    win._ensure_step_session()
    dlg2 = _dialog(win, targets=[blk])
    assert dlg2.evaluate_button.isEnabled()
    dlg2.advanced_radio.setChecked(True)
    dlg2.expr_edit.setPlainText('block(4).state == "Running"')
    dlg2._evaluate_now()
    assert "t = 0.000" in dlg2.evaluate_label.text()
    assert dlg2.evaluate_label.text().startswith(("True", "False"))


def test_chips_show_on_canvas_navigation_and_context_submenu(win, qapp):
    spec = _compiled_spec(win, 'entered(block(4), "Failed")')
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    # Breakpoint chips are shown on the Debug page only.
    win._ribbon.select_page_index(win._debug_page_index)
    qapp.processEvents()
    win._sync_breakpoints_panel()
    app = qapp
    app.processEvents()
    assert len(win._breakpoint_chip_items) == 1
    chip = win._breakpoint_chip_items[0]
    assert chip.scene() is not None and "unnamed" in chip.toolTip()
    win._show_breakpoint_refs(spec.id)
    assert win._diagram_dock.view.selected_elements()[0] == [4]
    # Clicking the chip opens the dock and selects the row.
    win._breakpoints_dock.hide()
    win._on_breakpoint_chip_clicked(spec.id)
    app.processEvents()
    assert win._breakpoints_panel.selected_id() == spec.id
    # Context submenu offers create, pause-when-changed and per-rule actions.
    from PySide6.QtWidgets import QMenu
    menu = QMenu(win)
    win._build_breakpoint_submenu(menu, "block", 4)
    texts = [a.text() for a in menu.actions()]
    assert "Breakpoint…" in texts and "Pause when this changes…" in texts
    assert any("entered(block(4)" in t for t in texts)
    # Toggle hides/shows all chips.
    win._breakpoints_panel.chips_action.setChecked(False)
    assert win._breakpoint_chip_items == []
    win._breakpoints_panel.chips_action.setChecked(True)
    assert len(win._breakpoint_chip_items) == 1
    # Switching away from Debug hides the chips; returning shows them.
    win._ribbon.select_page_index(win._model_page_index)
    app.processEvents()
    assert win._breakpoint_chip_items == []
    win._ribbon.select_page_index(win._debug_page_index)
    app.processEvents()
    assert len(win._breakpoint_chip_items) == 1


def test_scope_selector_mutes_rows_and_persists(qapp):
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    w._load_into_app(load_rbd(HIER), HIER)
    qapp.processEvents()
    idx = w._debug_index()
    hs = idx.kind_refs(ElementKind.HIER)
    sub = hs[0]
    scope = DebugScope("subtree", sub.id, sub.path, sub.name)
    inside = next(r for r in idx.kind_refs(ElementKind.BLOCK)
                  if idx.key_in_scope(r.key, scope))
    outside = next((r for r in idx.kind_refs(ElementKind.BLOCK)
                    if not idx.key_in_scope(r.key, scope)), None)
    from raptor.gui.ui.expr_builder import ref_call
    specs = [_compiled_spec(w, f'changed({ref_call(inside, idx)})', name="In")]
    if outside is not None:
        specs.append(_compiled_spec(w, f'changed({ref_call(outside, idx)})',
                                    name="Out"))
    specs.append(_compiled_spec(w, "time >= 5", name="Global"))
    w._breakpoints_specs = specs
    w._persist_breakpoints(dirty=False)
    # Use the dock controls to select Subtree and the first hierarchy.
    p = w._breakpoints_panel
    p.scope_combo.setCurrentIndex(p.scope_combo.findData("subtree"))
    ti = next(i for i in range(p.scope_target_combo.count())
              if p.scope_target_combo.itemData(i) is not None
              and p.scope_target_combo.itemData(i).id == sub.id)
    p.scope_target_combo.setCurrentIndex(ti)
    qapp.processEvents()
    assert w._breakpoints_scope.mode == "subtree"
    plan = w._breakpoint_plan()
    assert plan.is_allowed(specs[0]) and plan.is_allowed(specs[-1])
    if outside is not None:
        assert not plan.is_allowed(specs[1])
        row = next(p.tree.topLevelItem(i) for i in range(p.tree.topLevelItemCount())
                   if "Out" in p.tree.topLevelItem(i).text(1))
        assert "Outside scope" in row.text(1)
    w._load_breakpoints_from_model()
    assert w._breakpoints_scope.mode == "subtree"
    assert w._breakpoints_scope.hierarchy_id == sub.id
    w._dirty = False
    w._debug_dirty = False
    w.close()


def test_logpoint_fires_and_live_log_and_event_model_filter(win, qapp):
    spec = _compiled_spec(
        win, "time > 0", name="Trace", action="log",
        message="time={time}")
    from raptor.core.debug.breakpoints import compile_spec_log_parts
    compile_spec_log_parts(spec, win._debug_index())
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._on_step_continue(max_entries=20)
    _wait(win, qapp)
    sess = win._step_session
    assert sess is not None
    log_lines = [ln for ln in sess.logs if "\tLogpoint\t" in ln]
    assert log_lines and "time=" in log_lines[0]
    assert win._breakpoint_runtime[spec.id].logged >= 1
    # Live Log filter.
    panel = win._live_log_panel
    panel.filter_combo.setCurrentIndex(panel.filter_combo.findData("logpoints"))
    qapp.processEvents()
    assert panel.tree.topLevelItemCount() >= 1
    assert all(panel.tree.topLevelItem(i).text(1) == "Logpoint"
               for i in range(panel.tree.topLevelItemCount()))
    # Results Event Log model type filter.
    from raptor.gui.ui.event_log_model import EventLogModel
    model = EventLogModel(lambda _s: None)
    model.set_lines(sess.logs)
    model.set_type_filter("logpoints")
    assert model.rowCount() >= 1
    assert all(r[1] == "Logpoint" for r in model.visible_rows())
    model.set_type_filter("events")
    assert all(r[1] != "Logpoint" for r in model.visible_rows())


def test_watch_add_evaluates_persists_and_removes(win, qapp):
    win._ensure_step_session()
    panel = win._breakpoints_panel
    panel.watch_edit.setText("block(4).state")
    panel._add_watch()
    qapp.processEvents()
    assert win._watch_expressions == ["block(4).state"]
    assert panel._watch_values and panel._watch_values[0][1] != "N/A"
    assert panel.watch_tree.topLevelItemCount() == 1
    win._load_breakpoints_from_model()
    assert win._watch_expressions == ["block(4).state"]
    panel.watch_tree.setCurrentItem(panel.watch_tree.topLevelItem(0))
    panel._remove_watch()
    assert win._watch_expressions == []


def test_export_import_json_replace_merge_and_invalid(win, monkeypatch, tmp_path):
    s1 = _compiled_spec(win, 'block(4).state == "Failed"', name="A")
    s2 = _compiled_spec(win, 'time >= 5', name="B", action="log",
                        message="t={time}", enabled=False)
    win._breakpoints_specs = [s1, s2]
    win._watch_expressions = ["time"]
    win._breakpoint_groups = []
    path = tmp_path / "rules.json"
    assert win._export_breakpoints(str(path))
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["version"] == 2 and len(raw["breakpoints"]) == 2
    assert raw["watch"] == ["time"]
    win._breakpoints_specs = []
    win._watch_expressions = []
    assert win._apply_debug_import(raw, "replace") == 2
    assert len(win._breakpoints_specs) == 2
    assert win._watch_expressions == ["time"]
    # Merge with a colliding id creates a new id and keeps existing.
    assert win._apply_debug_import(raw, "merge") == 2
    assert len(win._breakpoints_specs) == 4
    assert len({s.id for s in win._breakpoints_specs}) == 4
    # Broken rule -> invalid row, never fatal.
    raw2 = json.loads(json.dumps(raw))
    for ref in raw2["breakpoints"][0]["refs"]:
        if ref.get("kind") == "block":
            ref["id"] = 99999
    win._apply_debug_import(raw2, "replace")
    assert win._breakpoints_specs[0].compiled is None
    assert "missing element" in win._breakpoints_specs[0].issue


def test_continue_limits_dialog_cross_one_run(win, qapp):
    from raptor.gui.ui.advance_dialog import ContinueLimitsDialog
    d = ContinueLimitsDialog(win, units="hours", current_time=0.0,
                             current_run=1, num_runs=2)
    assert d.run_next_radio.isEnabled() and not d.cross_runs()
    d.run_next_radio.setChecked(True)
    assert d.cross_runs()
    last = ContinueLimitsDialog(win, units="hours", current_time=0.0,
                                current_run=2, num_runs=2)
    assert not last.run_next_radio.isEnabled() and not last.cross_runs()
    # Cross exactly one boundary and stop at the end of run 2.
    win._breakpoints_specs = [BreakpointSpec(
        name="never", expression="time >= 0", compiled=compile_expression(
            "time >= 0", win._debug_index()), targets=())]
    win._breakpoints_active = False   # run to boundaries without stopping
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    finished = []
    win._begin_step_finish = lambda: finished.append(1)
    win._on_step_continue(cross_runs=True, cross_one=True)
    _wait(win, qapp, 30.0)
    sess = win._step_session
    assert sess is not None and sess.run_index == 1   # run 2 of 2
    assert not sess.has_next_run
    assert finished == [1]


def test_group_dialog_creates_toggles_and_removes(win, monkeypatch, qapp):
    from raptor.gui.ui import dialogs, modality
    s1 = _compiled_spec(win, 'block(4).state == "Failed"', name="A")
    s2 = _compiled_spec(win, 'time >= 5', name="B")
    win._breakpoints_specs = [s1, s2]
    win._persist_breakpoints(dirty=False)

    def fake_exec(dlg):
        for i in range(dlg.member_list.count()):
            dlg.member_list.item(i).setCheckState(Qt.CheckState.Checked)
        dlg.name_edit.setText("Both")
        dlg._accept()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modality, "exec_dialog", fake_exec)
    win._on_group_new()
    qapp.processEvents()
    assert len(win._breakpoint_groups) == 1
    gid = win._breakpoint_groups[0]["id"]
    assert s1.group_id == gid and s2.group_id == gid
    assert win._breakpoint_groups[0]["match"] == "all"
    p = win._breakpoints_panel
    assert p.tree.topLevelItem(0).data(0, GROUP_ROLE) == "group"
    win._on_group_toggle(gid, False)
    qapp.processEvents()
    assert win._breakpoint_groups[0]["enabled"] is False
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: True)
    win._on_group_remove(gid)
    assert win._breakpoint_groups == []
    assert s1.group_id == "" and s2.group_id == ""
    # The dialog itself refuses an empty membership.
    dlg = GroupDialog(win, specs=[s1], selected_ids=set(), group=None)
    dlg._accept()
    assert dlg.result_group() is None and "at least one" in dlg.error.text()


def test_validation_gate_blocks_simulate_and_debug_until_disabled(win, monkeypatch):
    from raptor.gui.ui import dialogs
    bad = BreakpointSpec(name="Bad", issue="missing element: Gone")
    win._breakpoints_specs = [bad]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    called = []
    monkeypatch.setattr(win, "_run_simulation", lambda: called.append(1))
    answers = iter([False, True])
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: next(answers))
    win._on_run()
    assert called == [] and bad.enabled is True
    win._on_run()
    assert called == [1] and bad.enabled is False
    assert win._step_continue_state is None


def test_pause_when_changes_and_drop_payload(win):
    blk = next(r for r in win._all_element_refs()
               if r.kind is ElementKind.BLOCK and r.id == 4)
    win._on_pause_when_changes_refs([blk])
    assert len(win._breakpoints_specs) == 1
    spec = win._breakpoints_specs[0]
    assert spec.expression == "changed(block(4))" and spec.compiled is not None
    # Drop requires Ctrl/Meta+Shift; payload resolves to the block ref.
    mod_ok = SimpleNamespace(modifiers=lambda: (
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
    mod_plain = SimpleNamespace(modifiers=lambda: Qt.KeyboardModifier.NoModifier)
    assert win._breakpoints_panel._has_drop_modifier(mod_ok)
    assert not win._breakpoints_panel._has_drop_modifier(mod_plain)
    captured = []
    win._open_breakpoint_dialog = lambda refs: captured.append(refs)
    win._on_debug_refs_dropped([{"kind": "block", "id": 4}])
    assert captured and captured[0][0].key == ("block", 4)
    # A duplicate creates a new id and keeps the original.
    win._on_breakpoint_duplicate(spec.id)
    assert len(win._breakpoints_specs) == 2
    assert win._breakpoints_specs[0].id != win._breakpoints_specs[1].id


def test_ref_pick_dialog_and_show_selected_ref(win, monkeypatch):
    from raptor.gui.ui.breakpoint_dialog import _RefPickDialog
    idx = win._debug_index()
    refs = idx.kind_refs(ElementKind.BLOCK)
    d = _RefPickDialog(win, "Choose block", idx, refs, refs[0].key)
    assert d.selected() is not None
    d.close()
    spec = _compiled_spec(win, 'block(4).state == "Failed"')
    win._breakpoints_specs = [spec]
    win._persist_breakpoints(dirty=False)
    monkeypatch.setattr(win, "_show_ref_on_canvas",
                        lambda ref: True)
    win._show_breakpoint_refs(spec.id)
    # Expression with two refs asks the menu which one to show.
    spec2 = _compiled_spec(win, 'block(4).state == "Failed" and time >= 0')
    win._breakpoints_specs.append(spec2)
    win._sync_breakpoints_panel()
    win._breakpoints_panel.select_breakpoint(spec2.id)
    assert win._breakpoints_panel.show_button.isEnabled()


def test_refused_simple_switch_preserves_hand_written_expression(win, qapp):
    blk = next(r for r in win._all_element_refs()
               if r.kind is ElementKind.BLOCK and r.id == 4)
    dlg = _dialog(win, targets=[blk])
    dlg.advanced_radio.setChecked(True)
    text = 'system.color == "Red" and block(4).state == "Running"'
    dlg.expr_edit.setPlainText(text)
    assert dlg.expr_edit.compiled is not None
    dlg.simple_radio.setChecked(True)
    assert dlg.expr_edit.toPlainText() == text
    assert dlg.advanced_radio.isChecked()
    assert "cannot represent" in dlg.error.text()
    assert dlg.expr_edit.compiled is not None


def test_builder_pane_is_really_visible_and_completion_keeps_focus(win, qapp):
    dlg = _dialog(win)
    dlg.show()
    dlg.advanced_radio.setChecked(True)
    dlg.builder_button.setChecked(True)
    qapp.processEvents()
    assert dlg.builder_pane.isVisibleTo(dlg)
    assert dlg.builder_frame.height() > 40
    dlg.builder_button.setChecked(False)
    # Completion inside quotes offers names and states and keeps editor focus.
    dlg.expr_edit.setFocus()
    dlg.expr_edit.setPlainText('entered(block(4), "')
    cur = dlg.expr_edit.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    dlg.expr_edit.setTextCursor(cur)
    dlg.builder_frame.setVisible(False)
    dlg.expr_edit.show_completion()
    qapp.processEvents()
    assert dlg.expr_edit._popup_visible
    labels = [s.label for s in dlg.expr_edit._popup._items]
    assert any("Failed" in s for s in labels)
    assert dlg.expr_edit.hasFocus()
    dlg.expr_edit.close_popup()
    dlg.expr_edit.setPlainText('block("')
    cur = dlg.expr_edit.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    dlg.expr_edit.setTextCursor(cur)
    names = [s.label for s in dlg.expr_edit._make_suggestions()]
    assert names and any("unnamed" in s for s in names)
    dlg.close()


def test_simple_preset_reopens_simple_and_time_units_stay_stable(win):
    win._rbd.display_unit = "days"
    dlg = _dialog(win)
    dlg.preset_combo.setCurrentIndex(dlg.preset_combo.findData("time"))
    dlg.time_spin.setValue(1.0)
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None and spec.expression == "time >= 24"
    assert spec.simple_state.get("preset") == "time"
    again = _dialog(win, spec=spec)
    assert again.simple_radio.isChecked()
    assert again.preset_combo.currentData() == "time"
    assert abs(again.time_spin.value() - 1.0) < 1e-9
    again._accept()
    spec2 = again.result_spec()
    assert spec2 is not None and spec2.expression == "time >= 24"


def test_partial_property_completion_and_property_swap_fixes_literal(win, qapp):
    dlg = _dialog(win)
    dlg.advanced_radio.setChecked(True)
    dlg.expr_edit.setPlainText("system.co")
    cur = dlg.expr_edit.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    dlg.expr_edit.setTextCursor(cur)
    assert ".color" in [s.label for s in dlg.expr_edit._make_suggestions()]
    dlg.expr_edit.setPlainText('system.color == "Red"')
    assert dlg.expr_edit.compiled is not None
    tok = next(t for t in dlg.expr_edit._tokens if t.kind == "property")
    dlg._exec_menu = lambda menu: next(
        a for a in menu.actions() if a.data() == ".mission")
    dlg._edit_token(tok)
    assert dlg.expr_edit.toPlainText() == 'system.mission == Mission'
    assert dlg.expr_edit.compiled is not None


def test_builder_insert_in_simple_mode_keeps_inserted_condition(win):
    blk = next(r for r in win._all_element_refs()
               if r.kind is ElementKind.BLOCK and r.id == 4)
    dlg = _dialog(win, targets=[blk])
    dlg._insert_condition("time >= 10")
    assert dlg.advanced_radio.isChecked()
    assert dlg.expr_edit.toPlainText() == "time >= 10"
    assert dlg.expr_edit.compiled is not None


def test_internal_hierarchy_link_endpoints_compile_and_navigate(qapp):
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    path = "tests/golden/FevPhasing3/input.rbd"
    w._load_into_app(load_rbd(path), path)
    qapp.processEvents()
    idx = w._debug_index()
    from raptor.gui.ui.expr_builder import ref_call
    seen = 0
    for info in idx.links.values():
        ref = info.ref
        ends = (info.from_key, info.to_key)
        if not any(k[0] == "node" and idx.node_types.get(k[1]) in (4, 5)
                   for k in ends):
            continue
        expr = "changed(" + ref_call(ref, idx) + ")"
        c = compile_expression(expr, idx)
        assert c is not None
        seen += 1
        if info.parent_id:
            ok = w._show_ref_on_canvas(ref)
            assert ok, ref.label()
            break
    assert seen >= 1
    w._dirty = False
    w._debug_dirty = False
    w.close()


def test_watch_values_refresh_after_step_and_cross_one_stops_without_jump(win, qapp):
    win._ensure_step_session()
    panel = win._breakpoints_panel
    panel.watch_edit.setText("time")
    panel._add_watch()
    qapp.processEvents()
    assert panel.watch_tree.topLevelItem(0).text(1) == "0"
    win._on_step()
    qapp.processEvents()
    val = float(panel.watch_tree.topLevelItem(0).text(1))
    assert val > 0
    # Cross one boundary with three runs stops at the end of run 2.
    win._load_into_app(load_rbd(MODEL), MODEL)
    win._set_exp_field("trials", 3)
    win._breakpoints_specs = []
    win._breakpoints_active = False
    win._step_session = None
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    finished = []
    win._begin_step_finish = lambda: finished.append(1)
    win._on_step_continue(cross_runs=True, cross_one=True)
    _wait(win, qapp, 30.0)
    sess = win._step_session
    assert sess is not None and sess.run_index == 1
    assert sess.has_next_run
    assert finished == []


def test_malformed_import_keeps_existing_debug_set(win):
    s1 = _compiled_spec(win, 'block(4).state == "Failed"', name="Keep")
    win._breakpoints_specs = [s1]
    win._watch_expressions = ["time"]
    assert win._apply_debug_import({"breakpoints": "oops"}, "replace") == 0
    assert win._breakpoints_specs == [s1]
    assert win._watch_expressions == ["time"]


def test_simple_presets_reject_impossible_targets(win):
    idx = win._debug_index()
    refs = win._all_element_refs()
    policy = win._block_state_policy()

    def configured(**kw):
        d = BreakpointDialog(win, targets=[], all_refs=refs,
                             state_policy=policy)
        d.configure(index=idx, capacity_analysis=idx.capacity_analysis,
                    context_provider=kw.pop("context_provider", None),
                    paused_text=kw.pop("paused_text", ""),
                    units="hours", display_unit=None,
                    show_ref_callback=None)
        return d

    # Time target must be later than the current time and within a
    # time-terminated run.
    d = configured()
    d.configure(index=idx, capacity_analysis=idx.capacity_analysis,
                context_provider=None, paused_text="", units="hours",
                display_unit=None, show_ref_callback=None,
                current_time=50.0, current_run=1, num_runs=3)
    d.preset_combo.setCurrentIndex(d.preset_combo.findData("time"))
    d.time_spin.setValue(50.0)
    d._accept()
    assert d.result_spec() is None and "later than the current time" in d.error.text()
    d.configure(index=idx, capacity_analysis=idx.capacity_analysis,
                context_provider=None, paused_text="", units="hours",
                display_unit=None, show_ref_callback=None,
                current_time=0.0, current_run=1, num_runs=3)
    assert idx.run_length > 0
    d.time_spin.setValue(idx.run_length + 1.0)
    d._accept()
    assert d.result_spec() is None and "beyond the run end" in d.error.text()

    # Run starts: later than current, no later than configured count, and
    # no next start on the last run.
    d = configured()
    d.configure(index=idx, capacity_analysis=idx.capacity_analysis,
                context_provider=None, paused_text="", units="hours",
                display_unit=None, show_ref_callback=None,
                current_time=0.0, current_run=2, num_runs=3)
    d.preset_combo.setCurrentIndex(d.preset_combo.findData("run"))
    d.run_spin.setValue(2)
    d._accept()
    assert d.result_spec() is None and "later than the current run" in d.error.text()
    d.configure(index=idx, capacity_analysis=idx.capacity_analysis,
                context_provider=None, paused_text="", units="hours",
                display_unit=None, show_ref_callback=None,
                current_time=0.0, current_run=3, num_runs=3)
    d.run_spin.setValue(3)
    d._accept()
    assert d.result_spec() is None and "no next run start" in d.error.text()

    # Already true at the paused position: target state matches right now.
    from raptor.core.debug.refs import StateValue
    ctx = SimpleNamespace(
        element_state=lambda _ref: StateValue("Repairing", ElementKind.BLOCK))
    d = configured()
    blk = next(r for r in refs
               if r.kind is ElementKind.BLOCK and r.id == 4)
    d.configure(index=idx, capacity_analysis=idx.capacity_analysis,
                context_provider=lambda: ctx, paused_text="t = 1.000, run 1",
                units="hours", display_unit=None, show_ref_callback=None,
                current_time=0.0, current_run=1, num_runs=2)
    d.preset_combo.setCurrentIndex(d.preset_combo.findData("element"))
    d._select_ref(blk)
    d._refresh_states()
    d.select_states(("Failed",))
    d._accept()
    assert d.result_spec() is None and "already true at the paused" in d.error.text()


def test_switch_advanced_to_simple_confirms_replacement(win, monkeypatch):
    from raptor.gui.ui import dialogs
    refs = win._all_element_refs()
    dlg = _dialog(win)
    dlg.advanced_radio.setChecked(True)
    dlg.expr_edit.setPlainText('system.color == "Red"')
    assert dlg.expr_edit.compiled is not None
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: False)
    dlg.simple_radio.setChecked(True)
    assert dlg.advanced_radio.isChecked()
    assert dlg.expr_edit.toPlainText() == 'system.color == "Red"'
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: True)
    dlg.simple_radio.setChecked(True)
    assert dlg.simple_radio.isChecked()
    assert dlg.preset_combo.currentData() == "system_colour"
    assert dlg.system_colour_combo.currentData() == "Red"
    _ = refs


def test_help_opens_the_dialogs_page_and_the_editors_help_the_expressions(
        win, monkeypatch):
    """The "?" is about the dialog, as in every other dialog; help on the
    expression language is on the editor."""
    from raptor.gui.ui import context_help, expression_help
    from raptor.gui.ui.dialog_help import HelpButton
    seen, opened = [], []
    monkeypatch.setattr(expression_help, "show_expression_help",
                        lambda parent, **kw: seen.append(parent))
    monkeypatch.setattr(win, "_open_doc",
                        lambda name, anchor=None: opened.append((name, anchor)))
    dlg = _dialog(win)
    dlg.findChild(HelpButton).click()
    assert opened == [context_help.DIALOG_TITLES["New breakpoint"]]
    assert seen == []
    dlg.expr_edit.help_requested.emit()
    dlg.help_button.click()
    assert seen == [dlg, dlg]


def test_live_log_search_filter_focus_and_finished_append(qapp):
    from raptor.gui.ui.live_log_panel import LiveLogPanel
    panel = LiveLogPanel()
    lines = [
        "1.000000\tBlock\tPump\tRunning\t",
        "2.000000\tLogpoint\tTrace\tLogpoint\tPump failed message",
        "3.000000\tSystem\tSystem\tRed\tState change Red",
    ]
    panel.update_session([], lines, 1, 3.0)
    panel.filter_combo.setCurrentIndex(panel.filter_combo.findData("logpoints"))
    qapp.processEvents()
    assert panel.tree.topLevelItemCount() == 1
    assert panel.focus_event(1)
    assert panel.tree.currentItem().text(1) == "Logpoint"
    panel.search_edit.setText("nomatch")
    qapp.processEvents()
    assert panel.tree.topLevelItemCount() == 0
    assert not panel.focus_event(1)
    panel.search_edit.setText("failed")
    qapp.processEvents()
    assert panel.tree.topLevelItemCount() == 1 and panel.focus_event(1)
    # A finished run appended while filtered only adds matching rows.
    panel2 = LiveLogPanel()
    panel2._runs = [lines]
    panel2._shown = 0
    panel2._fed = 1
    panel2.filter_combo.setCurrentIndex(
        panel2.filter_combo.findData("logpoints"))
    panel2._show_run(0)
    panel2._fed = 1
    panel2.tree.clear()
    panel2._filter_rows = []
    panel2._append_finished_rows(0)
    assert panel2.tree.topLevelItemCount() >= 1
    assert all(panel2.tree.topLevelItem(i).text(1) == "Logpoint"
               for i in range(panel2.tree.topLevelItemCount()))


def test_watch_empty_add_explains_what_to_enter(win):
    panel = win._breakpoints_panel
    panel.watch_edit.clear()
    before = list(win._watch_expressions)
    panel._add_watch()
    assert list(win._watch_expressions) == before
    assert "Enter an expression" in panel.watch_note.text()


def test_advanced_impossible_state_and_internal_id_warning(win):
    idx = win._debug_index()
    policy = dict(win._block_state_policy())
    policy[("block", 4)] = frozenset({"PM", "PMhold"})
    dlg = BreakpointDialog(win, all_refs=win._all_element_refs(),
                           state_policy=policy)
    dlg.configure(index=idx, capacity_analysis=idx.capacity_analysis)
    dlg.advanced_radio.setChecked(True)
    dlg.expr_edit.setPlainText('block(4).state == "PM"')
    assert "cannot occur" in dlg.expr_error.text()
    assert not dlg.ok_button.isEnabled()
    dlg._accept()
    assert dlg.result_spec() is None
    dlg.expr_edit.setPlainText('block(4).state == "Running"')
    assert "Internal element id" in dlg.expr_warning.text()
    assert dlg.ok_button.isEnabled()
    dlg.close()


def test_validation_gate_keeps_valid_rule_counters(win, monkeypatch):
    from raptor.gui.ui import dialogs
    from raptor.core.debug.breakpoints import BreakpointRuntime
    good = _compiled_spec(win, "time >= 5", name="Good")
    bad = BreakpointSpec(name="Bad", issue="missing element: Gone")
    rt = BreakpointRuntime(matched=3, paused=2, logged=1, last_true=True)
    win._breakpoints_specs = [good, bad]
    win._breakpoints_active = True
    win._breakpoint_runtime = {good.id: rt, bad.id: BreakpointRuntime()}
    win._persist_breakpoints(dirty=False)
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: True)
    assert win._debug_validation_gate("debug run")
    assert bad.enabled is False
    assert win._breakpoint_runtime.get(good.id) is rt
    assert win._breakpoint_runtime[good.id].paused == 2
    assert win._breakpoint_runtime[good.id].matched == 3


def test_second_continue_resumes_next_run_without_reseeding_edges(win, qapp):
    spec = _compiled_spec(win, "run == 2", name="Run 2 starts")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._on_step_continue()
    _wait(win, qapp, 30.0)
    sess = win._step_session
    assert sess is not None and sess.run_index == 0
    assert "end of run 1" in win._breakpoints_panel.stop_note.text()
    win._on_step_continue()
    _wait(win, qapp, 30.0)
    assert sess.run_index == 1
    assert "paused — run 2 starts" in win.step_status_text().lower()
    assert win._breakpoint_runtime[spec.id].paused == 1
    assert win._breakpoint_runtime[spec.id].matched == 1


def test_renamed_block_breakpoint_refreshes_display_not_retarget(win):
    row = next(r for r in win._rbd.sections["BLOCK_DATA"].rows
               if str(r.get("ID")) == "4")
    old = row.get("blockName")
    row["blockName"] = "PumpOriginal"
    win._debug_index(refresh=True)
    by_name = _compiled_spec(win, 'block("PumpOriginal").state == "Failed"')
    by_id = _compiled_spec(win, 'block(4).state == "Failed"')
    win._breakpoints_specs = [by_name, by_id]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    row["blockName"] = "PumpRenamed"
    try:
        win._load_breakpoints_from_model()
        loaded, loaded_id = win._breakpoints_specs
        assert loaded.compiled is not None and loaded.issue == ""
        # The stale name is rendered from the stored tree...
        assert "PumpRenamed" in loaded.expression
        assert loaded.targets and loaded.targets[0].name == "PumpRenamed"
        # ...while text that still means the same element is kept (#632).
        assert loaded_id.expression == 'block(4).state == "Failed"'
        assert loaded_id.targets[0].name == "PumpRenamed"
    finally:
        row["blockName"] = old


def test_group_dialog_rejects_reversed_run_scope(win):
    s1 = _compiled_spec(win, 'time >= 5', name="A")
    dlg = GroupDialog(win, specs=[s1], selected_ids={s1.id}, group=None)
    dlg.member_list.item(0).setCheckState(Qt.CheckState.Checked)
    dlg.runs_combo.setCurrentIndex(dlg.runs_combo.findData("range"))
    dlg.run_from_spin.setValue(3)
    dlg.run_to_spin.setValue(1)
    dlg._accept()
    assert dlg.result_group() is None
    assert "after its end" in dlg.error.text()


def test_live_log_logpoint_row_click_is_not_an_element_error(win, qapp):
    spec = _compiled_spec(win, "time >= 0", name="Trace", action="log",
                          message="hello")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._on_step_continue(max_entries=10)
    _wait(win, qapp, 20.0)
    panel = win._live_log_panel
    panel.filter_combo.setCurrentIndex(
        panel.filter_combo.findData("logpoints"))
    qapp.processEvents()
    if panel.tree.topLevelItemCount():
        panel.tree.setCurrentItem(panel.tree.topLevelItem(0))
        win._on_live_log_row_clicked()
        msg = win._statusbar.currentMessage()
        assert "no canvas element named" not in msg


def test_selected_refs_api_includes_links(win, qapp):
    view = win._diagram_dock.view
    view._scene.clearSelection()
    links = list(getattr(view, "_links", []) or [])
    assert links
    links[0].setSelected(True)
    refs = view.selected_refs()
    assert any(r.kind is ElementKind.LINK for r in refs)
    # A block selection is also returned as a structural ref.
    view._scene.clearSelection()
    blk = next(r for r in win._all_element_refs()
               if r.kind is ElementKind.BLOCK and r.id == 4)
    assert view.locate_id("block", 4)
    refs2 = view.selected_refs()
    assert any(r.key == blk.key for r in refs2)


def test_invalid_stored_expression_edit_does_not_silently_rebind(win):
    spec = BreakpointSpec(
        name="Bad link", source_mode="advanced", expression="time >= 0",
        compiled=None, issue="link changed or is gone: A → B (#1)",
        stored_ast={"node": "name", "name": "time"}, stored_refs=[])
    dlg = _dialog(win, spec=spec)
    dlg.advanced_radio.setChecked(True)
    dlg.expr_edit.setPlainText("time >= 0")
    dlg._accept()
    assert dlg.result_spec() is None
    assert "saved reference is still invalid" in dlg.error.text()
    dlg.close()


def test_builder_phase_subject_has_fields_and_mixed_selection_changes(win):
    dlg = _dialog(win)
    dlg.advanced_radio.setChecked(True)
    b = dlg.builder_pane
    b.set_context(win._debug_index(), False)
    b.subject_combo.setCurrentIndex(b.subject_combo.findData("phase"))
    assert b.field_combo.count() > 0
    dlg.close()
    idx = win._debug_index()
    blk = next(r for r in win._all_element_refs()
               if r.kind is ElementKind.BLOCK and r.id == 4)
    node = next(r for r in idx.kind_refs(ElementKind.NODE)
                if r.key in idx.visible_keys)
    d2 = _dialog(win, targets=[blk, node])
    d2._sync_mode()
    assert d2.mode_combo.currentData() == "any_changes"
    d2._accept()
    spec = d2.result_spec()
    assert spec is not None and spec.compiled is not None
    assert spec.expression.startswith("changed_any([")
    d2.close()


def test_completion_tab_accepts_only_with_popup_open(win):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtCore import Qt as _Qt
    dlg = _dialog(win)
    dlg.advanced_radio.setChecked(True)
    dlg.expr_edit.setFocus()
    dlg.expr_edit.setPlainText("sys")
    cur = dlg.expr_edit.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    dlg.expr_edit.setTextCursor(cur)
    dlg.expr_edit.show_completion()
    assert dlg.expr_edit._popup_visible
    ev = QKeyEvent(QEvent.Type.KeyPress, _Qt.Key.Key_Tab,
                   _Qt.KeyboardModifier.NoModifier)
    dlg.expr_edit.keyPressEvent(ev)
    assert not dlg.expr_edit._popup_visible
    assert dlg.expr_edit.toPlainText() != "sys"
    # Tab with no popup moves focus normally and does not insert text.
    text = dlg.expr_edit.toPlainText()
    dlg.expr_edit.keyPressEvent(QKeyEvent(
        QEvent.Type.KeyPress, _Qt.Key.Key_Tab,
        _Qt.KeyboardModifier.NoModifier))
    assert dlg.expr_edit.toPlainText() == text
    dlg.close()
