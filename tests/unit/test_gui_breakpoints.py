"""GUI breakpoint dock and Continue integration for the structured phase-1 API."""
from __future__ import annotations

import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from raptor.core.debug.breakpoints import BreakpointMode, BreakpointSpec
from raptor.core.debug.refs import ElementKind
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.main_window import MainWindow
from raptor.gui.ui.breakpoint_dialog import BreakpointDialog

pytestmark = pytest.mark.gui

MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"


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
    w._set_exp_field("trials", 1)
    w._dirty = False
    yield w
    if w._step_continue_state is not None:
        w._discard_step_continue()
        w._wait_step_continue(10.0)
    w._run_in_progress = False
    w._dirty = False
    w._debug_dirty = False
    w.close()


def _ref(win, kind, element_id):
    return next(r for r in win._all_element_refs()
                if r.kind is kind and r.id == element_id)


def _load_kickoff_event(win, event_id=4):
    """Load the Events example with one event guaranteed to fail at t=0."""
    rbd = load_rbd("tests/golden/Events/input.rbd")
    row = next(r for r in rbd.sections["EVENT_DATA"].rows
               if int(float(r.get("ID", 0))) == event_id)
    row["failVal"] = "0.000000"
    win._load_into_app(rbd, "tests/golden/Events/input.rbd")
    win._set_exp_field("trials", 4)
    return next(r for r in win._all_element_refs()
                if r.kind is ElementKind.EVENT and r.id == event_id)


def _wait(w, qapp, seconds=20.0):
    deadline = time.monotonic() + seconds
    while w._step_continue_state is not None and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert w._step_continue_state is None


def test_breakpoint_is_saved_in_the_model_and_fires_on_continue(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        name="second block fails", mode=BreakpointMode.ENTERS,
        targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints()
    assert win._rbd.debug["breakpoints"][0]["name"] == "second block fails"
    win._on_step_continue()
    _wait(win, qapp)
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert win._step_session is not None
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None and item.text(2) != "0 / 0"
    assert win._breakpoint_runtime[spec.id].paused == 1
    assert win._breakpoints_panel.tree.topLevelItemCount() == 1


def test_global_off_keeps_definitions_but_runs_to_the_end(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = False
    win._persist_breakpoints()
    win._on_step_continue()
    _wait(win, qapp)
    assert win._breakpoints_specs
    assert "BREAKPOINT" not in win._statusbar.currentMessage()
    assert "Breakpoints off" in win._breakpoints_panel.stop_note.text()


def test_disable_one_keeps_it_in_the_list(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints()
    win._on_breakpoint_toggle(spec.id, False)
    assert win._breakpoints_specs[0].enabled is False
    assert win._rbd.debug["breakpoints"][0]["enabled"] is False


def test_dialog_builds_a_single_enters_spec(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    refs = win._all_element_refs()
    dlg = BreakpointDialog(win, targets=[], all_refs=refs)
    dlg._select_ref(ref)
    dlg._refresh_states()
    dlg.mode_combo.setCurrentIndex(
        dlg.mode_combo.findData(BreakpointMode.ENTERS))
    dlg.select_states(("Repairing",))
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None
    assert spec.mode is BreakpointMode.ENTERS
    assert spec.targets[0].id == 4
    assert spec.state == "Repairing"


def test_toggling_the_real_row_after_a_stop_is_safe(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints()
    win._on_step_continue()
    _wait(win, qapp)
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None
    item.setCheckState(0, item.checkState(0).Unchecked)
    qapp.processEvents()
    assert spec.enabled is False


def test_invalid_spec_in_a_model_loads_with_a_warning(win):
    a, b = _ref(win, ElementKind.BLOCK, 3), _ref(win, ElementKind.BLOCK, 4)
    win._rbd.debug = {"version": 1, "active": True, "breakpoints": [{
        "id": "bad", "name": "bad", "enabled": True, "mode": "enters",
        "state": "Repairing", "ignore_first": 0,
        "targets": [
            {"kind": "block", "id": a.id, "path": a.path, "name": a.name},
            {"kind": "block", "id": b.id, "path": b.path, "name": b.name}],
    }]}
    win._load_breakpoints_from_model()
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None
    assert "applies to one element" in item.toolTip(1)


def test_multi_target_dialog_defaults_to_any_enters(win):
    refs = [_ref(win, ElementKind.BLOCK, 3), _ref(win, ElementKind.BLOCK, 4)]
    dlg = BreakpointDialog(win, targets=refs, all_refs=win._all_element_refs())
    assert BreakpointMode(str(dlg.mode_combo.currentData())) is \
        BreakpointMode.ANY_ENTERS
    assert "Repairing" in dlg.state_checks
    dlg.select_states(("Repairing",))
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None and len(spec.targets) == 2


def test_breakpoint_edit_stays_unsaved_after_an_undo_clean(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._persist_breakpoints()
    assert win._has_unsaved_changes()
    win._dirty = False          # what an undo back to clean does
    assert win._has_unsaved_changes()


def test_continue_action_follows_a_model_loaded_with_breakpoints(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    from raptor.core.debug import store
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._rbd.debug = store.to_dict([spec], active=True)
    win._load_breakpoints_from_model()
    assert win._step_continue_action.isEnabled()
    win._rbd.debug = {}
    win._load_breakpoints_from_model()
    assert not win._step_continue_action.isEnabled()


def test_all_off_keeps_continue_and_runs_to_the_end(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = False
    win._persist_breakpoints()
    win._refresh_commands()
    assert win._step_continue_action.isEnabled()


def test_a_missing_target_is_reported_and_blocks_continue(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    missing = ref.__class__(ref.kind, 999, "gone", "gone")
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(missing,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._refresh_breakpoint_targets()
    assert spec.issue
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert "missing or replaced element" in item.toolTip(1)
    assert not win._step_continue_action.isEnabled()


def test_step_stops_at_a_dock_breakpoint(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints()
    win._step_session = None
    win._step_sink = []
    for _ in range(500):
        win._on_step()
        if "Simulation paused at breakpoint" in (
                win._breakpoints_panel.stop_note.text()):
            break
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert "BREAKPOINT" not in win._statusbar.currentMessage()
    assert win._step_session is not None
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None and item.text(2) != "0 / 0"


def test_the_panel_locks_while_a_run_is_in_progress(win):
    from raptor.gui.commands import AppState
    win._refresh_commands(AppState(model_open=True, has_file=True,
                                   valid=True, run="sync"))
    assert not win._breakpoints_panel.add_button.isEnabled()
    assert "locked" in win._breakpoints_panel.note.text()
    win._refresh_commands()
    assert win._breakpoints_panel.add_button.isEnabled()


def test_an_unnamed_breakpoint_keeps_deriving_its_name(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    from raptor.core.debug import store
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._rbd.debug = store.to_dict([spec], active=True)
    win._load_breakpoints_from_model()
    assert win._breakpoints_specs[0].name == ""
    win._breakpoints_specs[0].state = "Done"
    win._breakpoints_specs[0].states = ("Done",)
    assert win._breakpoints_specs[0].default_name().endswith("enters Done")


def test_delete_asks_before_removing(win, monkeypatch):
    ref = _ref(win, ElementKind.BLOCK, 4)
    from raptor.gui.ui import dialogs
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: False)
    win._on_breakpoint_delete(spec.id)
    assert win._breakpoints_specs == [spec]


def test_switching_everything_off_persists_with_no_definitions(win):
    win._breakpoints_specs = []
    win._on_breakpoints_active(False)
    assert win._rbd.debug["active"] is False
    win._load_breakpoints_from_model()
    assert win._breakpoints_active is False


def test_a_new_breakpoint_starts_with_no_element(win):
    dlg = BreakpointDialog(win, targets=[], all_refs=win._all_element_refs())
    assert dlg.element_combo.currentData() is None
    assert dlg.element_combo.isVisibleTo(dlg)
    assert not dlg.targets_list.isVisibleTo(dlg)
    dlg._accept()
    assert dlg.result_spec() is None
    assert "choose at least one element" in dlg.error.text()


def test_continue_limits_names_the_display_unit(win):
    from raptor.gui.ui.advance_dialog import ContinueLimitsDialog
    dlg = ContinueLimitsDialog(win, units="minutes", current_time=10.0)
    assert "minutes" in dlg.time_box.text()
    assert "scheduler entries" in dlg.entries_box.text()


def test_a_disabled_definition_does_not_enable_continue(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        enabled=False, mode=BreakpointMode.ENTERS, targets=(ref,),
        state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    assert not win._step_continue_action.isEnabled()


def test_state_labels_use_the_canvas_vocabulary_for_every_kind():
    from raptor.gui.ui.breakpoint_labels import state_label, state_pairs
    assert state_label(ElementKind.BLOCK, "Repairing") == "Failed, in repair"
    assert state_label(ElementKind.BLOCK, "RepHold") == "Repair hold"
    assert state_label(ElementKind.NODE, "Down") == "Bad"
    assert state_label(ElementKind.HIER, "AllUp") == "Good"
    assert state_label(ElementKind.EVENT, "Armed") == "Armed"
    assert state_label(ElementKind.LINK, "LinkDown") == "Link down"
    assert ("Repairing" in [token for _, token in state_pairs(
        ElementKind.BLOCK)])


class _FakeDialog:
    DialogCode = __import__("PySide6.QtWidgets", fromlist=["QDialog"]).QDialog.DialogCode

    def __init__(self, _parent, *, spec=None, targets=None, all_refs=None,
                 state_policy=None):
        source = (spec.targets[0] if spec is not None and spec.targets
                  else (targets or [None])[0])
        self._result = BreakpointSpec(
            id=(spec.id if spec is not None else ""),
            mode=BreakpointMode.ENTERS, targets=(source,), state="Done") \
            if source is not None else None

    def result_spec(self):
        return self._result


def test_add_and_edit_through_the_dialog(win, monkeypatch):
    from PySide6.QtWidgets import QDialog
    import raptor.gui.ui.breakpoint_mixin as bp
    from raptor.gui.ui import modality
    monkeypatch.setattr(bp, "BreakpointDialog", _FakeDialog)
    monkeypatch.setattr(modality, "exec_dialog",
                        lambda _dlg: QDialog.DialogCode.Accepted)
    win._on_canvas_breakpoint_requested("block", 4)
    assert len(win._breakpoints_specs) == 1
    assert win._breakpoints_specs[0].targets[0].id == 4
    bid = win._breakpoints_specs[0].id
    win._on_breakpoint_edit(bid)
    assert win._breakpoints_specs[0].state == "Done"
    assert win._breakpoints_panel.selected_id() == bid


def test_a_duplicate_name_keeps_the_preselected_element(win):
    refs = win._all_element_refs()
    dupes = [r for r in refs
             if r.kind is ElementKind.BLOCK and r.name == "unnamed"]
    assert len(dupes) >= 2
    second = dupes[1]
    dlg = BreakpointDialog(win, targets=[second], all_refs=refs)
    text = dlg.element_combo.currentText()
    assert f"[{second.id}]" in text
    dlg.element_combo.lineEdit().editingFinished.emit()
    assert dlg._targets()[0].id == second.id
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None and spec.targets[0].id == second.id


def test_pre_write_persist_does_not_clear_a_breakpoint_edit(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._persist_breakpoints()
    win._dirty = False          # an undo back to the saved model
    win._persist_breakpoints(dirty=False)   # what a save does before writing
    assert win._has_unsaved_changes()
    win._debug_dirty = False


def test_the_breakpoints_dock_lives_with_the_model_explorer(win):
    win._show_breakpoints_dock()
    assert win.dockWidgetArea(win._breakpoints_dock) == \
        Qt.DockWidgetArea.LeftDockWidgetArea
    assert win._breakpoints_dock in win.tabifiedDockWidgets(
        win._explorer_dock)


def test_the_breakpoints_action_opens_and_closes_the_dock(win, qapp):
    win._breakpoints_dock.hide()
    qapp.processEvents()
    win._breakpoints_action.trigger()
    qapp.processEvents()
    assert win._breakpoints_action.isChecked()
    assert win._breakpoints_dock.isVisible()
    win._breakpoints_action.trigger()
    qapp.processEvents()
    assert not win._breakpoints_action.isChecked()


def test_the_locked_panel_still_scrolls_and_keeps_its_counters(win, qapp):
    from raptor.gui.commands import AppState
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")] * 12
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._sync_breakpoints_panel()
    win._refresh_commands(AppState(model_open=True, has_file=True,
                                   valid=True, run="sync"))
    assert win._breakpoints_panel.tree.isEnabled()
    assert not win._breakpoints_panel.add_button.isEnabled()
    assert win._breakpoints_panel.tree.topLevelItemCount() == 12
    win._refresh_commands()


def test_a_multi_target_breakpoint_can_add_and_remove_targets(win):
    refs = [_ref(win, ElementKind.BLOCK, 3), _ref(win, ElementKind.BLOCK, 4)]
    dlg = BreakpointDialog(win, targets=refs, all_refs=win._all_element_refs())
    assert len(dlg._targets()) == 2
    dlg.targets_list.setCurrentRow(1)
    dlg._remove_target()
    assert len(dlg._targets()) == 1
    dlg._add_target(refs[1])
    assert len(dlg._targets()) == 2


def test_a_mixed_selection_uses_any_change_and_explains_state(win):
    refs = [_ref(win, ElementKind.BLOCK, 4),
            _ref(win, ElementKind.NODE, next(
                r.id for r in win._all_element_refs()
                if r.kind is ElementKind.NODE))]
    dlg = BreakpointDialog(win, targets=refs, all_refs=win._all_element_refs())
    assert BreakpointMode(str(dlg.mode_combo.currentData())) is \
        BreakpointMode.ANY_CHANGES
    assert not dlg.state_checks
    assert dlg.state_hint.isVisibleTo(dlg)
    assert "common state" in dlg.state_hint.text()


def test_a_state_token_inside_an_element_name_is_not_rewritten():
    from raptor.core.debug.refs import ElementRef
    from raptor.gui.ui.breakpoint_labels import summary_label
    ref = ElementRef(ElementKind.NODE, 1, "Downstream", "Downstream")
    spec = BreakpointSpec(mode=BreakpointMode.ENTERS, targets=(ref,),
                          state="Down")
    text = summary_label(spec)
    assert "Downstream" in text
    assert "Badstream" not in text


def test_choosing_a_block_sets_the_usual_default_state(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    dlg = BreakpointDialog(win, targets=[], all_refs=win._all_element_refs())
    index = next(i for i in range(dlg.element_combo.count())
                 if dlg.element_combo.itemData(i) is not None
                 and dlg.element_combo.itemData(i).key == ref.key)
    dlg.element_combo.setCurrentIndex(index)
    assert dlg.selected_states() == ("Failed",)


def test_a_group_stop_names_the_member_that_matched(win):
    from types import SimpleNamespace
    from raptor.core.debug.breakpoints import BreakpointPlan
    from raptor.core.debug.refs import ElementRef
    a = ElementRef(ElementKind.BLOCK, 1, "Main_Oven", "Main_Oven")
    b = ElementRef(ElementKind.BLOCK, 2, "Standby_Oven", "Standby_Oven")
    spec = BreakpointSpec(mode=BreakpointMode.ANY_STATE, targets=(a, b),
                          state="Running")
    win._breakpoints_specs = [spec]
    plan = BreakpointPlan.from_specs([spec])
    # A level condition is seeded before it can fire; seeding it with a
    # false edge lets the next evaluation report the match.
    from raptor.core.debug.breakpoints import BreakpointRuntime
    runtime = {spec.id: BreakpointRuntime(seeded=True, last_true=False)}
    hits = plan.evaluate(
        SimpleNamespace(), {("block", 1): "Repairing", ("block", 2): "Running"},
        {("block", 1): "Repairing", ("block", 2): "Running"}, runtime)
    assert hits
    message = win._breakpoint_message(hits, SimpleNamespace(time=181.474))
    assert "Standby_Oven is Running" in message
    assert "Main_Oven +1" not in message
    assert "Repairing" not in message


def test_a_new_dialog_can_switch_to_a_group(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    dlg = BreakpointDialog(win, targets=[], all_refs=win._all_element_refs())
    index = next(i for i in range(dlg.element_combo.count())
                 if dlg.element_combo.itemData(i) is not None
                 and dlg.element_combo.itemData(i).key == ref.key)
    dlg.element_combo.setCurrentIndex(index)
    dlg._switch_to_multi()
    assert dlg._multi
    assert dlg.targets_box.isVisibleTo(dlg)
    assert not dlg.element_row.isVisibleTo(dlg)
    assert [t.id for t in dlg._targets()] == [ref.id]


def test_switching_breakpoints_off_clears_the_stop_note(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._breakpoints_panel.show_stop("Stopped at an old event")
    win._on_breakpoints_active(False)
    assert win._breakpoints_panel.stop_note.text() == ""


def test_changing_mode_keeps_the_chosen_state(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    dlg = BreakpointDialog(win, targets=[], all_refs=win._all_element_refs())
    index = next(i for i in range(dlg.element_combo.count())
                 if dlg.element_combo.itemData(i) is not None
                 and dlg.element_combo.itemData(i).key == ref.key)
    dlg.element_combo.setCurrentIndex(index)
    assert dlg.selected_states() == ("Failed",)
    dlg.mode_combo.setCurrentIndex(
        dlg.mode_combo.findData(BreakpointMode.ANY_ENTERS.value))
    assert dlg.selected_states() == ("Failed",)
    dlg.mode_combo.setCurrentIndex(
        dlg.mode_combo.findData(BreakpointMode.ENTERS.value))
    assert dlg.selected_states() == ("Failed",)
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None and spec.state == "Failed"


def test_use_several_keeps_the_chosen_state(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    dlg = BreakpointDialog(win, targets=[], all_refs=win._all_element_refs())
    index = next(i for i in range(dlg.element_combo.count())
                 if dlg.element_combo.itemData(i) is not None
                 and dlg.element_combo.itemData(i).key == ref.key)
    dlg.element_combo.setCurrentIndex(index)
    assert dlg.selected_states() == ("Failed",)
    dlg._switch_to_multi()
    assert dlg.selected_states() == ("Failed",)


def test_a_reused_id_does_not_silently_retarget(win):
    from raptor.core.debug.refs import ElementRef
    ref = _ref(win, ElementKind.BLOCK, 3)
    spec = BreakpointSpec(mode=BreakpointMode.ENTERS, targets=(ref,),
                          state="Repairing")
    win._breakpoints_specs = [spec]
    win._resolve_spec_targets(spec, {})
    assert "missing or replaced" in spec.issue
    replacement = ElementRef(ElementKind.BLOCK, ref.id, "Replacement",
                             "Replacement")
    win._resolve_spec_targets(spec, {ref.key: replacement})
    assert "missing or replaced" in spec.issue
    assert spec.targets[0].name == ref.name
    win._resolve_spec_targets(spec, {ref.key: ref})
    assert spec.issue == ""


def test_each_row_exposes_its_condition_to_assistive_tech(win):
    from PySide6.QtCore import Qt
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._persist_breakpoints(dirty=False)
    win._sync_breakpoints_panel()
    item = win._breakpoints_panel.tree.topLevelItem(0)
    text = item.data(0, Qt.ItemDataRole.AccessibleTextRole)
    assert "unnamed" in text and "enabled" in text
    assert "0 paused, 0 matched" in text


def test_duplicate_target_labels_are_disambiguated_in_the_row(win):
    from raptor.gui.ui.breakpoint_labels import summary_label
    a = _ref(win, ElementKind.BLOCK, 3)
    b = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(mode=BreakpointMode.ANY_ENTERS, targets=(a, b),
                          state="Repairing")
    text = summary_label(spec)
    assert f"[{a.id}]" in text and f"[{b.id}]" in text


def test_no_repair_blocks_hide_repair_states(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    policy = {(ElementKind.BLOCK, ref.id):
              frozenset({"Repairing", "RepHold"})}
    dlg = BreakpointDialog(win, targets=[ref], all_refs=win._all_element_refs(),
                           state_policy=policy)
    assert "Failed" in dlg.state_checks
    assert dlg.selected_states() == ("Failed",)
    assert "Repairing" not in dlg.state_checks
    assert "RepHold" not in dlg.state_checks
    assert "Failed still catches Done" in dlg.state_hint.text()


def test_repairable_blocks_keep_repair_states(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    policy = {(ElementKind.BLOCK, ref.id): frozenset()}
    dlg = BreakpointDialog(win, targets=[ref], all_refs=win._all_element_refs(),
                           state_policy=policy)
    assert "Repairing" in dlg.state_checks
    assert "RepHold" in dlg.state_checks


def test_several_states_can_be_selected(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    dlg = BreakpointDialog(win, targets=[ref], all_refs=win._all_element_refs())
    dlg.select_states(("Repairing", "RepHold", "Done"))
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None
    assert spec.effective_states() == ("Repairing", "RepHold", "Done")


def test_continue_all_runs_action_exists(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    assert win._step_continue_all_action.text() == "Continue all runs"
    assert win._step_continue_all_action.isEnabled()


def test_an_impossible_state_is_reported_before_continue(win, monkeypatch):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    monkeypatch.setattr(
        win, "_block_state_policy",
        lambda: {(ElementKind.BLOCK.value, ref.id):
                 frozenset({"Repairing", "RepHold"})})
    message = win._breakpoint_preflight()
    assert "cannot occur" in message
    assert "Failed, in repair" in message


def test_the_failed_shortcut_does_not_list_covered_states(win):
    from raptor.gui.ui.breakpoint_labels import summary_label
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Failed",
        states=("Failed", "Repairing", "RepHold", "Idle"))
    text = summary_label(spec)
    assert "Failed" in text
    assert "Repairing" not in text and "Repair hold" not in text
    assert "Idle" in text
    assert "any of" in text


def test_the_dock_marks_which_breakpoint_paused(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._on_step_continue()
    _wait(win, qapp)
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None
    assert item.font(1).bold()
    assert "Simulation paused at breakpoint" in \
        win._breakpoints_panel.stop_note.text()
    # The status bar keeps the normal event narration, not the condition.
    assert "BREAKPOINT" not in win._statusbar.currentMessage()
    assert "Simulation paused" not in win._statusbar.currentMessage()


def test_starting_another_advance_clears_the_pause_highlight(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._breakpoints_panel.show_stop("paused", matched_ids={win._breakpoints_specs[0].id})
    win._step_session = None
    win._step_sink = []
    win._on_step()
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None
    assert item.data(1, Qt.ItemDataRole.ForegroundRole) is None
    assert not item.font(1).bold()
    assert win._breakpoints_panel.stop_note.text() == ""


def test_clearing_a_pause_clears_the_highlight(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._sync_breakpoints_panel()
    win._breakpoints_panel.show_stop(
        "paused", matched_ids={win._breakpoints_specs[0].id})
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item.font(1).bold()
    win._breakpoints_panel.clear_stop()
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert not item.font(1).bold()
    assert item.data(1, Qt.ItemDataRole.ForegroundRole) is None


def test_an_event_that_resolves_at_kickoff_stops_the_first_continue(win, qapp):
    win._load_into_app(load_rbd("tests/golden/Events/input.rbd"),
                       "tests/golden/Events/input.rbd")
    win._set_exp_field("trials", 1)
    event = next(r for r in win._all_element_refs()
                 if r.kind is ElementKind.EVENT and r.name == "P=0.53")
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(event,), state="Failure")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._on_step_continue()
    _wait(win, qapp)
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert event.name in win._breakpoints_panel.stop_note.text()
    assert win._step_session is not None
    assert win._step_session.time == pytest.approx(0.0)
    assert win._breakpoint_runtime[spec.id].paused == 1


def test_an_event_kickoff_failure_stops_the_first_step(win, qapp):
    event = _load_kickoff_event(win)
    win._set_exp_field("trials", 1)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(event,), state="Failure")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._on_step()
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert event.name in win._breakpoints_panel.stop_note.text()
    assert win._step_session.time == pytest.approx(0.0)
    assert win._step_session.steps_taken == 0


def test_a_breakpoint_added_after_kickoff_does_not_retro_fire(win, qapp):
    event = _load_kickoff_event(win)
    win._set_exp_field("trials", 1)
    session = win._ensure_step_session()
    assert session is not None and session.step()
    assert session.steps_taken == 1
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(event,), state="Failure")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._on_step()
    assert event.name not in win._breakpoints_panel.stop_note.text()


def _ref(win, kind, element_id):
    return next(r for r in win._all_element_refs()
                if r.kind is kind and r.id == element_id)


def _load_kickoff_event(win, event_id=4):
    """Load the Events example with one event guaranteed to fail at t=0."""
    rbd = load_rbd("tests/golden/Events/input.rbd")
    row = next(r for r in rbd.sections["EVENT_DATA"].rows
               if int(float(r.get("ID", 0))) == event_id)
    row["failVal"] = "0.000000"
    win._load_into_app(rbd, "tests/golden/Events/input.rbd")
    win._set_exp_field("trials", 4)
    return next(r for r in win._all_element_refs()
                if r.kind is ElementKind.EVENT and r.id == event_id)


def _wait(w, qapp, seconds=20.0):
    deadline = time.monotonic() + seconds
    while w._step_continue_state is not None and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert w._step_continue_state is None


def test_breakpoint_is_saved_in_the_model_and_fires_on_continue(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        name="second block fails", mode=BreakpointMode.ENTERS,
        targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints()
    assert win._rbd.debug["breakpoints"][0]["name"] == "second block fails"
    win._on_step_continue()
    _wait(win, qapp)
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert win._step_session is not None
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None and item.text(2) != "0 / 0"
    assert win._breakpoint_runtime[spec.id].paused == 1
    assert win._breakpoints_panel.tree.topLevelItemCount() == 1


def test_global_off_keeps_definitions_but_runs_to_the_end(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = False
    win._persist_breakpoints()
    win._on_step_continue()
    _wait(win, qapp)
    assert win._breakpoints_specs
    assert "BREAKPOINT" not in win._statusbar.currentMessage()
    assert "Breakpoints off" in win._breakpoints_panel.stop_note.text()


def test_disable_one_keeps_it_in_the_list(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints()
    win._on_breakpoint_toggle(spec.id, False)
    assert win._breakpoints_specs[0].enabled is False
    assert win._rbd.debug["breakpoints"][0]["enabled"] is False


def test_dialog_builds_a_single_enters_spec(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    refs = win._all_element_refs()
    dlg = BreakpointDialog(win, targets=[], all_refs=refs)
    dlg._select_ref(ref)
    dlg._refresh_states()
    dlg.mode_combo.setCurrentIndex(
        dlg.mode_combo.findData(BreakpointMode.ENTERS))
    dlg.select_states(("Repairing",))
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None
    assert spec.mode is BreakpointMode.ENTERS
    assert spec.targets[0].id == 4
    assert spec.state == "Repairing"


def test_toggling_the_real_row_after_a_stop_is_safe(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints()
    win._on_step_continue()
    _wait(win, qapp)
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None
    item.setCheckState(0, item.checkState(0).Unchecked)
    qapp.processEvents()
    assert spec.enabled is False


def test_invalid_spec_in_a_model_loads_with_a_warning(win):
    a, b = _ref(win, ElementKind.BLOCK, 3), _ref(win, ElementKind.BLOCK, 4)
    win._rbd.debug = {"version": 1, "active": True, "breakpoints": [{
        "id": "bad", "name": "bad", "enabled": True, "mode": "enters",
        "state": "Repairing", "ignore_first": 0,
        "targets": [
            {"kind": "block", "id": a.id, "path": a.path, "name": a.name},
            {"kind": "block", "id": b.id, "path": b.path, "name": b.name}],
    }]}
    win._load_breakpoints_from_model()
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None
    assert "applies to one element" in item.toolTip(1)


def test_multi_target_dialog_defaults_to_any_enters(win):
    refs = [_ref(win, ElementKind.BLOCK, 3), _ref(win, ElementKind.BLOCK, 4)]
    dlg = BreakpointDialog(win, targets=refs, all_refs=win._all_element_refs())
    assert BreakpointMode(str(dlg.mode_combo.currentData())) is \
        BreakpointMode.ANY_ENTERS
    assert "Repairing" in dlg.state_checks
    dlg.select_states(("Repairing",))
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None and len(spec.targets) == 2


def test_breakpoint_edit_stays_unsaved_after_an_undo_clean(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._persist_breakpoints()
    assert win._has_unsaved_changes()
    win._dirty = False          # what an undo back to clean does
    assert win._has_unsaved_changes()


def test_continue_action_follows_a_model_loaded_with_breakpoints(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    from raptor.core.debug import store
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._rbd.debug = store.to_dict([spec], active=True)
    win._load_breakpoints_from_model()
    assert win._step_continue_action.isEnabled()
    win._rbd.debug = {}
    win._load_breakpoints_from_model()
    assert not win._step_continue_action.isEnabled()


def test_all_off_keeps_continue_and_runs_to_the_end(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = False
    win._persist_breakpoints()
    win._refresh_commands()
    assert win._step_continue_action.isEnabled()


def test_a_missing_target_is_reported_and_blocks_continue(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    missing = ref.__class__(ref.kind, 999, "gone", "gone")
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(missing,), state="Repairing")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._refresh_breakpoint_targets()
    assert spec.issue
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert "missing or replaced element" in item.toolTip(1)
    assert not win._step_continue_action.isEnabled()


def test_step_stops_at_a_dock_breakpoint(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints()
    win._step_session = None
    win._step_sink = []
    for _ in range(500):
        win._on_step()
        if "Simulation paused at breakpoint" in (
                win._breakpoints_panel.stop_note.text()):
            break
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert "BREAKPOINT" not in win._statusbar.currentMessage()
    assert win._step_session is not None
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None and item.text(2) != "0 / 0"


def test_the_panel_locks_while_a_run_is_in_progress(win):
    from raptor.gui.commands import AppState
    win._refresh_commands(AppState(model_open=True, has_file=True,
                                   valid=True, run="sync"))
    assert not win._breakpoints_panel.add_button.isEnabled()
    assert "locked" in win._breakpoints_panel.note.text()
    win._refresh_commands()
    assert win._breakpoints_panel.add_button.isEnabled()


def test_an_unnamed_breakpoint_keeps_deriving_its_name(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    from raptor.core.debug import store
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._rbd.debug = store.to_dict([spec], active=True)
    win._load_breakpoints_from_model()
    assert win._breakpoints_specs[0].name == ""
    win._breakpoints_specs[0].state = "Done"
    win._breakpoints_specs[0].states = ("Done",)
    assert win._breakpoints_specs[0].default_name().endswith("enters Done")


def test_delete_asks_before_removing(win, monkeypatch):
    ref = _ref(win, ElementKind.BLOCK, 4)
    from raptor.gui.ui import dialogs
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")
    win._breakpoints_specs = [spec]
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: False)
    win._on_breakpoint_delete(spec.id)
    assert win._breakpoints_specs == [spec]


def test_switching_everything_off_persists_with_no_definitions(win):
    win._breakpoints_specs = []
    win._on_breakpoints_active(False)
    assert win._rbd.debug["active"] is False
    win._load_breakpoints_from_model()
    assert win._breakpoints_active is False


def test_a_new_breakpoint_starts_with_no_element(win):
    dlg = BreakpointDialog(win, targets=[], all_refs=win._all_element_refs())
    assert dlg.element_combo.currentData() is None
    assert dlg.element_combo.isVisibleTo(dlg)
    assert not dlg.targets_list.isVisibleTo(dlg)
    dlg._accept()
    assert dlg.result_spec() is None
    assert "choose at least one element" in dlg.error.text()


def test_continue_limits_names_the_display_unit(win):
    from raptor.gui.ui.advance_dialog import ContinueLimitsDialog
    dlg = ContinueLimitsDialog(win, units="minutes", current_time=10.0)
    assert "minutes" in dlg.time_box.text()
    assert "scheduler entries" in dlg.entries_box.text()


def test_a_disabled_definition_does_not_enable_continue(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        enabled=False, mode=BreakpointMode.ENTERS, targets=(ref,),
        state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    assert not win._step_continue_action.isEnabled()


def test_state_labels_use_the_canvas_vocabulary_for_every_kind():
    from raptor.gui.ui.breakpoint_labels import state_label, state_pairs
    assert state_label(ElementKind.BLOCK, "Repairing") == "Failed, in repair"
    assert state_label(ElementKind.BLOCK, "RepHold") == "Repair hold"
    assert state_label(ElementKind.NODE, "Down") == "Bad"
    assert state_label(ElementKind.HIER, "AllUp") == "Good"
    assert state_label(ElementKind.EVENT, "Armed") == "Armed"
    assert state_label(ElementKind.LINK, "LinkDown") == "Link down"
    assert ("Repairing" in [token for _, token in state_pairs(
        ElementKind.BLOCK)])


class _FakeDialog:
    DialogCode = __import__("PySide6.QtWidgets", fromlist=["QDialog"]).QDialog.DialogCode

    def __init__(self, _parent, *, spec=None, targets=None, all_refs=None,
                 state_policy=None):
        source = (spec.targets[0] if spec is not None and spec.targets
                  else (targets or [None])[0])
        self._result = BreakpointSpec(
            id=(spec.id if spec is not None else ""),
            mode=BreakpointMode.ENTERS, targets=(source,), state="Done") \
            if source is not None else None

    def result_spec(self):
        return self._result


def test_add_and_edit_through_the_dialog(win, monkeypatch):
    from PySide6.QtWidgets import QDialog
    import raptor.gui.ui.breakpoint_mixin as bp
    from raptor.gui.ui import modality
    monkeypatch.setattr(bp, "BreakpointDialog", _FakeDialog)
    monkeypatch.setattr(modality, "exec_dialog",
                        lambda _dlg: QDialog.DialogCode.Accepted)
    win._on_canvas_breakpoint_requested("block", 4)
    assert len(win._breakpoints_specs) == 1
    assert win._breakpoints_specs[0].targets[0].id == 4
    bid = win._breakpoints_specs[0].id
    win._on_breakpoint_edit(bid)
    assert win._breakpoints_specs[0].state == "Done"
    assert win._breakpoints_panel.selected_id() == bid


def test_a_duplicate_name_keeps_the_preselected_element(win):
    refs = win._all_element_refs()
    dupes = [r for r in refs
             if r.kind is ElementKind.BLOCK and r.name == "unnamed"]
    assert len(dupes) >= 2
    second = dupes[1]
    dlg = BreakpointDialog(win, targets=[second], all_refs=refs)
    text = dlg.element_combo.currentText()
    assert f"[{second.id}]" in text
    dlg.element_combo.lineEdit().editingFinished.emit()
    assert dlg._targets()[0].id == second.id
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None and spec.targets[0].id == second.id


def test_pre_write_persist_does_not_clear_a_breakpoint_edit(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._persist_breakpoints()
    win._dirty = False          # an undo back to the saved model
    win._persist_breakpoints(dirty=False)   # what a save does before writing
    assert win._has_unsaved_changes()
    win._debug_dirty = False


def test_the_breakpoints_dock_lives_with_the_model_explorer(win):
    win._show_breakpoints_dock()
    assert win.dockWidgetArea(win._breakpoints_dock) == \
        Qt.DockWidgetArea.LeftDockWidgetArea
    assert win._breakpoints_dock in win.tabifiedDockWidgets(
        win._explorer_dock)


def test_the_breakpoints_action_opens_and_closes_the_dock(win, qapp):
    win._breakpoints_dock.hide()
    qapp.processEvents()
    win._breakpoints_action.trigger()
    qapp.processEvents()
    assert win._breakpoints_action.isChecked()
    assert win._breakpoints_dock.isVisible()
    win._breakpoints_action.trigger()
    qapp.processEvents()
    assert not win._breakpoints_action.isChecked()


def test_the_locked_panel_still_scrolls_and_keeps_its_counters(win, qapp):
    from raptor.gui.commands import AppState
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")] * 12
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._sync_breakpoints_panel()
    win._refresh_commands(AppState(model_open=True, has_file=True,
                                   valid=True, run="sync"))
    assert win._breakpoints_panel.tree.isEnabled()
    assert not win._breakpoints_panel.add_button.isEnabled()
    assert win._breakpoints_panel.tree.topLevelItemCount() == 12
    win._refresh_commands()


def test_a_multi_target_breakpoint_can_add_and_remove_targets(win):
    refs = [_ref(win, ElementKind.BLOCK, 3), _ref(win, ElementKind.BLOCK, 4)]
    dlg = BreakpointDialog(win, targets=refs, all_refs=win._all_element_refs())
    assert len(dlg._targets()) == 2
    dlg.targets_list.setCurrentRow(1)
    dlg._remove_target()
    assert len(dlg._targets()) == 1
    dlg._add_target(refs[1])
    assert len(dlg._targets()) == 2


def test_a_mixed_selection_uses_any_change_and_explains_state(win):
    refs = [_ref(win, ElementKind.BLOCK, 4),
            _ref(win, ElementKind.NODE, next(
                r.id for r in win._all_element_refs()
                if r.kind is ElementKind.NODE))]
    dlg = BreakpointDialog(win, targets=refs, all_refs=win._all_element_refs())
    assert BreakpointMode(str(dlg.mode_combo.currentData())) is \
        BreakpointMode.ANY_CHANGES
    assert not dlg.state_checks
    assert dlg.state_hint.isVisibleTo(dlg)
    assert "common state" in dlg.state_hint.text()


def test_a_state_token_inside_an_element_name_is_not_rewritten():
    from raptor.core.debug.refs import ElementRef
    from raptor.gui.ui.breakpoint_labels import summary_label
    ref = ElementRef(ElementKind.NODE, 1, "Downstream", "Downstream")
    spec = BreakpointSpec(mode=BreakpointMode.ENTERS, targets=(ref,),
                          state="Down")
    text = summary_label(spec)
    assert "Downstream" in text
    assert "Badstream" not in text


def test_choosing_a_block_sets_the_usual_default_state(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    dlg = BreakpointDialog(win, targets=[], all_refs=win._all_element_refs())
    index = next(i for i in range(dlg.element_combo.count())
                 if dlg.element_combo.itemData(i) is not None
                 and dlg.element_combo.itemData(i).key == ref.key)
    dlg.element_combo.setCurrentIndex(index)
    assert dlg.selected_states() == ("Failed",)


def test_a_group_stop_names_the_member_that_matched(win):
    from types import SimpleNamespace
    from raptor.core.debug.breakpoints import BreakpointPlan
    from raptor.core.debug.refs import ElementRef
    a = ElementRef(ElementKind.BLOCK, 1, "Main_Oven", "Main_Oven")
    b = ElementRef(ElementKind.BLOCK, 2, "Standby_Oven", "Standby_Oven")
    spec = BreakpointSpec(mode=BreakpointMode.ANY_STATE, targets=(a, b),
                          state="Running")
    win._breakpoints_specs = [spec]
    plan = BreakpointPlan.from_specs([spec])
    # A level condition is seeded before it can fire; seeding it with a
    # false edge lets the next evaluation report the match.
    from raptor.core.debug.breakpoints import BreakpointRuntime
    runtime = {spec.id: BreakpointRuntime(seeded=True, last_true=False)}
    hits = plan.evaluate(
        SimpleNamespace(), {("block", 1): "Repairing", ("block", 2): "Running"},
        {("block", 1): "Repairing", ("block", 2): "Running"}, runtime)
    assert hits
    message = win._breakpoint_message(hits, SimpleNamespace(time=181.474))
    assert "Standby_Oven is Running" in message
    assert "Main_Oven +1" not in message
    assert "Repairing" not in message


def test_a_new_dialog_can_switch_to_a_group(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    dlg = BreakpointDialog(win, targets=[], all_refs=win._all_element_refs())
    index = next(i for i in range(dlg.element_combo.count())
                 if dlg.element_combo.itemData(i) is not None
                 and dlg.element_combo.itemData(i).key == ref.key)
    dlg.element_combo.setCurrentIndex(index)
    dlg._switch_to_multi()
    assert dlg._multi
    assert dlg.targets_box.isVisibleTo(dlg)
    assert not dlg.element_row.isVisibleTo(dlg)
    assert [t.id for t in dlg._targets()] == [ref.id]


def test_switching_breakpoints_off_clears_the_stop_note(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._breakpoints_panel.show_stop("Stopped at an old event")
    win._on_breakpoints_active(False)
    assert win._breakpoints_panel.stop_note.text() == ""


def test_changing_mode_keeps_the_chosen_state(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    dlg = BreakpointDialog(win, targets=[], all_refs=win._all_element_refs())
    index = next(i for i in range(dlg.element_combo.count())
                 if dlg.element_combo.itemData(i) is not None
                 and dlg.element_combo.itemData(i).key == ref.key)
    dlg.element_combo.setCurrentIndex(index)
    assert dlg.selected_states() == ("Failed",)
    dlg.mode_combo.setCurrentIndex(
        dlg.mode_combo.findData(BreakpointMode.ANY_ENTERS.value))
    assert dlg.selected_states() == ("Failed",)
    dlg.mode_combo.setCurrentIndex(
        dlg.mode_combo.findData(BreakpointMode.ENTERS.value))
    assert dlg.selected_states() == ("Failed",)
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None and spec.state == "Failed"


def test_use_several_keeps_the_chosen_state(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    dlg = BreakpointDialog(win, targets=[], all_refs=win._all_element_refs())
    index = next(i for i in range(dlg.element_combo.count())
                 if dlg.element_combo.itemData(i) is not None
                 and dlg.element_combo.itemData(i).key == ref.key)
    dlg.element_combo.setCurrentIndex(index)
    assert dlg.selected_states() == ("Failed",)
    dlg._switch_to_multi()
    assert dlg.selected_states() == ("Failed",)


def test_a_reused_id_does_not_silently_retarget(win):
    from raptor.core.debug.refs import ElementRef
    ref = _ref(win, ElementKind.BLOCK, 3)
    spec = BreakpointSpec(mode=BreakpointMode.ENTERS, targets=(ref,),
                          state="Repairing")
    win._breakpoints_specs = [spec]
    win._resolve_spec_targets(spec, {})
    assert "missing or replaced" in spec.issue
    replacement = ElementRef(ElementKind.BLOCK, ref.id, "Replacement",
                             "Replacement")
    win._resolve_spec_targets(spec, {ref.key: replacement})
    assert "missing or replaced" in spec.issue
    assert spec.targets[0].name == ref.name
    win._resolve_spec_targets(spec, {ref.key: ref})
    assert spec.issue == ""


def test_each_row_exposes_its_condition_to_assistive_tech(win):
    from PySide6.QtCore import Qt
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._persist_breakpoints(dirty=False)
    win._sync_breakpoints_panel()
    item = win._breakpoints_panel.tree.topLevelItem(0)
    text = item.data(0, Qt.ItemDataRole.AccessibleTextRole)
    assert "unnamed" in text and "enabled" in text
    assert "0 paused, 0 matched" in text


def test_duplicate_target_labels_are_disambiguated_in_the_row(win):
    from raptor.gui.ui.breakpoint_labels import summary_label
    a = _ref(win, ElementKind.BLOCK, 3)
    b = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(mode=BreakpointMode.ANY_ENTERS, targets=(a, b),
                          state="Repairing")
    text = summary_label(spec)
    assert f"[{a.id}]" in text and f"[{b.id}]" in text


def test_no_repair_blocks_hide_repair_states(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    policy = {(ElementKind.BLOCK, ref.id):
              frozenset({"Repairing", "RepHold"})}
    dlg = BreakpointDialog(win, targets=[ref], all_refs=win._all_element_refs(),
                           state_policy=policy)
    assert "Failed" in dlg.state_checks
    assert dlg.selected_states() == ("Failed",)
    assert "Repairing" not in dlg.state_checks
    assert "RepHold" not in dlg.state_checks
    assert "Failed still catches Done" in dlg.state_hint.text()


def test_repairable_blocks_keep_repair_states(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    policy = {(ElementKind.BLOCK, ref.id): frozenset()}
    dlg = BreakpointDialog(win, targets=[ref], all_refs=win._all_element_refs(),
                           state_policy=policy)
    assert "Repairing" in dlg.state_checks
    assert "RepHold" in dlg.state_checks


def test_several_states_can_be_selected(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    dlg = BreakpointDialog(win, targets=[ref], all_refs=win._all_element_refs())
    dlg.select_states(("Repairing", "RepHold", "Done"))
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None
    assert spec.effective_states() == ("Repairing", "RepHold", "Done")


def test_continue_all_runs_action_exists(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    assert win._step_continue_all_action.text() == "Continue all runs"
    assert win._step_continue_all_action.isEnabled()


def test_an_impossible_state_is_reported_before_continue(win, monkeypatch):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    monkeypatch.setattr(
        win, "_block_state_policy",
        lambda: {(ElementKind.BLOCK.value, ref.id):
                 frozenset({"Repairing", "RepHold"})})
    message = win._breakpoint_preflight()
    assert "cannot occur" in message
    assert "Failed, in repair" in message


def test_the_failed_shortcut_does_not_list_covered_states(win):
    from raptor.gui.ui.breakpoint_labels import summary_label
    ref = _ref(win, ElementKind.BLOCK, 4)
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Failed",
        states=("Failed", "Repairing", "RepHold", "Idle"))
    text = summary_label(spec)
    assert "Failed" in text
    assert "Repairing" not in text and "Repair hold" not in text
    assert "Idle" in text
    assert "any of" in text


def test_the_dock_marks_which_breakpoint_paused(win, qapp):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._on_step_continue()
    _wait(win, qapp)
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None
    assert item.font(1).bold()
    assert "Simulation paused at breakpoint" in \
        win._breakpoints_panel.stop_note.text()
    # The status bar keeps the normal event narration, not the condition.
    assert "BREAKPOINT" not in win._statusbar.currentMessage()
    assert "Simulation paused" not in win._statusbar.currentMessage()


def test_starting_another_advance_clears_the_pause_highlight(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._breakpoints_panel.show_stop("paused", matched_ids={win._breakpoints_specs[0].id})
    win._step_session = None
    win._step_sink = []
    win._on_step()
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None
    assert item.data(1, Qt.ItemDataRole.ForegroundRole) is None
    assert not item.font(1).bold()
    assert win._breakpoints_panel.stop_note.text() == ""


def test_clearing_a_pause_clears_the_highlight(win):
    ref = _ref(win, ElementKind.BLOCK, 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._sync_breakpoints_panel()
    win._breakpoints_panel.show_stop(
        "paused", matched_ids={win._breakpoints_specs[0].id})
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item.font(1).bold()
    win._breakpoints_panel.clear_stop()
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert not item.font(1).bold()
    assert item.data(1, Qt.ItemDataRole.ForegroundRole) is None


def test_an_event_that_resolves_at_kickoff_stops_the_first_continue(win, qapp):
    win._load_into_app(load_rbd("tests/golden/Events/input.rbd"),
                       "tests/golden/Events/input.rbd")
    win._set_exp_field("trials", 1)
    event = next(r for r in win._all_element_refs()
                 if r.kind is ElementKind.EVENT and r.name == "P=0.53")
    spec = BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(event,), state="Failure")
    win._breakpoints_specs = [spec]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._on_step_continue()
    _wait(win, qapp)
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert event.name in win._breakpoints_panel.stop_note.text()
    assert win._step_session is not None
    assert win._step_session.time == pytest.approx(0.0)
    assert win._breakpoint_runtime[spec.id].paused == 1


def test_an_event_kickoff_failure_stops_the_first_step(win, qapp):
    event = _load_kickoff_event(win)
    win._set_exp_field("trials", 1)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(event,), state="Failure")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._on_step()
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert event.name in win._breakpoints_panel.stop_note.text()
    assert win._step_session.time == pytest.approx(0.0)
    assert win._step_session.steps_taken == 0


def test_a_breakpoint_added_after_kickoff_does_not_retro_fire(win, qapp):
    event = _load_kickoff_event(win)
    win._set_exp_field("trials", 1)
    session = win._ensure_step_session()
    assert session is not None and session.step()
    assert session.steps_taken == 1
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(event,), state="Failure")]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._on_step()
    assert event.name not in win._breakpoints_panel.stop_note.text()


def test_continue_all_runs_stops_at_a_later_run_kickoff_event(win, qapp):
    event = _load_kickoff_event(win)
    win._set_exp_field("trials", 4)
    win._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(event,), state="Failure",
        ignore_first=1)]
    win._breakpoints_active = True
    win._persist_breakpoints(dirty=False)
    win._refresh_commands()
    win._on_step_continue(cross_runs=True)
    _wait(win, qapp, 40.0)
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert event.name in win._breakpoints_panel.stop_note.text()
    assert win._step_session.run_index + 1 == 2
    assert win._step_session.time == pytest.approx(0.0)
