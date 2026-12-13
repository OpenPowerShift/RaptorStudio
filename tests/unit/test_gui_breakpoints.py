"""GUI breakpoint dock and Continue integration for the structured phase-1 API."""
from __future__ import annotations

import time

import pytest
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
    w.close()


def _ref(win, kind, element_id):
    return next(r for r in win._all_element_refs()
                if r.kind is kind and r.id == element_id)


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
    assert "BREAKPOINT" in win._statusbar.currentMessage()
    assert win._step_session is not None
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
    refs = win._all_element_refs()
    dlg = BreakpointDialog(win, targets=[], all_refs=refs)
    ref = _ref(win, ElementKind.BLOCK, 4)
    dlg._select_ref(ref)
    dlg._refresh_states()
    dlg.mode_combo.setCurrentIndex(
        dlg.mode_combo.findData(BreakpointMode.ENTERS))
    dlg.state_combo.setCurrentText("Repairing")
    dlg._accept()
    spec = dlg.result_spec()
    assert spec is not None
    assert spec.mode is BreakpointMode.ENTERS
    assert spec.targets[0].id == 4
    assert spec.state == "Repairing"
