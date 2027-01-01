"""An animated run shows its Live Log, event logs and tables as it goes, and
can be paused and debugged (issues #879, #880 and #881)."""
from __future__ import annotations

import time

import pytest
from PySide6.QtCore import QTimer

from raptor.gui.ui.partial_results import ApplyThrottle, PartialPublisher
from tests.unit.test_animated_run_worker import (  # noqa: F401 - fixtures
    LONG, _During, _engine_logs, _logs, qapp, win)
from tests.unit.test_gui_step_continue import _arm_breakpoint

pytestmark = pytest.mark.gui


def _paused(run):
    return run.paused


def _script(win, *steps):
    """Run animated; after the first event pause, then take the steps one by
    one, each once the batch is paused and no Continue is running. A step
    returns False to be called again."""
    left = list(steps)
    errors = []
    # Slow until it has paused: at full speed it could end before that.
    speed = win._speed_state.get("delay")
    win._set_speed(LONG)

    def turn():
        run = win._foreground_run
        if run is None or not left:
            return
        if left[0] is not None and (
                not run.paused or win._step_continue_state is not None
                or win._step_continue_presenting):
            return
        if left[0] is None:
            if run._latest is not None:
                left.pop(0)
                win._pause_action.trigger()
                # Paused at once, or after the rest of this instant.
                assert run.paused or run.pausing
                win._set_speed(speed)
            return
        step = left.pop(0)
        try:
            if step(run) is False:
                left.insert(0, step)
        except BaseException as exc:  # noqa: BLE001 - raised below
            errors.append(exc)
            left.clear()
            win._stop_run_action.trigger()

    left.insert(0, None)
    timer = QTimer()
    timer.timeout.connect(turn)
    timer.start(5)
    win._on_run()
    timer.stop()
    if errors:
        raise errors[0]
    assert not left, "the run ended before the script"


def _resume(win):
    win._set_speed(None)
    win._pause_action.trigger()


def _whole(win, runs=3):
    assert win._foreground_run is None and win._step_session is None
    assert not win._run_in_progress and win._run_action.isEnabled()
    assert win._run_panel.is_enabled()
    assert win._pause_action.text() == "Pause"
    assert len(win._results._report_data) == runs
    assert _logs(win) == _engine_logs(win, runs)


# -- results as it goes (#879) -------------------------------------------------
def test_tables_and_event_logs_fill_in_as_runs_finish(win, monkeypatch):
    monkeypatch.setattr(PartialPublisher, "MIN_INTERVAL", 0.0)
    monkeypatch.setattr(PartialPublisher, "COST_FACTOR", 0.0)
    monkeypatch.setattr(ApplyThrottle, "MIN_INTERVAL", 0.0)
    results = win._results
    seen = {}

    def look(run):
        if "log" not in seen:
            win._show_results_full()
            results._tabs.setCurrentWidget(results._event_page)
            seen["log"] = False

            def later():
                seen["runs"] = results._run_selector.count()
                seen["log"] = results._log_model.rowCount() > 0
                seen["note"] = results._log_kept_note.text()
                seen["tables"] = results._live_report is not None
                win._stop_run_action.trigger()
            QTimer.singleShot(400, later)

    win._set_exp_field("trials", 2000)
    win._set_speed(0.001)
    _watch = _During(win, look, lambda run: run._partial_shown is not None)
    win._on_run()
    assert seen["runs"] >= 1 and seen["log"] and seen["tables"]
    assert "of 2,000 runs so far" in seen["note"]


# -- the Live Log (#880) -------------------------------------------------------
def test_the_live_log_follows_the_run_and_stays_after_it(win):
    seen = []
    panel = win._live_log_panel

    def look(run):
        seen.append((win._live_log_dock.isVisible(),
                     panel.tree.topLevelItemCount(), panel.run_combo
                     .currentText()))

    win._set_speed(0.005)
    _watch = _During(win, look, lambda run: run.runs_done >= 1
                     and panel.tree.topLevelItemCount() > 0)
    win._on_run()
    shown, rows, run_name = seen[0]
    assert shown and rows and run_name.endswith("(running)")
    # Kept, complete, and marked as ended.
    assert win._live_log_dock.isVisible()
    assert win._live_log_toggle_action.isEnabled()
    assert panel.run_combo.count() == 3
    assert panel.run_combo.currentText().endswith("(finished)")
    assert panel.tree.topLevelItemCount() == len(_logs(win)[2])
    panel.run_combo.setCurrentIndex(0)
    assert panel.tree.topLevelItemCount() == len(_logs(win)[0])


def test_the_live_log_does_not_take_the_inspectors_place_again(win):
    def back(run):
        win._show_inspector_dock()
        seen.append(run.runs_done)

    seen = []
    win._set_speed(0.005)
    _watch = _During(win, back, lambda run: win._live_log_dock.isVisible())
    win._on_run()
    assert seen and not win._inspector_dock.visibleRegion().isEmpty()
    assert win._live_log_dock.visibleRegion().isEmpty()


def test_the_live_log_says_when_the_event_log_is_not_recorded(win):
    win._report_stream_actions["event_log"].setChecked(False)
    try:
        win._set_speed(0.002)
        win._on_run()
        panel = win._live_log_panel
        assert "Recording of the Event Log is off" in panel.caption.text()
        assert panel.tree.topLevelItemCount() > 0
    finally:
        win._report_stream_actions["event_log"].setChecked(True)


# -- pause and debug (#881) ----------------------------------------------------
def test_pause_holds_the_run_and_resume_goes_on(win):
    seen = {}

    def hold(run):
        seen["t"] = run.session.time
        seen["text"] = win._pause_action.text()
        seen["clock"] = win._step_status_text
        seen["step"] = win._step_action.isEnabled()
        seen["greyed"] = [a.isEnabled() for a in (
            win._run_action, win._step_finish_action, win._terminate_action,
            win._restart_step_action, win._open_action)]
        seen["why"] = win._step_finish_action.toolTip()
        seen["until"] = time.monotonic() + 0.2

    def still(run):
        if time.monotonic() < seen["until"]:
            return False
        assert run.session.time == seen["t"] and run.gate.parked
        _resume(win)

    win._set_speed(0.01)
    _script(win, hold, still)
    assert seen["text"] == "Resume" and seen["step"]
    assert "Paused" in seen["clock"]
    assert seen["greyed"] == [False] * 5
    assert "Resume (F9)" in seen["why"]
    _whole(win)


def test_escape_pauses_and_then_stops(win):
    seen = {}

    def first(run):
        assert win._handle_escape()

    def second(run):
        assert win._handle_escape()
        seen["at"] = time.monotonic()

    a = _During(win, first)
    b = _During(win, second, _paused)
    win._set_speed(LONG)
    win._on_run()
    assert a.at and b.at
    assert time.monotonic() - seen["at"] < LONG
    assert win._statusbar.currentMessage().startswith("Stopped")
    assert not win._run_in_progress and win._foreground_run is None


def test_stepping_a_paused_run_changes_no_result(win):
    times = []

    def note(run):
        times.append((run.session.run_index, run.session.time))

    def act(action):
        def go(run):
            action.trigger()
            note(run)
        return go

    def run_to(run):
        win._run_to_time_spin.setValue(run.session.time + 20.0)
        win._run_to_action.trigger()
        note(run)

    def over_the_end(run):
        # Next Time, from just before the end, until the next run has begun.
        if run.session.run_index == 0:
            if run.session.time < 99.5:
                win._run_to_time_spin.setValue(99.5)
                win._run_to_action.trigger()
            win._step_next_time_action.trigger()
            return False
        note(run)

    win._set_speed(0.02)
    _script(win, note, act(win._step_action), act(win._step_next_time_action),
            run_to, act(win._step_change_action), act(win._step_multi_action),
            over_the_end, act(win._step_action), act(win._jump_action),
            lambda run: _resume(win))
    assert times == sorted(times)
    assert times[3][1] >= times[2][1] + 20.0
    assert {run for run, _t in times} == {0, 1, 2}
    _whole(win)


def test_continue_from_a_paused_run_stops_at_a_breakpoint(win):
    _arm_breakpoint(win)
    stops = []

    def go(run):
        assert win._step_continue_action.isEnabled()
        win._step_continue_action.trigger()

    def stopped(run):
        stops.append((run.session.run_index, run.session.time,
                      win.step_status_text()))

    win._set_speed(None)
    _script(win, go, stopped, go, stopped,
            lambda run: _resume(win))
    assert stops[0][:2] < stops[1][:2]
    assert "Paused" in stops[0][2]
    _whole(win)


def test_continue_runs_to_the_end_of_the_batch(win):
    """No breakpoint left: the last run ends, and the batch with it."""
    win._set_speed(None)
    _script(win, lambda run: win._on_step_continue(cross_runs=True))
    _whole(win)


def test_stepping_over_the_last_event_ends_the_batch(win):
    def on(run):
        if run.session.time < 99.5:
            win._run_to_time_spin.setValue(99.5)
            win._on_run_to()
        win._on_step_next_time()
        return None if win._foreground_run is None or not run.paused \
            else False

    win._set_exp_field("trials", 1)
    _script(win, on)
    _whole(win, 1)


@pytest.mark.parametrize("continuing", [False, True])
def test_stop_while_paused_is_immediate_and_keeps_the_runs(win, continuing):
    at = []

    def stop(run):
        if continuing:
            win._on_step_continue(cross_runs=True)
            assert win._step_continue_state is not None
        at.append(time.monotonic())
        run.request_stop()

    win._set_exp_field("trials", 2000)
    win._set_speed(LONG)
    _script(win, lambda run: win._jump_action.trigger(), stop)
    assert time.monotonic() - at[0] < LONG
    assert len(win._results._report_data) == 1
    assert win._step_session is None and win._step_continue_state is None
    assert _logs(win)[:1] == _engine_logs(win, 1)


def test_closing_a_paused_run_stops_it_and_closes(win, qapp, monkeypatch):
    from raptor.gui.ui import dialogs
    answers = [False, True]
    monkeypatch.setattr(dialogs, "question_box",
                        lambda *a, **k: answers.pop(0))

    def close(run):
        assert not win.close() and run.paused
        assert not win.close()

    win._set_speed(LONG)
    _script(win, close)
    for _ in range(20):
        qapp.processEvents()
    assert not answers and not win.isVisible()


def test_an_edit_while_paused_is_reverted(win, monkeypatch):
    from raptor.gui.ui import edit_guard_mixin
    monkeypatch.setattr(edit_guard_mixin.i18n, "exec_translated",
                        lambda box: 0)
    view = win._diagram_dock.view
    block = min(view.blocks)
    before = list(view.blocks[block].fail_values)

    def edit(run):
        view.set_block_fail_params(block, [before[0] * 3 + 1, *before[1:]])
        win._confirm_edit_during_run()
        assert list(view.blocks[block].fail_values) == before
        _resume(win)

    _script(win, edit)
    _whole(win)


def test_at_max_the_log_lists_the_newest_events_and_all_when_paused(win):
    """A row for each of thousands of events held the window up."""
    from raptor.gui.ui.live_log_panel import BRIEF_CAP
    panel = win._live_log_panel
    lines = [f"{i}.0\tBlock\tA{i}\tGreen\tx" for i in range(3000)]
    panel.update_session([], lines[:10], 1, 1.0)
    panel.set_brief(True)
    panel.update_session([], lines[:2900], 1, 2.0)
    assert panel.tree.topLevelItemCount() == BRIEF_CAP
    panel.update_session([], lines, 1, 3.0)
    assert panel.tree.topLevelItemCount() == BRIEF_CAP
    assert "newest 200" in panel.status.text()
    panel.set_brief(False)
    assert panel.tree.topLevelItemCount() == 3000


def test_the_debug_tabs_pause_holds_and_resumes_the_run(win):
    """Resume is where the other debug controls are, not only on Simulate."""
    seen = []

    def script(run):
        seen.append((win._step_pause_action.isEnabled(),
                     win._step_pause_action.text()))
        win._set_speed(None)
        win._step_pause_action.trigger()

    _watch = _During(win, script, lambda run: run.paused)
    win._set_speed(0.05)
    QTimer.singleShot(300, lambda: win._step_pause_action.trigger())
    win._on_run()
    assert seen == [(True, "Resume")]
    assert win._step_pause_action.text() == "Pause"
    _whole(win)


# -- a pause never lands half-way through an instant ---------------------------
SOLAR = "new_docs/models/SolarFarm1.rbds"


def _unexplained(model, blocks):
    """Hierarchies that are degraded with every block inside running."""
    busy = {b.parent_id for b in blocks if b.op_status.value != "Running"}
    return [h.name for h in model.hiers_by_id.values()
            if h.status.value == "Degraded" and h.id not in busy]


def test_a_paused_hierarchy_is_never_degraded_with_nothing_wrong_inside(
        win, monkeypatch):
    from raptor.core.debug.context import at_instant_end
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui.foreground_run import ForegroundRun
    win._load_into_app(load_rbds(SOLAR), SOLAR)
    win._set_exp_field("trials", 1)
    win._dirty = False
    real, seen = ForegroundRun.on_event, {}

    def press_pause_half_way(run, sched, system, blocks, cap=None, model=None):
        if "half" not in seen and _unexplained(model, blocks):
            seen["half"] = _unexplained(model, blocks)
            run.pausing = True
            run.gate.pause()
        real(run, sched, system, blocks, cap, model)

    def look(run):
        seen["end"] = at_instant_end(run.session)
        seen["paused"] = _unexplained(run.session.model, run.session.blocks)
        cached = win._diagram_dock.view._live_state_cache
        seen["flow"] = cached[1] and dict(cached[1][0])
        seen["engine flow"] = dict(run.session.capacity_state.node_flow)
        run.request_stop()

    monkeypatch.setattr(ForegroundRun, "on_event", press_pause_half_way)
    _watch = _During(win, look, _paused)
    win._set_speed(None)
    win._on_run()
    assert seen["half"] and seen["end"] and seen["paused"] == []
    # The canvas keeps its flow labels, and they are this instant's.
    assert any(seen["flow"].values()) and seen["flow"] == seen["engine flow"]
