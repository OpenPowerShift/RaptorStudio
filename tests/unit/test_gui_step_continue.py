"""Debug > Continue: run a stepped session at full speed to the breakpoint.

The breakpoint used to be a modifier on bounded Step/Next Time/Multi
commands only; Continue is the missing "run until it fires" verb.
"""
from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication

from raptor.core.debug.breakpoints import BreakpointMode, BreakpointSpec
from raptor.core.debug.refs import ElementKind
from raptor.gui.commands import PREDICATES, AppState
from raptor.gui.ui.step_mixin import _advance_session

pytestmark = pytest.mark.gui

MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.main_window import MainWindow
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


def _wait_for_continue(w, qapp, seconds=20.0):
    deadline = time.monotonic() + seconds
    while w._step_continue_state is not None \
            and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert w._step_continue_state is None, "Continue never finished"


def _arm_breakpoint(w, block_id=4):
    ref = next(r for r in w._all_element_refs()
               if r.kind is ElementKind.BLOCK and r.id == block_id)
    w._breakpoints_specs = [BreakpointSpec(
        mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")]
    w._breakpoints_active = True
    w._persist_breakpoints(dirty=False)
    w._refresh_commands()


def _hold_until_stopped(monkeypatch):
    """Replace the worker with one that waits for Stop, so the Stop and
    discard paths can be exercised without racing a fast engine."""
    import raptor.gui.ui.step_mixin as step_mod
    from raptor.core.debug.advance import AdvanceResult

    def held(session, policy, on_step=None):
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if policy.stop_event is not None and policy.stop_event.is_set():
                break
            time.sleep(0.005)
        return AdvanceResult(
            "cancelled", runtime=policy.runtime, time=session.time,
            run=session.run_index + 1, entries=0)

    monkeypatch.setattr(step_mod, "advance", held)


def test_continue_is_the_breakpoint_starter():
    state = AppState(model_open=True, valid=True, breakpoint_selected=False)
    assert not PREDICATES["can_continue_step"](state)
    assert PREDICATES["can_continue_step"](
        AppState(model_open=True, valid=True, breakpoint_selected=True))


def test_the_advance_loop_stops_before_stepping_when_asked():
    class _Block:
        id = 1
        op_status = "running"

    class _Session:
        time = 0.0
        blocks = [_Block()]
        logs = []

        def step(self):
            raise AssertionError("Stop was requested before the first event")

    outcome, _prev, _lines, _hits = _advance_session(
        _Session(), should_stop=lambda: True)
    assert outcome == "stopped"


def test_continue_runs_to_the_breakpoint_and_leaves_the_session_open(win, qapp):
    # The second block (id 4) first fails at t = 0.925 in this golden run.
    _arm_breakpoint(win)
    assert win._step_continue_action.isEnabled()
    win._step_continue_action.trigger()
    _wait_for_continue(win, qapp)
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert win._step_session is not None, "Continue discarded the session"
    assert win._step_session.time > 0
    assert win._step_continue_action.isEnabled(), \
        "Continue should be ready to resume after a breakpoint"
    # The breakpoint is a one-shot transition: resume and it fires again
    # when the block has repaired and failed once more.
    first = win._step_session.time
    win._step_continue_action.trigger()
    _wait_for_continue(win, qapp)
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert win._step_session.time > first


def test_continue_is_disabled_without_a_breakpoint(win):
    win._breakpoints_specs = []
    win._breakpoints_active = True
    win._persist_breakpoints()
    assert not win._step_continue_action.isEnabled()
    assert "breakpoint" in win._step_continue_action.toolTip()


def test_continue_stays_locked_while_it_presents_the_result(win, qapp,
                                                            monkeypatch):
    """A command queued behind the click that started Continue must not
    get at the session while the poll is still painting it."""
    _arm_breakpoint(win)
    seen = []
    real = win._refresh_live_step_view

    def presenting(session, *, pump=True):
        seen.append((win._step_continue_presenting,
                     win._run_in_progress,
                     win._step_continue_action.isEnabled()))
        win._on_step_continue()   # a second Continue, directly
        win._on_step()            # a queued Step
        return real(session, pump=pump)

    monkeypatch.setattr(win, "_refresh_live_step_view", presenting)
    win._on_step_continue()
    _wait_for_continue(win, qapp)
    assert seen, "the Continue result was never presented"
    presenting_now, run_locked, continue_enabled = seen[0]
    assert presenting_now is True
    assert run_locked is True
    assert continue_enabled is False
    assert win._step_continue_state is None
    assert win._step_session is not None


def test_stop_pauses_continue_and_keeps_the_session(win, qapp, monkeypatch):
    _hold_until_stopped(monkeypatch)
    _arm_breakpoint(win)
    win._on_step_continue()
    qapp.processEvents()
    assert win._step_continue_state is not None
    win._stop_run_action.trigger()
    _wait_for_continue(win, qapp)
    assert "Debug run paused" in win._statusbar.currentMessage()
    assert win._step_session is not None
    assert win._step_continue_action.isEnabled()


def test_discarding_continue_ends_the_session_and_unlocks(win, qapp,
                                                          monkeypatch):
    _hold_until_stopped(monkeypatch)
    _arm_breakpoint(win)
    win._on_step_continue()
    qapp.processEvents()
    win._invalidate_step_session()
    _wait_for_continue(win, qapp)
    assert win._step_session is None
    assert win._run_in_progress is False
    assert win._step_action.isEnabled()


def test_a_silent_wake_still_evaluates_breakpoints():
    from raptor.core.debug.breakpoints import (
        BreakpointMode, BreakpointPlan, BreakpointSpec, runtime_for)
    from raptor.core.debug.refs import ElementKind, ElementRef
    from raptor.core.model import BlockStatus

    class _Block:
        id = 1
        op_status = BlockStatus.RUNNING

    class _Model:
        blocks_by_id = {1: _Block()}

    class _SilentSession:
        time = 0.0
        blocks = [_Block()]
        logs: list[str] = []

        def __init__(self):
            self.model = _Model()
            self.blocks = self.model.blocks_by_id and list(
                self.model.blocks_by_id.values())

        def step(self):
            self.time += 1
            self.blocks[0].op_status = BlockStatus.REPAIRING
            return True      # no log line: a silent calendar wake

    plan = BreakpointPlan.from_specs([BreakpointSpec(
        mode=BreakpointMode.ENTERS,
        targets=(ElementRef(ElementKind.BLOCK, 1, "A", "A"),),
        state="Repairing")])
    outcome, _prev, _lines, hits = _advance_session(
        _SilentSession(), plan=plan, runtime=runtime_for(plan))
    assert outcome == "breakpoint"
    assert hits and hits[0].paused == 1


def test_running_continue_uses_the_normal_run_display(win, qapp, monkeypatch):
    """While Continue advances, the status bar keeps the normal run clock
    and progress; it does not switch to a debug-specific status line."""
    _hold_until_stopped(monkeypatch)
    _arm_breakpoint(win)
    win._ribbon.select_page("Model")
    debug_page = win._debug_page_index
    win._on_step_continue()
    qapp.processEvents()
    assert win._step_continue_state is not None
    assert win._ribbon.tab_bar.currentIndex() != debug_page
    assert win._breakpoints_dock.isHidden()
    assert win._breakpoints_panel.stop_note.text() == ""
    assert "Debug run" not in win._statusbar.currentMessage()
    assert "Running (1 core)" in win._run_clock.text()
    assert "Run 1 of 1" in win._run_clock.text()
    assert "t = " in win._run_clock.text()
    assert not win._run_clock.isHidden()
    assert not win._run_progress.isHidden()
    assert win._run_progress.value() == 0
    win._stop_run_action.trigger()
    _wait_for_continue(win, qapp)


def test_continue_switches_to_breakpoint_display_only_when_it_fires(
        win, qapp):
    _arm_breakpoint(win)
    win._ribbon.select_page("Model")
    debug_page = win._debug_page_index
    win._on_step_continue()
    _wait_for_continue(win, qapp)
    assert "Simulation paused at breakpoint" in (
        win._breakpoints_panel.stop_note.text())
    assert not win._breakpoints_dock.isHidden()
    assert win._ribbon.tab_bar.currentIndex() == debug_page
    assert win._run_progress.isHidden()
    assert win._run_clock.isHidden()
    item = win._breakpoints_panel.tree.topLevelItem(0)
    assert item is not None and item.font(1).bold()


def test_stop_pause_also_brings_up_the_breakpoint_presentation(
        win, qapp, monkeypatch):
    _hold_until_stopped(monkeypatch)
    _arm_breakpoint(win)
    win._ribbon.select_page("Model")
    win._on_step_continue()
    qapp.processEvents()
    assert win._breakpoints_dock.isHidden()
    win._stop_run_action.trigger()
    _wait_for_continue(win, qapp)
    assert "Debug run paused" in win._statusbar.currentMessage()
    assert not win._breakpoints_dock.isHidden()
    assert win._ribbon.tab_bar.currentIndex() == win._debug_page_index
    assert win._run_progress.isHidden()
