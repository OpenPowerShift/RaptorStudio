"""An animated run works on a worker thread, and debug Continue follows
Animate and its speed (issues #861 and #862).

The window handles events the whole time, whatever the speed; Stop, Pause and
a new speed end the delay between two events; and the results are those of
the engine on its own.
"""
from __future__ import annotations

import random
import threading
import time

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.main_window import MainWindow
from tests.unit.test_gui_step_continue import _arm_breakpoint, _wait_for_continue

pytestmark = pytest.mark.gui

MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"
#: A delay no test can sit out.
LONG = 2.0


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp, monkeypatch):
    monkeypatch.setattr(MainWindow, "_confirm_long_batch",
                        lambda self, n: True)
    monkeypatch.setattr(MainWindow, "_maybe_save_before_run",
                        lambda self: True)
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    w._load_into_app(load_rbd(MODEL), MODEL)
    w._live_sim_action.setChecked(True)
    qapp.processEvents()
    w._set_exp_field("trials", 3)
    w._dirty = False
    yield w
    if w._step_continue_state is not None:
        w._discard_step_continue()
        w._wait_step_continue(10.0)
    w._run_in_progress = False
    w._dirty = False
    w._debug_dirty = False
    w.close()


class _During:
    """Call `action(run)` on the window's thread once `ready(run)` holds
    for the animated run in progress."""

    def __init__(self, win, action, ready=lambda run: run._latest is not None):
        self.win, self.action, self.ready = win, action, ready
        self.at: float | None = None
        self.timer = QTimer()
        self.timer.timeout.connect(self._look)
        self.timer.start(2)

    def _look(self):
        run = self.win._foreground_run
        if run is not None and self.ready(run):
            self.timer.stop()
            self.at = time.monotonic()
            self.action(run)


def _noting_the_thread(threads, real):
    def spy(*a, **k):
        threads.append(threading.get_ident())
        return real(*a, **k)
    return spy


def _logs(win):
    return [list(run) for run in win._results._event_logs]


def _engine_logs(win, runs):
    logs, _eor, _fin = run_simulation_with_reports(
        win._model_for_engine(copy=True), num_runs=runs,
        seed=win._last_run_seed or None)
    return [list(run) for run in logs]


# -- the animated run ----------------------------------------------------------
def test_the_engine_runs_off_the_window_thread_and_qt_stays_on_it(
        win, monkeypatch):
    from raptor.gui.ui import run_mixin
    window_thread = threading.get_ident()
    engine, drawn = [], []
    real_engine = run_mixin.run_simulation_with_reports

    def engine_spy(*a, **k):
        engine.append(threading.get_ident())
        return real_engine(*a, **k)

    monkeypatch.setattr(run_mixin, "run_simulation_with_reports", engine_spy)
    for owner, name in (
            (win._diagram_dock.view, "update_live_states"),
            (win, "_show_run_clock"), (win, "_update_status_summary"),
            (win, "_update_phase_labels"), (win, "_update_system_swatch"),
            (win, "_report_stage_progress"), (win, "_effective_event_delay"),
            (win, "_effective_run_interval"), (win, "_dev_options"),
            (win._results, "show_live_overview"),
            (win._results, "show_partial")):
        monkeypatch.setattr(owner, name, _noting_the_thread(
            drawn, getattr(owner, name)))
    win._set_speed(0.002)
    win._on_run()
    assert engine and engine[0] != window_thread
    assert drawn and set(drawn) == {window_thread}


@pytest.mark.parametrize("speed", [None, 0.001])
def test_an_animated_run_gives_the_engines_own_results(win, speed):
    win._set_speed(speed)
    win._on_run()
    assert len(win._results._report_data) == 3
    assert _logs(win) == _engine_logs(win, 3)


def test_events_are_handled_during_the_delay_and_stop_ends_it(win):
    win._set_speed(LONG)
    turns = []
    probe = QTimer()
    probe.timeout.connect(lambda: turns.append(time.monotonic()))
    probe.start(5)
    during = _During(win, lambda run: QTimer.singleShot(
        300, win._stop_run_action.trigger))
    win._on_run()
    ended = time.monotonic()
    probe.stop()
    assert during.at is not None
    assert ended - during.at < LONG, "Stop waited for the delay"
    assert len([t for t in turns if t >= during.at]) > 15
    assert not win._run_in_progress and win._run_action.isEnabled()


def test_escape_stops_an_animated_run_whose_speed_was_set(win):
    """Setting a speed used to mark a background run as going, so Stop and
    Esc spoke to that one and the animated run went on."""
    win._set_speed(LONG)
    during = _During(win, lambda run: (win._handle_escape(),
                                       win._handle_escape()))
    win._on_run()
    assert time.monotonic() - during.at < LONG
    assert not win._run_in_progress


def test_a_speed_change_ends_the_delay_in_progress(win):
    win._set_speed(LONG)
    during = _During(win, lambda run: win._speed_reset_max.trigger())
    win._on_run()
    assert len(win._results._report_data) == 3
    assert during.at is not None
    assert _logs(win) == _engine_logs(win, 3)


def test_animate_off_and_on_again_mid_run(win):
    """Off: no delay any more. On: the speed set applies again."""
    win._set_speed(LONG)
    seen = {}

    def off(run):
        win._live_sim_action.setChecked(False)
        seen["before"] = run.gate.delay

    def on(run):
        seen["off"] = run.gate.delay
        win._live_sim_action.setChecked(True)
        QTimer.singleShot(150, lambda: seen.update(on=run.gate.delay))
        QTimer.singleShot(200, win._stop_run_action.trigger)

    first = _During(win, off)
    second = _During(win, on, lambda run: run.gate.delay == 0.0)
    win._set_exp_field("trials", 2000)
    win._on_run()
    assert first.at and second.at
    assert seen == {"before": LONG, "off": 0.0, "on": LONG}


def test_a_level_change_during_the_delay_is_immediate_and_parked(win):
    win._set_speed(LONG)
    parked = []

    def change(run):
        view = win._diagram_dock.view
        real = view._rebuild_scene
        view._rebuild_scene = lambda: (parked.append(run.gate.parked),
                                       real())[1]
        view.go_home()
        del view._rebuild_scene
        parked.append(time.monotonic() - during.at)
        win._stop_run_action.trigger()

    during = _During(win, change)
    win._on_run()
    assert parked[0] is True and parked[1] < LONG


def test_stop_keeps_the_finished_runs(win):
    win._set_exp_field("trials", 2000)
    win._set_speed(None)
    during = _During(win, lambda run: win._stop_run_action.trigger(),
                     lambda run: run.runs_done >= 2)
    win._on_run()
    assert during.at is not None
    kept = len(win._results._report_data)
    assert 2 <= kept < 2000
    assert win._statusbar.currentMessage().startswith("Stopped")
    assert _logs(win)[:2] == _engine_logs(win, 2)


def test_an_edit_during_an_animated_run_is_reverted_and_the_run_goes_on(
        win, monkeypatch):
    from raptor.gui.ui import edit_guard_mixin
    monkeypatch.setattr(edit_guard_mixin.i18n, "exec_translated",
                        lambda box: 0)
    view = win._diagram_dock.view
    block = min(view.blocks)
    before = list(view.blocks[block].fail_values)

    def edit(run):
        view.set_block_fail_params(block, [before[0] * 3 + 1, *before[1:]])
        QTimer.singleShot(50, win._speed_reset_max.trigger)

    win._set_speed(LONG)
    during = _During(win, edit)
    win._on_run()
    assert during.at is not None
    assert list(view.blocks[block].fail_values) == before
    assert len(win._results._report_data) == 3
    assert _logs(win) == _engine_logs(win, 3)


def test_the_window_cannot_close_or_open_a_model_during_an_animated_run(
        win, monkeypatch):
    from raptor.gui.ui import dialogs, main_window
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: False)
    monkeypatch.setattr(main_window.QMessageBox, "exec", lambda self: 0)
    seen = []

    def attempt(run):
        seen.append((win.close(), win._refuse_during_run("open a model")))
        win._stop_run_action.trigger()

    win._set_speed(LONG)
    during = _During(win, attempt)
    win._on_run()
    assert during.at is not None and seen == [(False, True)]
    assert win.isVisible() and not win._run_in_progress


def _fails(win, monkeypatch) -> list[str]:
    from raptor.gui.ui import msgbox
    shown: list[str] = []
    monkeypatch.setattr(msgbox, "critical",
                        lambda *a, **k: shown.append(a[2]))
    win._on_run()
    assert not win._run_in_progress and win._run_action.isEnabled()
    assert win._foreground_run is None
    assert win._run_panel.is_enabled()
    return shown


def test_an_engine_failure_mid_run_is_reported_and_unlocks(win, monkeypatch):
    from raptor.core.engine import runner
    real = runner.SingleRunDriver.advance_to_end

    def breaks(self, *a, **k):
        real(self, *a, **k)
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(runner.SingleRunDriver, "advance_to_end", breaks)
    shown = _fails(win, monkeypatch)
    assert len(shown) == 1 and "engine exploded" in shown[0]


def test_a_failure_while_drawing_ends_the_run_and_is_reported(
        win, monkeypatch):
    def breaks(*a, **k):
        raise RuntimeError("canvas exploded")

    monkeypatch.setattr(win._diagram_dock.view, "update_live_states", breaks)
    win._set_speed(LONG)
    shown = _fails(win, monkeypatch)
    assert len(shown) == 1 and "canvas exploded" in shown[0]


def test_repeated_runs_stopped_at_random_moments(win, qapp):
    """Races: Stop, a speed change, Animate and a level change land at any
    moment of a run, many times over."""
    rng = random.Random(861)
    win._set_exp_field("trials", 40)
    whole = None
    before = threading.active_count()
    for turn in range(25):
        win._set_speed(rng.choice([None, 0.001, 0.02, LONG]))
        win._live_sim_action.setChecked(True)
        after = rng.uniform(0, 60)
        for action in rng.sample(
                [lambda: win._speed_reset_max.trigger(),
                 lambda: win._speed_reset_1.trigger(),
                 lambda: win._live_sim_action.toggle(),
                 lambda: win._diagram_dock.view.go_home()], 3):
            QTimer.singleShot(int(rng.uniform(0, after + 1)), action)
        QTimer.singleShot(int(after) + 5, win._stop_run_action.trigger)
        guard = QTimer()        # the run may start after the first Stop
        guard.timeout.connect(win._stop_run_action.trigger)
        guard.start(100)
        win._run_simulation()
        guard.stop()
        assert not win._run_in_progress, turn
        assert win._foreground_run is None
        if whole is None:
            whole = _engine_logs(win, 40)
        logs = _logs(win)
        finished = len(win._results._report_data)
        assert logs[:finished] == whole[:finished], turn
    qapp.processEvents()
    assert threading.active_count() <= before + 1, "a worker was left behind"


def test_an_edit_handled_with_the_last_events_is_reverted(win, monkeypatch):
    """Its results would stand beside a model they do not match."""
    from raptor.gui.ui import edit_guard_mixin
    monkeypatch.setattr(edit_guard_mixin.i18n, "exec_translated",
                        lambda box: 0)
    view = win._diagram_dock.view
    block = min(view.blocks)
    before = list(view.blocks[block].fail_values)
    edited = []

    def edit():
        edited.append(1)
        view.set_block_fail_params(block, [before[0] * 3 + 1, *before[1:]])

    def start(run):
        real = run._look

        def look(frames):
            real(frames)
            if run._ended.is_set() and not edited:
                edit()

        run._look = look

    # Without event logs nothing handles events between the run's end and
    # its results, so the edit's own turn comes too late.
    win._report_stream_actions["event_log"].setChecked(False)
    during = _During(win, start)
    win._set_speed(0.001)
    win._on_run()
    assert during.at is not None and edited
    assert list(view.blocks[block].fail_values) == before
    assert win._results.has_results() and not win._results_are_stale()


def test_the_engine_gets_a_model_of_its_own(win, monkeypatch):
    """The worker reads it while the window shows, and may change, its own."""
    from raptor.gui.ui import run_mixin
    real, given = run_mixin.run_simulation_with_reports, []

    def spy(model, *a, **k):
        given.append(model)
        return real(model, *a, **k)

    monkeypatch.setattr(run_mixin, "run_simulation_with_reports", spy)
    win._on_run()
    assert given and given[0] is not win._rbd
    assert given[0].sections is not win._rbd.sections
    for name, section in win._rbd.sections.items():
        theirs = given[0].sections[name]
        assert theirs is not section and (
            not section.rows or theirs.rows[0] is not section.rows[0]), name


def test_a_stopping_run_does_not_ask_whether_to_go_on(win, monkeypatch):
    from raptor.gui.ui.foreground_run import ForegroundRun
    asked = []
    monkeypatch.setattr(win, "_ask_keep_going_after_runaway",
                        lambda *a: asked.append(a) or True)
    real = ForegroundRun.progress

    def progress(self, completed, total):
        self.run_metadata["runaway_runs"] = 1
        self.gate.stop_event.set()
        real(self, completed, total)

    monkeypatch.setattr(ForegroundRun, "progress", progress)
    win._on_run()
    assert not asked and len(win._results._report_data) == 1


# -- the window's own work ---------------------------------------------------------
def test_a_click_holds_the_worker_until_its_work_is_done(win):
    """A click's own work, and what it puts off to the event loop, do not
    compete with the engine; the engine then goes on."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    win._set_speed(None)
    win._set_exp_field("trials", 400)
    seen: dict = {}

    def click(run):
        view = win._diagram_dock.view.viewport()
        real = win._diagram_dock.view.mousePressEvent

        def pressed(event):
            seen["pressed"] = run.gate.parked
            QTimer.singleShot(0, lambda: seen.update(after=run.gate.parked))
            real(event)

        win._diagram_dock.view.mousePressEvent = pressed
        QTest.mouseClick(win.windowHandle(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier,
                         view.mapTo(win, QPoint(5, 5)))
        del win._diagram_dock.view.mousePressEvent
        QTimer.singleShot(200, lambda: seen.update(holds=run.gate._holds))

    during = _During(win, click)
    win._on_run()
    assert during.at is not None
    assert seen == {"pressed": True, "after": True, "holds": 0}
    assert len(win._results._report_data) == 400


def test_a_level_change_does_not_wait_for_a_busy_worker(win):
    """Between two runs, or while the reports are built, the worker does not
    reach a step for a long time."""
    from types import SimpleNamespace

    from raptor.core.debug.step_gate import StepGate
    from raptor.gui.ui.live_frames import InputHold, LiveFrames
    gate = StepGate()
    hold = InputHold(gate, LiveFrames(win._diagram_dock.view, gate))
    win._foreground_run = SimpleNamespace(input_hold=hold)
    started = time.monotonic()
    try:
        win._diagram_dock.view.go_home()
    finally:
        win._foreground_run = None
        hold.close()
    assert time.monotonic() - started < StepGate.PARK_TIMEOUT / 2
    assert gate._holds == 0


def test_a_worker_that_ends_during_a_level_change_is_not_held_again(win):
    """A dialog opened by the change handles events, and so the end of the
    Continue, inside the hold."""
    from raptor.core.debug.step_gate import StepGate
    from raptor.gui.ui.live_frames import InputHold, LiveFrames
    gate = StepGate()
    hold = InputHold(gate, LiveFrames(win._diagram_dock.view, gate))
    with hold.during():
        hold.close()
    assert gate._holds == 0 and not hold._timer.isActive()


def test_steps_that_show_nothing_cost_no_delay(win, qapp):
    """The first 193 steps of this model are at time 0 and change nothing
    on screen: at two a second that was a minute and a half."""
    from raptor.core.fileio.model_file import load_model_file
    path = "new_docs/models/SolarFarm1.rbds"
    win._load_into_app(load_model_file(path), path)
    win._live_sim_action.setChecked(True)
    win._set_speed(0.5)
    win._on_step_continue(max_time=1e6)
    state = win._step_continue_state
    end = time.monotonic() + 6
    while not state["t"] and time.monotonic() < end:
        qapp.processEvents()
    reached = state["t"]
    win._step_pause_action.trigger()
    _wait_for_continue(win, qapp)
    assert reached > 0


def test_visible_steps_are_the_clock_and_the_picture(monkeypatch):
    from raptor.gui.ui import live_frames
    picture, looks = [0], []
    monkeypatch.setattr(live_frames, "_live_state_signature",
                        lambda *a: (looks.append(1), (picture[0],))[1])
    steps = live_frames.VisibleSteps()

    def shows(t):
        return steps.shows(t, [], model=None, system_state=None)

    assert shows(0.0) and not shows(0.0)
    picture[0] = 1
    assert shows(0.0)
    assert not shows(0.0)
    assert shows(1.0), "the clock moved"
    picture[0] = 2
    assert shows(1.0), "changed by the second step of an instant"
    looks.clear()
    assert not any(shows(1.0) for _ in range(7000))
    assert len(looks) < 200, "a long start is not compared step by step"


# -- debug Continue --------------------------------------------------------------
def _continue_time(win, qapp, target: float) -> float:
    """Wall seconds Continue takes to a time limit."""
    started = time.monotonic()
    win._on_step_continue(max_time=target)
    _wait_for_continue(win, qapp)
    return time.monotonic() - started


@pytest.mark.parametrize("animate", [True, False])
def test_continue_follows_animate_and_the_speed(win, qapp, animate):
    win._live_sim_action.setChecked(animate)
    # Not animated, one delay alone would be longer than the whole Continue.
    speed = 0.05 if animate else LONG
    win._set_speed(speed)
    started = time.monotonic()
    win._on_step_continue(max_entries=40)
    words = win.step_status_text()
    _wait_for_continue(win, qapp)
    took = time.monotonic() - started
    assert ("Animating at 20 ev/s — Esc pauses" in words) is animate
    if animate:
        assert took >= 10 * speed
    else:
        assert took < speed


def test_continue_repaints_as_often_as_an_animated_run(win, qapp,
                                                       monkeypatch):
    drawn = []
    view = win._diagram_dock.view
    real = view.update_live_states
    monkeypatch.setattr(
        view, "update_live_states",
        lambda *a, **k: (drawn.append(time.monotonic()), real(*a, **k))[1])
    # Every step shows as a change, so only the pace decides.
    from raptor.gui.ui import live_frames
    monkeypatch.setattr(live_frames, "_live_state_signature",
                        lambda *a: (time.monotonic(),))
    win._set_speed(0.01)
    win._on_step_continue(max_entries=100)
    _wait_for_continue(win, qapp)
    assert len(drawn) >= 10, "about one a quarter second, not thirty a second"


def test_pause_lands_during_the_delay_without_another_event(win, qapp):
    win._set_speed(LONG)
    win._on_step_continue(max_entries=50)
    state = win._step_continue_state
    end = time.monotonic() + 5
    while not state["gate"].parked and time.monotonic() < end:
        qapp.processEvents()
    lines = len(state["session"].logs)
    started = time.monotonic()
    win._step_pause_action.trigger()
    _wait_for_continue(win, qapp)
    assert time.monotonic() - started < LONG / 2
    assert len(win._step_session.logs) == lines
    assert "Paused — select Continue" in win.step_status_text()


def test_a_speed_change_during_continue_applies_at_once(win, qapp):
    win._set_speed(LONG)
    started = time.monotonic()
    win._on_step_continue(max_entries=30)
    assert "at 0.5 ev/s" in win.step_status_text()
    qapp.processEvents()
    win._speed_reset_max.trigger()
    end = time.monotonic() + 0.5
    while win._step_continue_state is not None and time.monotonic() < end:
        qapp.processEvents()
    _wait_for_continue(win, qapp)
    assert time.monotonic() - started < 5 * LONG


@pytest.mark.parametrize("speed", [None, 0.001])
@pytest.mark.parametrize("animate", [True, False])
def test_an_animated_continue_follows_the_same_events(win, qapp, animate,
                                                      speed):
    """The stop and the event log are those of a session nobody watched."""
    from raptor.core.debug.advance import AdvancePolicy, advance
    from raptor.core.engine.step_session import StepSession
    _arm_breakpoint(win)
    win._live_sim_action.setChecked(animate)
    win._set_speed(speed)
    win._on_step_continue()
    _wait_for_continue(win, qapp)
    session = win._step_session
    assert "Paused — " in win.step_status_text()
    twin = StepSession(win._model_for_engine(copy=True), report_sink=[],
                       num_runs=3, seed=win._step_seed())
    plan = win._breakpoint_plan()
    result = advance(twin, AdvancePolicy(plan=plan))
    assert result.reason == "breakpoint"
    assert twin.time == session.time and twin.logs == session.logs


def test_an_edit_during_the_delay_does_not_wait_for_it(win, qapp):
    win._set_speed(LONG)
    win._on_step_continue(max_entries=50)
    qapp.processEvents()
    started = time.monotonic()
    win._invalidate_step_session()
    _wait_for_continue(win, qapp)
    assert time.monotonic() - started < LONG / 2
    assert win._step_session is None and not win._run_in_progress


def test_the_delay_is_only_between_events():
    """None before the first event, and none after the last."""
    from raptor.core.debug.advance import AdvancePolicy, advance

    class Session:
        time = 0.0
        blocks: list = []
        logs: list[str] = []
        left = 3

        def step(self):
            self.left -= 1
            self.time += 1
            return self.left >= 0

    paced = []
    advance(Session(), AdvancePolicy(max_entries=3,
                                     pace=lambda: paced.append(1)))
    assert len(paced) == 2


def test_the_speed_controls_work_while_animate_is_on(win):
    """Before a run, in it, and in Continue: they have an effect in each."""
    controls = (win._live_sim_action, win._speed_slower, win._speed_faster,
                win._speed_reset_1, win._speed_reset_max)
    assert all(action.isEnabled() for action in controls)
    seen = []

    def look(run):
        seen.append([action.isEnabled() for action in controls])
        win._stop_run_action.trigger()

    win._set_speed(LONG)
    _keep = _During(win, look)
    win._on_run()
    win._on_step_continue(max_entries=50)
    seen.append([action.isEnabled() for action in controls])
    win._step_pause_action.trigger()
    assert seen == [[True] * 5] * 2


# -- what the window says ---------------------------------------------------------
def test_an_animated_run_says_its_speed_and_how_to_go_faster(win):
    said = []

    def look(run):
        clock = win._run_clock
        said.append((clock._mode.full_text(), clock._mode.tip_text()))
        win._stop_run_action.trigger()

    win._set_exp_field("trials", 2000)
    for speed, words in ((0.1, "Animating at 10"), (None, "Animating at Max")):
        win._set_speed(speed)
        _keep = _During(
            win, look, lambda run, words=words:
            win._run_clock._mode.full_text().startswith(words))
        win._on_run()
    (slow, how), (fast, plain) = said
    assert slow == "Animating at 10 ev/s — Esc pauses"
    assert "raise the speed or turn off Animate" in how
    assert fast == plain == "Animating at Max — Esc pauses"


def test_a_slow_continue_can_be_sped_up_from_more_steps(win, qapp):
    controls = (win._live_sim_action, win._speed_slower, win._speed_reset_1,
                win._speed_faster, win._speed_reset_max)
    assert set(controls) <= set(win._step_menu.actions())
    win._set_speed(LONG)
    win._on_step_continue(max_entries=50)
    assert "raise the speed" in win._run_clock._mode.tip_text()
    assert win._step_menu_action.isEnabled()
    assert all(action.isEnabled() for action in controls)
    # Escape pauses, and says so.
    assert win._handle_escape()
    assert "Pausing Continue" in win._statusbar.currentMessage()
    _wait_for_continue(win, qapp)
    assert win._step_session is not None
    assert "raise the speed" not in win._run_clock._mode.tip_text()


def test_the_controls_explain_themselves_during_an_animated_run(win):
    seen = {}

    def look(run):
        seen["pause"] = win._pause_action.toolTip()
        seen["end"] = win._end_now_action.toolTip()
        win._live_sim_action.setChecked(False)
        seen["said"] = win._statusbar.currentMessage()
        seen["cores"] = win._cores_chip.text()
        win._stop_run_action.trigger()

    win._set_speed(LONG)
    during = _During(win, look)
    win._on_run()
    assert during.at is not None
    assert "Unavailable" not in seen["pause"]
    assert "Unavailable" in seen["end"] and "use Stop" in seen["end"]
    assert "on one core" in seen["said"]
    assert seen["cores"].startswith("1/")
    from raptor.gui import cores
    assert win._cores_chip.text().startswith(f"{cores.chosen()}/")


def test_a_slow_runs_words_come_before_the_readouts(win):
    """At a width where both do not fit, "Ani…" explained nothing."""
    cut = []

    def look(run):
        for width in range(1300, 2100, 100):
            win.resize(width, 900)
            win._fit_status_readouts()
            if win._run_clock.mode_cut():
                cut.append(width)
        win._stop_run_action.trigger()

    win._set_speed(0.05)
    during = _During(win, look, lambda run: win._run_clock.isVisible()
                     and win._run_clock._mode.full_text()
                     .startswith("Animating"))
    win._on_run()
    assert during.at is not None and not cut


def test_a_run_without_an_estimate_keeps_no_room_for_one(win):
    clock = win._run_clock
    win._show_run_clock("Running", 1, 3, t=1.0)
    with_room = clock.minimum_width()
    assert clock._eta.width() > 0
    win._show_run_clock("Paused", 1, 3, t=1.0, eta="", eta_short="")
    assert clock._eta.width() == 0 and clock.minimum_width() < with_room


def test_the_run_number_cell_fits_its_translation(win, monkeypatch):
    from raptor.gui.ui import run_clock
    monkeypatch.setattr(
        run_clock.i18n, "tr",
        lambda text, *a: text.replace(" of ", " von insgesamt "))
    clock = win._run_clock
    clock.reset()
    win._show_run_clock("Running", 1, 1, t=1.0)
    label = clock._run
    assert label.text() == "1 von insgesamt 1"
    assert label.fontMetrics().horizontalAdvance(label.text()) <= label.width()


@pytest.mark.parametrize("language", ["en", "de", "es", "ja", "pt_BR", "zh_CN"])
def test_the_status_cells_fit_their_words_at_1280(win, monkeypatch, language):
    """The way to stop a run is not cut, and the phase and mission words do
    not run into each other, in any language."""
    from types import SimpleNamespace

    from PySide6.QtCore import QTranslator

    from raptor.core.engine.system_status import MissionStatus
    from raptor.core.fileio.model_file import load_model_file
    from raptor.gui import i18n
    from raptor.gui.ui import run_eta
    translator = QTranslator()
    if language != "en":
        assert translator.load(f"raptor/gui/locale/raptor_{language}.qm")

    def said(source):
        return translator.translate(i18n.WIDGET_CONTEXT, source) or source

    path = "new_docs/models/SolarFarm1.rbds"
    win._load_into_app(load_model_file(path), path)
    win.resize(1280, 900)
    monkeypatch.setattr(i18n, "translate_source",
                        lambda text, *a: said(text))
    label = win._mission_label
    for flag, source in ((MissionStatus.NON_MISSION, "Nonmission"),
                         (MissionStatus.MISSION, "MISSION")):
        win._update_phase_labels(SimpleNamespace(
            current_phase=2, term_counter=0, mission_status=flag))
        padding = 12
        assert (label.fontMetrics().horizontalAdvance(said(source)) + padding
                <= label.width()), said(source)
    for source in ("Animating at Max — Esc pauses",
                   "Animating at {speed} ev/s — Esc pauses"):
        words = said(source).format(speed=10)
        assert language == "en" or words != source.format(speed=10)
        win._show_run_clock(words, 1, 100, t=8760.0,
                            eta="x", eta_short=run_eta.short_samples()[2])
        assert not win._run_clock.mode_cut(), words
