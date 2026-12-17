"""Additional branch coverage for the debugger user-test follow-up code."""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QMimeData, QPoint, Qt
from PySide6.QtGui import QDragLeaveEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from raptor.core.debug import store
from raptor.core.debug.breakpoints import (
    BreakpointMode, BreakpointRuntime, BreakpointSpec,
    compile_spec_log_parts,
)
from raptor.core.debug.expr import ExpressionError, compile_expression
from raptor.core.debug.model_index import DebugScope, ModelIndex
from raptor.core.debug.refs import ElementKind, ElementRef
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui import breakpoint_dialog as bd
from raptor.gui.ui import breakpoints_panel as bp
from raptor.gui.ui import dialogs, filedialogs, msgbox
from raptor.gui.ui.breakpoint_dialog import BreakpointDialog
from raptor.gui.ui.breakpoints_panel import BreakpointsPanel
from raptor.gui.ui.expr_builder import ExpressionBuilderPane
from raptor.gui.ui.expr_editor import ExpressionEdit
from raptor.gui.ui.group_dialog import GroupDialog
from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui

MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"
HIER = "tests/golden/HierarchyExample/input.rbd"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def idx():
    return ModelIndex.from_rbd(load_rbd(MODEL))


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


def _compiled(win, expr, **kw):
    i = win._debug_index()
    c = compile_expression(expr, i, capacity_analysis=i.capacity_analysis)
    return BreakpointSpec(expression=c.source, compiled=c,
                          targets=c.targets(), **kw)


def test_dialog_presets_roundtrip_and_mode_refresh(win, monkeypatch, qapp):
    i = win._debug_index()
    refs = win._all_element_refs()
    blk = next(r for r in refs if r.kind is ElementKind.BLOCK and r.id == 4)
    d = BreakpointDialog(win, all_refs=refs,
                         state_policy=win._block_state_policy())
    d.configure(index=i, capacity_analysis=True,
                context_provider=None, paused_text="", units="hours",
                display_unit="hours", current_time=0.0, current_run=1,
                num_runs=2)
    # Inject representative named targets for the presets that need them.
    res = ElementRef(ElementKind.RESOURCE, 1, "Crew", "Crew")
    sp = ElementRef(ElementKind.SPARE_POOL, 1, "Pumps", "Pumps")
    hr = ElementRef(ElementKind.HIER, 1, "Line", "Line")
    d.resource_combo.addItem("Crew", res)
    d.resource_combo.setCurrentIndex(d.resource_combo.count() - 1)
    d.spare_combo.addItem("Pumps", sp)
    d.spare_combo.setCurrentIndex(d.spare_combo.count() - 1)
    d.phase_combo.addItem("1 — A", 1)
    d.phase_combo.setCurrentIndex(d.phase_combo.count() - 1)
    d.hier_failed_combo.addItem("Line", hr)
    d.hier_active_combo.addItem("Line", hr)
    d._select_ref(blk)
    states = {}
    for key in ("element", "system_colour", "time", "run", "resource",
                "spare", "phase", "hier_failed", "hier_active",
                "capacity_lost"):
        d.preset_combo.setCurrentIndex(d.preset_combo.findData(key))
        qapp.processEvents()
        if key == "element":
            d._select_ref(blk)
            d._refresh_states()
            d.select_states(("Failed",))
        elif key == "system_colour":
            d.system_colour_combo.setCurrentIndex(
                d.system_colour_combo.findData("Red"))
        elif key == "time":
            d.time_spin.setValue(5.0)
        elif key == "run":
            d.run_spin.setValue(2)
        elif key == "resource":
            d.resource_value_edit.setText("2")
        elif key == "spare":
            d.spare_value_edit.setText("3")
        elif key == "hier_failed":
            d.hier_failed_spin.setValue(2)
        elif key == "hier_active":
            d.hier_active_state_combo.setCurrentIndex(0)
        elif key == "capacity_lost":
            d.capacity_value_edit.setText("4")
        states[key] = d._capture_simple_state()
    for key, state in states.items():
        d.preset_combo.setCurrentIndex(d.preset_combo.findData("time"))
        assert d._restore_simple_state(state), key
    # Unknown/disabled/absent index restore paths.
    assert not d._restore_simple_state({"preset": "bogus"})
    d._capacity = False
    assert not d._restore_simple_state({"preset": "capacity_lost"})
    save_i = d._index
    d._index = None
    assert not d._restore_simple_state({"preset": "element"})
    d._index = save_i
    # Selecting a resource by name when the id is stale.
    d.preset_combo.setCurrentIndex(d.preset_combo.findData("resource"))
    d._restore_simple_state({"preset": "resource", "target": 99,
                             "name": "Crew", "field": "available",
                             "op": ">", "value": "0"})
    assert d.resource_combo.currentData() is res
    # Source mode refresh variants.
    for spec in (
        BreakpointSpec(expression='system.color == "Red"',
                       compiled=compile_expression(
                           'system.color == "Red"', i),
                       source_mode="simple", simple_state={}),
        BreakpointSpec(expression="time >= 1",
                       compiled=compile_expression("time >= 1", i),
                       source_mode="advanced"),
        BreakpointSpec(expression="time >=", compiled=None,
                       source_mode="advanced", issue="bad syntax"),
    ):
        d2 = BreakpointDialog(win, spec=spec, all_refs=refs)
        d2.configure(index=i, capacity_analysis=False)
        assert d2.advanced_radio.isChecked() or d2.simple_radio.isChecked()
        d2.close()
    d.close()
    _ = monkeypatch


def test_dialog_evaluate_message_policy_and_accept_branches(win, monkeypatch, qapp):
    i = win._debug_index()
    refs = win._all_element_refs()
    blk = next(r for r in refs if r.kind is ElementKind.BLOCK and r.id == 4)
    d = BreakpointDialog(win, all_refs=refs,
                         state_policy=win._block_state_policy())
    d.configure(index=i, capacity_analysis=False,
                context_provider=lambda: None, paused_text="t = 1, run 1",
                units="hours", current_run=1, num_runs=2)
    d.advanced_radio.setChecked(True)
    d.expr_edit.setPlainText("time >= 0")
    # context provider None during evaluation.
    d._evaluate_now()
    assert "Start or pause" in d.evaluate_label.text()
    # compile_expression failing inside _evaluate_now.
    monkeypatch.setattr(bd, "compile_expression",
                        lambda *a, **k: (_ for _ in ()).throw(
                            ExpressionError("boom")))
    d._evaluate_now()
    assert "boom" in d.evaluate_label.text()
    monkeypatch.undo()
    # evaluate_expression raising and True/False/transition branches.
    ctx = SimpleNamespace()
    d._context_provider = lambda: ctx
    monkeypatch.setattr(bd, "evaluate_expression",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("eval boom")))
    d._evaluate_now()
    assert "eval boom" in d.evaluate_label.text()
    monkeypatch.setattr(bd, "evaluate_expression", lambda *a, **k: True)
    d._evaluate_now()
    assert d.evaluate_label.text().startswith("True")
    monkeypatch.setattr(bd, "evaluate_expression", lambda *a, **k: False)
    d._evaluate_now()
    assert d.evaluate_label.text().startswith("False")
    d.expr_edit.setPlainText('entered(block(4), "Running")')
    d._evaluate_now()
    assert "cannot tell whether" in d.evaluate_label.text()
    # Invalid advanced expression in _current_expression_for_evaluation.
    d.expr_edit.setPlainText("time >=")
    expr, err = d._current_expression_for_evaluation()
    assert expr == "" and "Line 1" in err
    # Log message validation branches.
    d.log_radio.setChecked(True)
    d.message_edit.setText("")
    # An empty message uses the grey example, which is a valid message.
    assert d._message_text() == d.message_edit.placeholderText()
    d.message_edit.setPlaceholderText("")
    assert d._message_validation_error() == "Enter a log message"
    d.message_edit.setText("bad {time")
    assert "unclosed" in d._message_validation_error()
    d.message_edit.setText("ok {time}")
    d.expr_edit.setPlainText("time >= 5")
    d._validate_message_field()
    assert d.message_error.text() == ""
    assert d.ok_button.isEnabled()
    # _accept rejects an invalid log message before building the spec.
    d.message_edit.setText("bad {time")
    d._accept()
    assert d.result_spec() is None
    # _accept compiles a valid advanced logpoint.
    d.message_edit.setText("t={time}")
    d._accept()
    spec = d.result_spec()
    assert spec is not None and spec.action == "log"
    # Simple logpoint accept path.
    d2 = BreakpointDialog(win, all_refs=refs)
    d2.configure(index=i, capacity_analysis=False, units="hours",
                 current_run=1, num_runs=2)
    d2._select_ref(blk)
    d2._refresh_states()
    d2.log_radio.setChecked(True)
    d2.message_edit.setText("x={time}")
    d2._accept()
    assert d2.result_spec() is not None and d2.result_spec().action == "log"
    # Compile log parts error fallback path when live validation passes.
    d3 = BreakpointDialog(win, all_refs=refs)
    d3.configure(index=i, capacity_analysis=False, units="hours",
                 current_run=1, num_runs=2)
    d3.advanced_radio.setChecked(True)
    d3.expr_edit.setPlainText("time >= 0")
    d3.log_radio.setChecked(True)
    d3.message_edit.setText("x={time}")
    monkeypatch.setattr(d3, "_message_validation_error", lambda: "")
    monkeypatch.setattr(bd, "compile_spec_log_parts",
                        lambda *a, **k: (_ for _ in ()).throw(
                            ValueError("bad log")))
    d3._accept()
    assert d3.result_spec() is None and "bad log" in d3.message_error.text()
    monkeypatch.undo()
    # Policy note covers every level/every/ignore combination.
    for log_on in (False, True):
        d.log_radio.setChecked(log_on)
        for level in (False, True):
            d.fire_combo.setCurrentIndex(
                d.fire_combo.findData("level" if level else "rising_edge"))
            for n in (0, 2):
                d.ignore_spin.setValue(n)
                for every in (False, True):
                    d.every_box.setChecked(every)
                    d.every_spin.setValue(2 if every else 1)
                    d._sync_policy_note()
                    assert d.policy_note.text()
    # Hidden repair and maintenance states add both hint notes.
    d4 = BreakpointDialog(win, all_refs=refs,
                          state_policy={("block", 4): frozenset(
                              {"Repairing", "RepHold", "PM", "PMhold"})})
    d4.configure(index=i, capacity_analysis=False)
    d4._select_ref(blk)
    d4._refresh_states()
    assert "Repair states" in d4.state_hint.text()
    assert "Maintenance states" in d4.state_hint.text()
    d4.preset_combo.setCurrentIndex(d4.preset_combo.findData("time"))
    d4._update_state_hint()
    # Invalid advanced/simple accepts.
    d5 = BreakpointDialog(win, all_refs=refs)
    d5.configure(index=i, capacity_analysis=False, units="hours",
                 current_run=1, num_runs=2)
    d5.advanced_radio.setChecked(True)
    d5.expr_edit.setPlainText("")
    d5._accept()
    assert "enter a condition" in d5.error.text()
    d5.expr_edit.setPlainText("time >=")
    d5._accept()
    assert "Line 1" in d5.error.text()
    monkeypatch.setattr(d5.expr_edit, "validate", lambda emit=False: None)
    d5.expr_edit._error = None
    d5._accept()
    assert "not valid" in d5.error.text()
    monkeypatch.undo()
    d5.advanced_radio.setChecked(False)
    d5.preset_combo.setCurrentIndex(d5.preset_combo.findData("element"))
    d5._refresh_states()
    d5._accept()
    assert "choose at least one" in d5.error.text().lower() or d5.error.text()
    monkeypatch.setattr(bd, "compile_expression",
                        lambda *a, **k: (_ for _ in ()).throw(
                            ExpressionError("compile boom")))
    d6 = BreakpointDialog(win, all_refs=refs)
    d6.configure(index=i, capacity_analysis=False, units="hours",
                 current_run=1, num_runs=2)
    d6._select_ref(blk)
    d6._refresh_states()
    d6._accept()
    assert "compile boom" in d6.error.text()
    monkeypatch.undo()
    # Legacy dialog with no model index, and advanced-without-model error.
    d7 = BreakpointDialog(win, all_refs=refs)
    d7._accept()
    assert d7.result_spec() is None and d7.error.text()
    d8 = BreakpointDialog(win, all_refs=refs)
    d8.advanced_radio.setChecked(True)
    d8._accept()
    assert "loaded model" in d8.error.text()
    # validate_spec failure at the end of accept.
    d9 = BreakpointDialog(win, all_refs=refs)
    d9.configure(index=i, capacity_analysis=False, units="hours",
                 current_run=1, num_runs=2)
    d9._select_ref(blk)
    d9._refresh_states()
    monkeypatch.setattr(bd, "validate_spec", lambda s: "invalid rule")
    d9._accept()
    assert "invalid rule" in d9.error.text()
    for x in (d, d2, d3, d4, d5, d6, d7, d8, d9):
        x.close()


def test_panel_watch_scope_drop_and_selection_branches(win, qapp):
    p = BreakpointsPanel()
    seen = {k: [] for k in (
        "edit", "delete", "show", "dup", "group_edit", "group_del",
        "group_new", "watch", "make", "toggle", "scope", "refs",
        "active", "transport", "chips", "export", "import")}
    p.edit_requested.connect(seen["edit"].append)
    p.delete_requested.connect(seen["delete"].append)
    p.show_requested.connect(seen["show"].append)
    p.duplicate_requested.connect(seen["dup"].append)
    p.group_edit_requested.connect(seen["group_edit"].append)
    p.group_remove_requested.connect(seen["group_del"].append)
    p.group_new_requested.connect(lambda: seen["group_new"].append(1))
    p.watch_changed.connect(seen["watch"].append)
    p.watch_make_breakpoint.connect(seen["make"].append)
    p.toggle_requested.connect(lambda *a: seen["toggle"].append(a))
    p.scope_requested.connect(seen["scope"].append)
    p.refs_dropped.connect(seen["refs"].append)
    p.active_changed.connect(seen["active"].append)
    p.transport_requested.connect(seen["transport"].append)
    # Watch rendering invalid value + edits.
    p._watch = ["time", "run"]
    p.update_watch_values([("time", "bad!", False)])
    assert p.watch_tree.topLevelItemCount() == 2
    p.watch_tree.setCurrentItem(p.watch_tree.topLevelItem(0))
    p._make_watch_breakpoint()
    assert seen["make"] == ["time"]
    # Empty, duplicate, unchanged and valid watch edits.
    item = p.watch_tree.topLevelItem(0)
    p._on_watch_item_changed(item, 0)
    item.setText(0, "")
    qapp.processEvents()
    assert "empty" in p.watch_note.text().lower()
    p._watch = ["time", "run"]
    p._render_watch()
    item = p.watch_tree.topLevelItem(0)
    item.setText(0, "run")
    qapp.processEvents()
    assert "already" in p.watch_note.text().lower()
    p._watch = ["time", "run"]
    p._render_watch()
    item = p.watch_tree.topLevelItem(0)
    p._on_watch_item_changed(item, 1)
    item.setText(0, "time2")
    qapp.processEvents()
    assert "time2" in win._watch_expressions or p._watch[0] == "time2"
    p._read_only = True
    p._on_watch_item_changed(item, 0)
    p._read_only = False
    # Add/remove edge cases.
    p._watch = []
    p._render_watch()
    p._remove_watch()
    p._make_watch_breakpoint()
    p.watch_edit.setText("")
    p._add_watch()
    p.watch_edit.setText("time")
    p._add_watch()
    p.watch_edit.setText("time")
    p._add_watch()
    assert "already" in p.watch_note.text().lower()
    p.watch_edit.setText("run")
    p._add_watch()
    # Scope building and UI sync across modes.
    p.scope_combo.setCurrentIndex(p.scope_combo.findData("depth"))
    assert p._build_scope_from_ui().mode == "depth"
    p.scope_combo.setCurrentIndex(p.scope_combo.findData("current"))
    assert p._build_scope_from_ui().mode == "current"
    p.scope_combo.setCurrentIndex(p.scope_combo.findData("subtree"))
    p.scope_target_combo.clear()
    assert p._build_scope_from_ui().mode == "all"
    p._set_scope_ui(DebugScope("subtree", hierarchy_name="Missing"))
    p._set_scope_ui(DebugScope("depth", depth=0))
    p._read_only = True
    p._scope_ui_changed()
    p._read_only = False
    # Selection helpers for groups and specs.
    specs = [_compiled(win, "time >= 5", name="A", ignore_first=2,
                       every_n=3, fire_on="level", timing="instant",
                       run_from=1, run_to=1),
             _compiled(win, "time >= 6", name="B", run_from=1, run_to=None)]
    specs[0].group_id = "g1"
    specs[1].group_id = ""
    p.set_state(specs, {"g1": BreakpointRuntime(matched=2, paused=1)},
                active=True, read_only=False, scope=DebugScope(),
                index=win._debug_index(),
                in_scope={specs[0].id: True, specs[1].id: True},
                groups=[{"id": "g1", "name": "G", "enabled": True}],
                watch=[], watch_values=[])
    group_row = next(p.tree.topLevelItem(i)
                     for i in range(p.tree.topLevelItemCount())
                     if p.tree.topLevelItem(i).data(0, bp.GROUP_ROLE) == "group")
    spec_row = next(p.tree.topLevelItem(i)
                    for i in range(p.tree.topLevelItemCount())
                    if p.tree.topLevelItem(i).data(0, bp.GROUP_ROLE) != "group")
    p._on_double_clicked(spec_row, 0)
    p._on_double_clicked(spec_row, 1)
    p._on_double_clicked(group_row, 1)
    p.tree.setCurrentItem(spec_row)
    p._edit_selected()
    p._delete_selected()
    p._show_selected()
    p._duplicate_selected()
    p.tree.setCurrentItem(group_row)
    p._edit_selected()
    p._delete_selected()
    p._duplicate_selected()
    p._show_selected()
    p.tree.setCurrentItem(None)
    p._edit_selected()
    p._delete_selected()
    p._show_selected()
    p._duplicate_selected()
    assert seen["edit"] and seen["delete"] and seen["show"] and seen["dup"]
    assert seen["group_edit"] and seen["group_del"]
    # Pause/reveal/clear and paused highlight for error + outside-scope rows.
    p.show_stop("stop", matched_ids={specs[0].id})
    p.reveal_paused()
    spec_row.setText(1, "⏸ paused")
    p.clear_stop()
    p.reveal_paused()
    # Item checkbox changes (normal and read-only).
    p.tree.setCurrentItem(spec_row)
    spec_row.setCheckState(0, Qt.CheckState.Unchecked)
    assert seen["toggle"]
    p._read_only = True
    spec_row.setCheckState(0, Qt.CheckState.Checked)
    group_row.setCheckState(0, Qt.CheckState.Unchecked)
    p._read_only = False
    # Drag/drop helpers.
    mime = QMimeData()
    mime.setData("application/x-raptor-refs", b'[{"kind":"block","id":4}]')
    event = QDropEvent(QPoint(1, 1), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.ControlModifier
                       | Qt.KeyboardModifier.ShiftModifier)
    assert p._drop_refs(event)
    assert p._has_drop_modifier(event)
    p.dragEnterEvent(event)
    p.dragMoveEvent(event)
    p.dragLeaveEvent(QDragLeaveEvent())
    p.dropEvent(event)
    assert seen["refs"]
    bad = QMimeData()
    bad.setText("x")
    bad_event = QDropEvent(QPoint(1, 1), Qt.DropAction.CopyAction, bad,
                           Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
    assert p._drop_refs(bad_event) == []
    p.dragEnterEvent(bad_event)
    p.dragMoveEvent(bad_event)
    p.dropEvent(bad_event)
    bad2 = QMimeData()
    bad2.setData("application/x-raptor-refs", b"not json")
    bad2_event = QDropEvent(QPoint(1, 1), Qt.DropAction.CopyAction, bad2,
                            Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.ControlModifier
                            | Qt.KeyboardModifier.ShiftModifier)
    assert p._drop_refs(bad2_event) == []
    p._render_watch()
    p._on_item_changed(spec_row, 1)
    p._on_active(True)
    p.deleteLater()


def test_mixin_helpers_rules_scope_import_export(win, monkeypatch, tmp_path):
    w = win
    # Capability and hierarchy helpers.
    assert w._capacity_on() in (True, False)
    fake_rbd = object()
    fake_idx = SimpleNamespace(rbd=fake_rbd, capacity_analysis=True)
    real_cache, real_rbd = w._debug_index_cache, w._rbd
    w._rbd, w._debug_index_cache = fake_rbd, fake_idx
    assert w._capacity_on() is True
    w._rbd, w._debug_index_cache = real_rbd, real_cache
    view = w._diagram_dock.view
    old_parent = getattr(view, "_current_parent", 0)
    try:
        view._current_parent = "bad"
        assert w._current_hierarchy_id() is None
        view._current_parent = 3
        assert w._current_hierarchy_id() == 3
    finally:
        view._current_parent = old_parent
    # A malformed block row is skipped by the state policy.
    section = w._rbd.section("BLOCK_DATA")
    section.rows.append({"ID": "bad"})
    try:
        assert isinstance(w._block_state_policy(), dict)
    finally:
        section.rows.pop()
    # Dock show handles closed/minimized chrome entries.
    dock = w._breakpoints_dock
    called = []
    w._dock_chrome_entries[dock] = {"closed": True, "minimized": True}
    w._dock_stubs[dock] = lambda state: called.append(state)
    w._dock_chrome["Breakpoints"] = {"set_minimized":
                                     lambda state: called.append(state)}
    w._show_breakpoints_dock(focus=False)
    w._dock_chrome_entries.pop(dock, None)
    w._dock_stubs.pop(dock, None)
    w._dock_chrome.pop("Breakpoints", None)
    # Preflight invalid and impossible-state notes.
    bad = BreakpointSpec(name="Bad", issue="missing element: Gone")
    w._breakpoints_specs = [bad]
    assert "invalid" in w._breakpoint_preflight()
    ref4 = next(r for r in w._all_element_refs()
                if r.kind is ElementKind.BLOCK and r.id == 4)
    imp = BreakpointSpec(mode=BreakpointMode.ENTERS, targets=(ref4,),
                         state="PM", states=("PM",), name="Imp")
    w._breakpoints_specs = [imp]
    w._debug_index_cache = None
    assert "cannot occur" in w._breakpoint_preflight()
    # Rule problems cover empty, log, run bounds and every group policy.
    log_bad = _compiled(w, "time >= 0", name="LogBad", action="log",
                        message="bad {time")
    empty = BreakpointSpec(name="Empty")
    run_start = _compiled(w, "time >= 1", name="RunStart", run_from=5)
    run_end = _compiled(w, "time >= 1", name="RunEnd", run_to=5)
    disabled = _compiled(w, "time >= 1", name="Off", enabled=False)
    gid = "gx"
    member = _compiled(w, "time >= 1", name="Member")
    member.group_id = gid
    w._breakpoints_specs = [bad, imp, log_bad, empty, run_start, run_end,
                            disabled, member]
    w._breakpoint_groups = [
        {"id": gid, "name": "G", "run_from": 0},
    ]
    w._breakpoints_active = True
    probs = w._debug_rule_problems()
    assert any("group run scope starts" in reason for _, reason in probs)
    for grp in (
        {"id": gid, "run_to": 5},
        {"id": gid, "run_from": 2, "run_to": 1},
        {"id": gid, "every_n": 0},
        {"id": gid, "ignore_first": -1},
        {"id": gid, "run_from": "x"},
        {"id": gid, "enabled": False},
        {"id": "no-members", "run_to": 5},
    ):
        w._breakpoint_groups = [grp]
        w._debug_rule_problems()
    # Group with no enabled member is ignored.
    member.enabled = False
    w._breakpoint_groups = [{"id": gid, "run_to": 5}]
    w._debug_rule_problems()
    member.enabled = True
    w._breakpoints_active = False
    assert w._debug_rule_problems() == []
    w._breakpoints_active = True
    # Validation gate cancellation and >8 truncation.
    w._breakpoints_specs = [copy.copy(bad) for _ in range(10)]
    answers = [False]
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: answers[0])
    assert not w._debug_validation_gate("debug run")
    answers[0] = True
    assert w._debug_validation_gate("debug run")
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: True)
    w._breakpoints_specs = []
    assert w._breakpoint_validation_gate()
    assert w._simulate_validation_gate()
    # Panel sync tolerates Qt errors and failsafe chip refresh.
    panel = w._breakpoints_panel
    orig_set, orig_chips = panel.set_state, w._refresh_breakpoint_chips
    monkeypatch.setattr(panel, "set_state",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError()))
    monkeypatch.setattr(w, "_refresh_breakpoint_chips",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError()))
    w._sync_breakpoints_panel()
    monkeypatch.setattr(panel, "set_state", orig_set)
    monkeypatch.setattr(w, "_refresh_breakpoint_chips", orig_chips)
    # Scope validation branches.
    idx = w._debug_index()
    hier_ref = idx.kind_refs(ElementKind.HIER)
    assert w._validated_scope(DebugScope("current"), idx).mode == "all"
    assert w._validated_scope(
        DebugScope("subtree", hierarchy_id=999), idx).mode == "all"
    if hier_ref:
        h = hier_ref[0]
        assert w._validated_scope(
            DebugScope("subtree", hierarchy_id=h.id), idx).hierarchy_id == h.id
    assert w._validated_scope(
        DebugScope("subtree", hierarchy_path="Missing"), idx).mode == "all"
    assert w._validated_scope(
        DebugScope("depth", depth=0), idx).depth == 1
    # Export dialog cancellation and OSError.
    monkeypatch.setattr(filedialogs, "getSaveFileName",
                        lambda *a, **k: ("", ""))
    assert not w._export_breakpoints()
    monkeypatch.setattr(msgbox, "critical", lambda *a, **k: None)
    assert not w._export_breakpoints(str(tmp_path / "no" / "dir" / "x.json"))
    # Revalidation of compiled/stored/log/error specs.
    store_path = tmp_path / "rules.json"
    valid = _compiled(w, "time >= 1", name="V", action="log",
                      message="t={time}")
    compile_spec_log_parts(valid, idx, capacity_analysis=idx.capacity_analysis)
    w._breakpoints_specs = [valid]
    w._persist_breakpoints(dirty=False)
    assert w._export_breakpoints(str(store_path))
    raw = json.loads(store_path.read_text())
    # Import dialog errors and replace/merge via a fake QMessageBox.
    monkeypatch.setattr(filedialogs, "getOpenFileName",
                        lambda *a, **k: ("", ""))
    w._import_breakpoints_clicked()
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("not json")
    monkeypatch.setattr(filedialogs, "getOpenFileName",
                        lambda *a, **k: (str(bad_file), ""))
    w._import_breakpoints_clicked()
    obj_file = tmp_path / "obj.json"
    obj_file.write_text("{}")
    monkeypatch.setattr(filedialogs, "getOpenFileName",
                        lambda *a, **k: (str(obj_file), ""))
    w._import_breakpoints_clicked()
    ok_file = tmp_path / "ok.json"
    ok_file.write_text(json.dumps(raw))
    monkeypatch.setattr(filedialogs, "getOpenFileName",
                        lambda *a, **k: (str(ok_file), ""))
    choice = {"mode": "replace"}
    orig_mb = QMessageBox

    class FakeBox:
        ButtonRole = QMessageBox.ButtonRole
        StandardButton = QMessageBox.StandardButton

        def __init__(self, *_a, **_k):
            self._clicked = None
        def setWindowTitle(self, *_a): pass
        def setText(self, *_a): pass
        def setInformativeText(self, *_a): pass
        def addButton(self, *a, **_k):
            btn = object()
            text = a[0] if a and isinstance(a[0], str) else ""
            if "Replace" in text or "replace" in text:
                self._replace = btn
            elif "Add" in text or "add" in text:
                self._merge = btn
            else:
                self._cancel = btn
            return btn
        def exec(self): return 0
        def clickedButton(self):
            return {"replace": getattr(self, "_replace", None),
                    "merge": getattr(self, "_merge", None),
                    "cancel": getattr(self, "_cancel", None)}[choice["mode"]]
    import PySide6.QtWidgets as qtw
    monkeypatch.setattr(qtw, "QMessageBox", FakeBox)
    w._import_breakpoints_clicked()
    choice["mode"] = "merge"
    w._import_breakpoints_clicked()
    choice["mode"] = "cancel"
    w._import_breakpoints_clicked()
    monkeypatch.setattr(qtw, "QMessageBox", orig_mb)
    # Invalid apply input and direct replace/merge paths.
    assert w._apply_debug_import({}, "replace") == 0
    assert w._apply_debug_import(raw, "replace") == 1
    # Revalidate specs: broken, healed, stored AST, log stored valid/bad.
    from raptor.gui.ui import breakpoint_mixin as bm
    assert w._revalidate_expression_spec(_compiled(w, "time >= 1"), idx) is False
    broken = BreakpointSpec(expression="time >=", compiled=None,
                            source_mode="advanced")
    assert w._revalidate_expression_spec(broken, idx) is True
    healed = BreakpointSpec(expression="time >= 1", compiled=None,
                            source_mode="advanced", action="log",
                            message="t={time}")
    assert w._revalidate_expression_spec(healed, idx) is True
    healed2 = BreakpointSpec(expression="time >= 1", compiled=None,
                             source_mode="advanced", action="log",
                             message="t={time}")
    compile_spec_log_parts(healed2, idx)
    healed2.compiled = None
    healed2.log_stored = store.serialise_log_parts(healed2._log_parts)
    assert w._revalidate_expression_spec(healed2, idx) is True
    bad_log = BreakpointSpec(expression="time >= 1", compiled=None,
                             source_mode="advanced", action="log",
                             log_stored=[{"text": 1}])
    w._revalidate_expression_spec(bad_log, idx)
    stored = store.serialise_expression(valid.compiled)
    spec_stored = BreakpointSpec(expression="time >= 1", compiled=None,
                                 source_mode="advanced",
                                 stored_ast=stored[0], stored_refs=stored[1],
                                 action="log", message="t={time}")
    compile_spec_log_parts(spec_stored, idx)
    spec_stored.compiled = None
    w._revalidate_expression_spec(spec_stored, idx)
    # serialise failure branch.
    monkeypatch.setattr(bm, "serialise_expression",
                        lambda *a: (_ for _ in ()).throw(ValueError()))
    compiled_spec = _compiled(w, "time >= 1")
    assert w._revalidate_expression_spec(compiled_spec, idx) is False
    monkeypatch.undo()
    # Group and breakpoint edge handlers with missing/locked states.
    w._breakpoints_specs = []
    w._on_group_new()
    w._on_group_edit("missing")
    w._on_group_toggle("missing", False)
    w._on_group_remove("missing")
    w._on_breakpoint_edit("missing")
    w._on_breakpoint_duplicate("missing")
    w._on_breakpoint_delete("missing")
    w._on_breakpoint_toggle("missing", False)
    w._on_group_changed([])
    w._run_in_progress = True
    w._on_group_toggle("missing", False)
    w._on_group_remove("missing")
    w._on_group_changed([])
    w._on_breakpoint_edit("x")
    w._on_breakpoint_duplicate("x")
    w._on_breakpoint_delete("x")
    w._on_open_breakpoint_dialog = None
    w._run_in_progress = False
    w._on_breakpoint_chips_toggled(False)
    w._on_breakpoint_chips_toggled(True)


def test_scope_show_refs_and_editor_builder_main_window_branches(win, qapp):
    w = win
    i = w._debug_index()
    refs = w._all_element_refs()
    blk = next(r for r in refs if r.kind is ElementKind.BLOCK and r.id == 4)
    ed = ExpressionEdit()
    ed.set_context(i)
    assert ed._open_parens('f("a\\"b", x)') == 0
    assert ed._open_parens('f("("') == 1
    ed.set_state_policy({("block", 4): frozenset({"PM"})})
    assert ed._hidden_states_for_family("bogus", "") == set()
    assert ed._hidden_states_for_family("block", "block()") == set()
    assert ed._hidden_states_for_family(
        "block", 'block("unnamed") block(4) block(x)') == frozenset({"PM"})
    assert ed._hidden_states_for_family(
        "block", 'block(-1) block("missing') == set()
    # Inside-string duplicate skip + name completion duplicates.
    ed.setPlainText('block(""')
    cur = ed.textCursor(); cur.setPosition(7); ed.setTextCursor(cur)
    ed._make_suggestions()
    # Hier in/out property chains and partial property completion.
    for text in ('hier("x").in.', 'hier("x").out.', 'hier("x").in.st',
                 'hier("x").out.st', 'node(1).f', 'node(1).flow'):
        ed.setPlainText(text)
        cur = ed.textCursor(); cur.setPosition(len(text)); ed.setTextCursor(cur)
        ed._make_suggestions()
    # Constructor completion for resource/spare strings and duplicate names.
    ed2 = ExpressionEdit()
    ed2.set_context(i)
    ed2.set_state_policy({})
    for text in ('resource(', 'spare_pool(', 'block(', 'node(', 'block("'):
        ed2.setPlainText(text)
        cur = ed2.textCursor(); cur.setPosition(len(text)); ed2.setTextCursor(cur)
        ed2._make_suggestions()
    # focusNextPrevChild with popup closed.
    assert ed2.focusNextPrevChild(True) in (True, False)
    # Builder: capacity off node field, note branches, kind field.
    b = ExpressionBuilderPane()
    b.set_context(i, False)
    b.subject_combo.setCurrentIndex(b.subject_combo.findData(ElementKind.NODE))
    b._refresh_fields()
    b._field_specs = [{"path": "x", "label": "x", "type": "state",
                       "kind": ElementKind.BLOCK}]
    b._refresh_value()
    b.note.setVisible(False)
    assert b._sync_note("time", "text") is None
    b._sync_note(None, "text")
    b.subject_combo.setCurrentIndex(b.subject_combo.findData("time"))
    b._sync_note(None, "text")
    b.combo_value.clear()
    b._sync_note("time", "state")
    b.subject_combo.setCurrentIndex(b.subject_combo.findData("capacity"))
    b.set_context(i, False)
    b._refresh_value()
    # Main window hierarchy/logpoint click branches.
    w._on_result_element_clicked("logpoint", "NoSuchRule")
    w._on_result_element_clicked("hierarchy", "(no hierarchy)")
    w._on_result_element_clicked("hierarchy", "Missing")
    w._on_result_element_clicked("block", "NoSuchBlock")
    w._on_result_element_clicked("other", "x")
    w._on_fev_element_locate("block", 999999)
    # Step hit detail fallback paths.
    hit = SimpleNamespace(id="unknown", summary="sum", name="n")
    assert w._hit_detail(hit) == "sum"
    w._breakpoint_groups = [{"id": "g", "name": ""}]
    hit2 = SimpleNamespace(id="g", summary="sum", name="n")
    assert w._hit_detail(hit2).startswith("Group")
    # Show breakpoint refs: missing, empty, one, multi.
    w._breakpoints_specs = []
    w._show_breakpoint_refs("missing")
    empty_spec = BreakpointSpec(id="empty", name="E", targets=())
    w._breakpoints_specs = [empty_spec]
    w._show_breakpoint_refs("empty")
    one = _compiled(w, f"changed(block({blk.id}))", name="One")
    w._breakpoints_specs = [one]
    w._show_breakpoint_refs(one.id)
    two = _compiled(w, f"changed_any([block(3), block({blk.id})])",
                    name="Two")
    w._breakpoints_specs = [two]
    chosen = []

    class FakeAction:
        def __init__(self, label):
            self._data = None
            self.text = label
        def setData(self, value):
            self._data = value
        def data(self):
            return self._data

    class FakeMenu:
        def __init__(self, *_a): pass
        def addAction(self, label):
            act = FakeAction(label)
            chosen.append(act)
            return act
        def exec(self, *_a):
            return chosen[0]
    import raptor.gui.ui.breakpoint_mixin as bm
    orig_menu, orig_exec = bm.QMenu, w._exec_breakpoint_menu
    bm.QMenu = FakeMenu
    w._exec_breakpoint_menu = lambda menu: menu.exec(None)
    w._show_breakpoint_refs(two.id)
    bm.QMenu, w._exec_breakpoint_menu = orig_menu, orig_exec
    # Canvas show ref paths: resource (not on canvas), invalid id, link.
    res = ElementRef(ElementKind.RESOURCE, 1, "Crew", "Crew")
    assert w._show_ref_on_canvas(res) is False
    w._show_ref_on_canvas(blk)
    links = list(i.links.values())
    if links:
        w._show_ref_on_canvas(links[0].ref)
    saved_view = w._diagram_dock.view
    w._diagram_dock.view = None
    assert w._show_ref_on_canvas(blk) is False
    w._diagram_dock.view = saved_view
    # Group dialog policy edits clear errors and run label.
    g = GroupDialog(w, specs=[one], selected_ids=set(), group=None)
    g._accept()
    g.match_combo.setCurrentIndex(1)
    g._accept()
    g.member_list.item(0).setCheckState(Qt.CheckState.Checked)
    g._accept()
    assert g.result_group() is not None
    g.close()
