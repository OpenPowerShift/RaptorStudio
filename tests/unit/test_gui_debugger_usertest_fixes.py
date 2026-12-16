"""Regression tests from the beginner and advanced debugger user passes."""
from __future__ import annotations

import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from raptor.core.debug.breakpoints import (
    BreakpointPlan, BreakpointRuntime, BreakpointSpec,
)
from raptor.core.debug.expr import compile_expression
from raptor.core.debug.model_index import DebugScope
from raptor.core.debug.refs import ElementKind
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui import dialogs
from raptor.gui.ui.breakpoint_dialog import BreakpointDialog
from raptor.gui.ui.expr_builder import ExpressionBuilderPane
from raptor.gui.ui.expr_editor import ExpressionEdit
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
    w._debug_dirty = False
    yield w
    if w._step_continue_state is not None:
        w._discard_step_continue()
        w._wait_step_continue(10.0)
    w._run_in_progress = False
    w._dirty = False
    w._debug_dirty = False
    w.close()


def _dlg(win, **kw):
    d = BreakpointDialog(
        win, all_refs=win._all_element_refs(),
        state_policy=win._block_state_policy(), **kw)
    win._configure_dialog(d)
    d.show()
    QApplication.processEvents()
    return d


def _compiled(win, expr, **kw):
    idx = win._debug_index()
    compiled = compile_expression(
        expr, idx, capacity_analysis=idx.capacity_analysis)
    return BreakpointSpec(expression=compiled.source,
                          compiled=compiled,
                          targets=compiled.targets(), **kw)


def _wait(win, qapp, seconds=20.0):
    deadline = time.monotonic() + seconds
    while win._step_continue_state is not None and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert win._step_continue_state is None


def test_simple_breakpoints_reopen_in_simple_without_prompt(win, monkeypatch, qapp):
    asked = []
    monkeypatch.setattr(
        dialogs, "question_box",
        lambda *a, **k: (asked.append(a[1]), False)[1])
    refs = win._all_element_refs()
    ref4 = next(r for r in refs
                if r.kind is ElementKind.BLOCK and r.id == 4)
    d = _dlg(win)
    d._select_ref(ref4)
    d._refresh_states()
    d.name_edit.setText("SingleSimple")
    d._accept()
    single = d.result_spec()
    assert single is not None and single.source_mode == "simple"
    d.close()
    d2 = _dlg(win, spec=single, targets=list(single.targets))
    assert d2.simple_radio.isChecked() and not d2.advanced_radio.isChecked()
    assert asked == [] and d2.error.text() == ""
    d2.close()
    ref3 = next(r for r in refs
                if r.kind is ElementKind.BLOCK and r.id == 3)
    dm = _dlg(win, targets=[ref3, ref4])
    dm.mode_combo.setCurrentIndex(dm.mode_combo.findData("any_enters"))
    dm._refresh_states()
    dm.select_states(("Failed",))
    dm._refresh_states()
    dm.name_edit.setText("MultiSimple")
    dm._accept()
    multi = dm.result_spec()
    assert multi is not None and multi.simple_state["mode"] == "any_enters"
    dm.close()
    d3 = _dlg(win, spec=multi, targets=list(multi.targets))
    assert d3.simple_radio.isChecked() and not d3.advanced_radio.isChecked()
    assert d3.preset_combo.currentData() == "element"
    assert asked == []
    d3.close()


def test_completion_suffixes_mission_duplicates_and_impossible_states(win, qapp):
    idx = win._debug_index()
    ed = ExpressionEdit()
    ed.set_context(idx)
    # A plain comparison gets a closing quote, never a spurious ')'.
    ed.setPlainText('block(4).state == "')
    cur = ed.textCursor()
    cur.setPosition(len(ed.toPlainText()))
    ed.setTextCursor(cur)
    sug = ed._make_suggestions()
    assert sug and all(not s.insert.endswith(")") for s in sug)
    ed._insert_suggestion(sug[0])
    assert ed.compiled is not None
    # system.mission is a known state family.
    ed.setPlainText('system.mission == "')
    cur = ed.textCursor()
    cur.setPosition(len(ed.toPlainText()))
    ed.setTextCursor(cur)
    assert [s.label for s in ed._make_suggestions()] == ["Mission", "NonMission"]
    # entered(...) still closes the call.
    ed.setPlainText('entered(block(4), "')
    cur = ed.textCursor()
    cur.setPosition(len(ed.toPlainText()))
    ed.setTextCursor(cur)
    assert ed._make_suggestions()[0].insert.endswith('")')
    # Duplicate labels use the id form instead of an ambiguous quoted name.
    ed.setPlainText('block("')
    cur = ed.textCursor()
    cur.setPosition(len(ed.toPlainText()))
    ed.setTextCursor(cur)
    dups = [s for s in ed._make_suggestions() if "unnamed" in s.label]
    assert dups and dups[0].insert == "block(3)"
    # Existing closing parenthesis is not doubled.
    ed.setPlainText("block()")
    cur = ed.textCursor()
    cur.setPosition(6)
    ed.setTextCursor(cur)
    arg = ed._make_suggestions()[0]
    assert not arg.insert.endswith(")")
    ed._insert_suggestion(arg)
    assert ed.toPlainText().endswith(")") and not ed.toPlainText().endswith("))")
    # Impossible states are filtered through the dialog's state policy.
    d = _dlg(win)
    d.advanced_radio.setChecked(True)
    d.expr_edit.setPlainText('block(4).state == "')
    cur = d.expr_edit.textCursor()
    cur.setPosition(len(d.expr_edit.toPlainText()))
    d.expr_edit.setTextCursor(cur)
    inserts = [s.insert for s in d.expr_edit._make_suggestions()]
    assert not any("PM" in text for text in inserts)
    d.close()


def test_tab_accepts_popup_and_reversed_literal_becomes_valid(win, qapp):
    d = _dlg(win)
    d.advanced_radio.setChecked(True)
    ed = d.expr_edit
    ed.setPlainText('block(4).state == "')
    cur = ed.textCursor()
    cur.setPosition(len(ed.toPlainText()))
    ed.setTextCursor(cur)
    ed.show()
    ed.setFocus()
    qapp.processEvents()
    ed.show_completion()
    qapp.processEvents()
    assert ed._popup_visible
    QTest.keyClick(ed, Qt.Key.Key_Tab)
    qapp.processEvents()
    assert ed.toPlainText() == 'block(4).state == "Running"'
    assert not ed._popup_visible
    # Reversed comparison: swapping .color -> .mission fixes the literal.
    ed.setPlainText('"Red" == system.color')
    ed.validate()
    prop = next(t for t in ed._tokens if t.kind == "property")
    orig = d._exec_menu

    def pick_mission(menu):
        return next(a for a in menu.actions() if a.data() == ".mission")
    d._exec_menu = pick_mission
    d._edit_token(prop)
    d._exec_menu = orig
    assert ed.toPlainText() == '"Mission" == system.mission'
    assert ed.compiled is not None
    d.close()


def test_validation_gate_disables_all_members_of_bad_group(win, monkeypatch, qapp):
    s1 = _compiled(win, 'block(4).state == "Failed"', name="M1")
    s2 = _compiled(win, "time >= 5", name="M2")
    gid = "g1"
    s1.group_id = gid
    s2.group_id = gid
    win._breakpoints_specs = [s1, s2]
    win._breakpoint_groups = [{"id": gid, "name": "G", "run_to": 5}]
    win._persist_breakpoints(dirty=False)
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: True)
    assert win._debug_validation_gate("debug run")
    assert not s1.enabled and not s2.enabled
    assert win._debug_rule_problems() == []


def test_merge_import_remaps_colliding_group_id(win, qapp):
    existing = _compiled(win, "time >= 1", name="Existing")
    existing.group_id = "g-collide"
    win._breakpoints_specs = [existing]
    win._breakpoint_groups = [{
        "id": "g-collide", "name": "ExistingGroup", "match": "all",
        "ignore_first": 0}]
    raw = {
        "version": 2,
        "active": True,
        "breakpoints": [{
            "id": "imported", "name": "ImportedB",
            "expression": "time >= 2", "source_mode": "advanced",
            "action": "pause", "fire_on": "rising_edge",
            "timing": "entry", "ignore_first": 0, "every_n": 1,
            "run_from": None, "run_to": None, "enabled": True,
            "refs": [], "group_id": "g-collide",
        }],
        "groups": [{
            "id": "g-collide", "name": "ImportedGroup", "match": "any",
            "ignore_first": 4}],
        "watch": [], "scope": {"mode": "all"},
    }
    win._breakpoints_panel.show_stop("stale stop", matched_ids={existing.id})
    assert win._apply_debug_import(raw, "merge") == 1
    assert win._breakpoints_panel.stop_note.text() == ""
    imported = next(s for s in win._breakpoints_specs
                    if s.name == "ImportedB")
    assert imported.group_id != "g-collide"
    group = next(g for g in win._breakpoint_groups
                 if g.get("id") == imported.group_id)
    assert group["name"] == "ImportedGroup" and group["match"] == "any"
    original = next(g for g in win._breakpoint_groups
                    if g.get("id") == "g-collide")
    assert original["name"] == "ExistingGroup" and original["match"] == "all"


def test_logpoint_only_continue_to_run_end_shows_live_log(win, qapp):
    from raptor.core.debug.breakpoints import compile_spec_log_parts
    idx = win._debug_index()
    c = compile_expression("time >= 0", idx,
                           capacity_analysis=idx.capacity_analysis)
    spec = BreakpointSpec(expression=c.source, compiled=c,
                          targets=c.targets(), name="LP", action="log",
                          message="t={time}")
    compile_spec_log_parts(spec, idx, capacity_analysis=idx.capacity_analysis)
    win._breakpoints_specs = [spec]
    win._persist_breakpoints(dirty=False)
    assert not win._live_log_dock.isVisible()
    win._on_step_continue()
    _wait(win, qapp, 30.0)
    assert win._step_continue_at_run_end
    assert win._live_log_dock.isVisible()
    assert win._live_log_panel.tree.topLevelItemCount() > 0


def test_jump_clears_stale_stop_banner(win, qapp):
    spec = _compiled(win, "time >= 0", name="PauseFirst")
    win._breakpoints_specs = [spec]
    win._persist_breakpoints(dirty=False)
    win._ensure_step_session()
    win._seed_breakpoint_runtime(win._breakpoint_plan(), win._step_session)
    panel = win._breakpoints_panel
    panel.show_stop("old stop report", matched_ids={spec.id})
    assert panel.stop_note.text() == "old stop report"
    win._on_step_jump()
    qapp.processEvents()
    assert panel.stop_note.text() != "old stop report"


def test_outside_scope_keeps_muted_foreground_and_row_height(win, qapp):
    w = win
    w._load_into_app(load_rbd(HIER), HIER)
    qapp.processEvents()
    idx = w._debug_index()
    hs = idx.kind_refs(ElementKind.HIER)
    sub = hs[0]
    scope = DebugScope("subtree", sub.id, sub.path, sub.name)
    outside = next((r for r in idx.kind_refs(ElementKind.BLOCK)
                    if not idx.key_in_scope(r.key, scope)), None)
    assert outside is not None
    c = compile_expression(
        f"changed(block({outside.id}))", idx,
        capacity_analysis=idx.capacity_analysis)
    inside = _compiled(w, "time >= 5", name="Global")
    spec_out = BreakpointSpec(
        expression=c.source, compiled=c, targets=c.targets(), name="Out")
    w._breakpoints_specs = [spec_out, inside]
    w._breakpoints_scope = scope
    w._persist_breakpoints(dirty=False)
    w._sync_breakpoints_panel()
    qapp.processEvents()
    panel = w._breakpoints_panel
    row = next(panel.tree.topLevelItem(i)
               for i in range(panel.tree.topLevelItemCount())
               if "Out" in panel.tree.topLevelItem(i).text(1))
    assert "Outside scope" in row.text(1)
    panel.show_stop("paused", matched_ids={inside.id})
    qapp.processEvents()
    fg = row.foreground(1)
    assert fg.style() != Qt.BrushStyle.NoBrush
    assert "outside" in row.toolTip(1).lower()
    assert panel.tree.visualItemRect(row).height() >= 36


def test_dock_columns_and_stop_note_fit(win, qapp):
    panel = win._breakpoints_panel
    spec = _compiled(win, 'block(4).state == "Running"', name="Long")
    win._breakpoints_specs = [spec]
    panel.set_state([spec], {}, active=True, read_only=False,
                    scope=DebugScope(), index=win._debug_index(),
                    in_scope={spec.id: True})
    from PySide6.QtGui import QFontMetrics
    header = panel.tree.header()
    metrics = QFontMetrics(header.font())
    for column in (0, 2):
        label = panel.tree.headerItem().text(column)
        assert panel.tree.columnWidth(column) >= (
            metrics.horizontalAdvance(label) + 12), label
    assert header.height() >= metrics.height()
    panel.show_stop("A long stop report " * 12, matched_ids={spec.id})
    qapp.processEvents()
    assert panel.stop_note.minimumHeight() > 0
    panel.clear_stop()
    qapp.processEvents()
    assert panel.stop_note.minimumHeight() == 0


def test_builder_defaults_feedback_states_and_mode_hint(win, qapp):
    refs = win._all_element_refs()
    blk = next(r for r in refs
               if r.kind is ElementKind.BLOCK and r.id == 4)
    node = next(r for r in refs if r.kind is ElementKind.NODE)
    b = ExpressionBuilderPane()
    b.set_context(win._debug_index(), False)
    for key in ("run", "runs"):
        b.subject_combo.setCurrentIndex(b.subject_combo.findData(key))
        b.number_edit.setText("0")
        b._refresh_value()
        assert b.number_edit.text() == "1"
    b.subject_combo.setCurrentIndex(b.subject_combo.findData(ElementKind.BLOCK))
    b.target_combo.setCurrentIndex(0)
    b.field_combo.setCurrentIndex(b.field_combo.findData("state"))
    failed = b.combo_value.findData("Failed")
    assert failed >= 0
    assert b.combo_value.itemText(failed) == "Failed (any failure)"
    # An empty resource subject explains why insertion is disabled.
    b.subject_combo.setCurrentIndex(
        b.subject_combo.findData(ElementKind.RESOURCE))
    b.target_combo.clear()
    b._refresh_fields()
    assert not b.insert_field_button.isEnabled()
    assert b.note.isVisibleTo(b) and "resource pool" in b.note.text().lower()
    # Level wording on the state hint; mixed kinds disable invalid modes.
    d = _dlg(win)
    d._select_ref(blk)
    d._refresh_states()
    rising = d.state_hint.text()
    d.fire_combo.setCurrentIndex(d.fire_combo.findData("level"))
    qapp.processEvents()
    assert d.state_hint.text() != rising
    assert "entry" in d.state_hint.text().lower()
    d.close()
    d2 = _dlg(win, targets=[blk, node])
    model = d2.mode_combo.model()
    enabled = [d2.mode_combo.itemData(i) for i in range(d2.mode_combo.count())
               if model.item(i).isEnabled()]
    assert enabled == ["any_changes"]
    d2.close()


def test_group_edit_preserves_counters_and_names_group_in_stop(win, monkeypatch,
                                                              qapp):
    s1 = _compiled(win, 'block(4).state == "Failed"', name="A")
    s2 = _compiled(win, "time >= 5", name="B")
    win._breakpoints_specs = [s1, s2]
    win._breakpoint_groups = [{"id": "g1", "name": "Old", "match": "all"}]
    s1.group_id = s2.group_id = "g1"
    win._breakpoint_runtime = {
        "g1": BreakpointRuntime(matched=7, paused=3),
        s1.id: BreakpointRuntime(matched=4),
    }
    win._persist_breakpoints(dirty=False)

    from raptor.gui.ui import modality
    def fake_exec(dlg):
        dlg.name_edit.setText("Power fault")
        dlg._accept()
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(modality, "exec_dialog", fake_exec)
    win._on_group_edit("g1")
    assert win._breakpoint_groups[0]["name"] == "Power fault"
    assert win._breakpoint_runtime["g1"].matched == 7
    assert win._breakpoint_runtime["g1"].paused == 3
    # Dock member rows carry a visible group marker.
    panel = win._breakpoints_panel
    member_rows = [panel.tree.topLevelItem(i).text(1)
                   for i in range(panel.tree.topLevelItemCount())
                   if panel.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
                   not in (None, "g1")]
    assert member_rows and any(r.startswith("↳ ") for r in member_rows)
    # A group hit reports the group's name.
    plan = BreakpointPlan.from_specs(
        win._breakpoints_specs, groups=win._breakpoint_groups)
    group = plan.groups[0]
    hit_obj = plan._group_hit(group, BreakpointRuntime(matched=1, paused=1))
    assert "Power fault" in win._hit_detail(hit_obj)
    # Group dialog shows "to" only for ranges and clears errors on edits.
    g = GroupDialog(win, specs=[], selected_ids=set(), group=None)
    g._accept()
    assert g.error.text()
    g.runs_combo.setCurrentIndex(g.runs_combo.findData("range"))
    assert g.run_to_label.isVisibleTo(g)
    assert g.error.text() == ""


def test_logpoint_message_live_validation_and_watch_edit(win, qapp):
    refs = win._all_element_refs()
    blk = next(r for r in refs
               if r.kind is ElementKind.BLOCK and r.id == 4)
    d = _dlg(win)
    d._select_ref(blk)
    d._refresh_states()
    d.log_radio.setChecked(True)
    d.message_edit.setText("bad {time")
    qapp.processEvents()
    assert "unclosed" in d.message_error.text()
    assert d.message_error.isVisibleTo(d)
    assert not d.ok_button.isEnabled()
    d.message_edit.setText("ok {time}")
    qapp.processEvents()
    assert d.message_error.text() == ""
    assert d.ok_button.isEnabled()
    d.close()
    panel = win._breakpoints_panel
    panel._watch = ["time"]
    panel._render_watch()
    panel.watch_edit.setText("time")
    panel._add_watch()
    assert "already" in panel.watch_note.text()
    item = panel.watch_tree.topLevelItem(0)
    item.setText(0, "run")
    qapp.processEvents()
    assert win._watch_expressions == ["run"]


def test_results_logpoint_click_and_phase_insert_reference(win, monkeypatch,
                                                           qapp):
    spec = _compiled(win, "time >= 5", name="LPX", action="log",
                     message="t={time}")
    win._breakpoints_specs = [spec]
    win._persist_breakpoints(dirty=False)
    win._on_result_element_clicked("logpoint", "LPX")
    assert win._breakpoints_panel.selected_id() == spec.id
    # Insert reference includes phases and inserts the phase comparison.
    from raptor.gui.ui import breakpoint_dialog as bd
    win._load_into_app(load_rbd("tests/golden/Phasing1/input.rbd"),
                       "tests/golden/Phasing1/input.rbd")
    qapp.processEvents()
    d = _dlg(win)
    d.advanced_radio.setChecked(True)
    seen = {}

    class FakePick:
        def __init__(self, parent, title, index, candidates, current,
                     prompt=""):
            seen["kinds"] = {r.kind for r in candidates}
            self._ref = next(r for r in candidates
                             if r.kind is ElementKind.PHASE)
        def exec(self):
            return QDialog.DialogCode.Accepted
        def selected(self):
            return self._ref
    from raptor.gui.ui import modality
    monkeypatch.setattr(bd, "_RefPickDialog", FakePick)
    monkeypatch.setattr(modality, "exec_dialog",
                        lambda _dlg: QDialog.DialogCode.Accepted)
    d._insert_reference()
    assert ElementKind.PHASE in seen["kinds"]
    assert "phase.index" in d.expr_edit.toPlainText()
    d.close()
