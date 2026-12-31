"""One animated (one-core) batch: the engine on a worker thread, its
pictures and its progress on the GUI thread.

`RunMixin._run_simulation` builds one `ForegroundRun` per batch, hands the
engine its hooks and calls `run`, which returns when the batch has ended. In
the meantime `run` keeps an event loop going, so the window handles clicks,
panning and Stop as they come.

The hooks run on the worker. They only write plain attributes, and wait out
the animation delay between two events. Everything that touches Qt is in the
GUI-thread half, which a timer calls and which reads the engine with the
worker parked (`StepGate`).
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEventLoop, Qt, QTimer

from raptor.core.debug.step_gate import (
    StepGate, begin_fast_handoff, end_fast_handoff)
from raptor.core.engine.errors import RunAborted
from raptor.gui import i18n
from raptor.gui.ui.live_frames import InputHold, LiveFrames, VisibleSteps
from raptor.gui.ui.window_support import WorkerThread


class ForegroundRun:
    """State shared by the engine's hooks and the window for one batch."""

    #: Longest time between two looks at the worker (seconds): how soon a
    #: speed change, a question or the end of the batch is noticed.
    POLL_INTERVAL = 1 / 30

    def __init__(self, window: Any, *, num_runs: int, units: Any, live_view: bool,
                 report_data: Any, run_metadata: dict, ao_lines: Any,
                 cap_lines: Any, cost_lines: Any = None) -> None:
        self.window = window
        self.num_runs = num_runs
        self.units = units
        #: The canvas shows this batch: Animate was on at some time in it.
        self.live_view = live_view
        self.report_data = report_data
        self.run_metadata = run_metadata
        self.ao_lines = ao_lines
        self.cap_lines = cap_lines
        self.cost_lines = cost_lines
        self.gate = StepGate()
        self._steps = VisibleSteps()
        #: parks the worker for the window's own work, while `run` is going
        self.input_hold: InputHold | None = None
        #: runs finished, and how many of them the window shows
        self.runs_done = 0
        self._runs_shown = 0
        from raptor.gui.ui.partial_results import ApplyThrottle
        #: when the Charts page may redraw the runs so far again
        self._lines_throttle = ApplyThrottle()
        #: the latest snapshot of the runs finished so far (`publish`), and
        #: the one last drawn
        self.partial: Any = None
        self._partial_shown: Any = None
        #: the engine's live objects after its latest event: (scheduler,
        #: system state, blocks, capacity data, model). Read only while the
        #: worker is parked.
        self._latest: tuple | None = None
        self._stage: tuple[int, int, str] | None = None
        #: the runaway-run question: its (runs done, runs asked for) until
        #: the window has taken it, and the answer
        self._question: tuple[int, int] | None = None
        self.runaway_asked = False
        self._answered = threading.Event()
        self._keep_going = False
        self._ended = threading.Event()
        self._result: Any = None
        #: what ended the batch: raised by the engine, or by the drawing
        self._error: BaseException | None = None
        self._window_error: Exception | None = None

    # -- engine hooks (worker thread) -----------------------------------------
    def on_event(self, scheduler, system_state, blocks, cap_data=None,
                 model=None) -> None:
        """After every event: note the engine's state for the next picture,
        then wait out the animation delay if the event shows."""
        self._latest = (scheduler, system_state, blocks, cap_data, model)
        if self.gate.delay and self._steps.shows(
                scheduler.time, blocks, model=model,
                system_state=system_state, cap_data=cap_data):
            self.gate.pace()
        else:
            self.gate.checkpoint()
        if self.stopping():
            raise RunAborted()

    def progress(self, completed: int, total: int) -> None:
        """After every finished run. Raising ends the batch between two
        runs, with the finished runs kept."""
        self.runs_done = completed
        if self.stopping():
            raise RunAborted()
        if self.run_metadata.get("runaway_runs") and not self.runaway_asked:
            self.runaway_asked = True
            if completed < total:
                self._question = (completed, total)
                self._answered.wait()
                if not self._keep_going:
                    raise RunAborted()
        if self.stopping():
            raise RunAborted()

    def publish(self, snap: Any) -> None:
        """`PartialPublisher`'s sink: keep the snapshot for the window."""
        self.partial = snap

    def report_stage(self, done: int, total: int, label: str) -> None:
        """The report-building phase after the last run."""
        self._stage = (done, total, label)

    def stopping(self) -> bool:
        return self.gate.stop_event.is_set()

    # -- the batch (GUI thread) -----------------------------------------------
    def request_stop(self) -> None:
        """End the batch after the event in hand. Ends a delay between two
        events at once."""
        self.gate.stop_event.set()
        self._answered.set()

    def run(self, engine: Callable[[], Any]) -> Any:
        """Call `engine` on a worker thread and return its result, or raise
        its exception. The window's events are handled until it has ended."""
        def work() -> None:
            try:
                self._result = engine()
            except BaseException as exc:  # noqa: BLE001 - raised again below
                self._error = exc
            finally:
                self._ended.set()
                self.gate.finish()
                end_fast_handoff()

        self.gate.set_delay(self.window._effective_event_delay())
        frames = LiveFrames(self.window._diagram_dock.view, self.gate)
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.setTimerType(Qt.TimerType.PreciseTimer)

        def tick() -> None:
            # Not armed again before it is done: a question box or a chart
            # may handle events, and must not start a second look.
            try:
                self._look(frames)
            except Exception as exc:  # noqa: BLE001 - raised again below
                self._window_error = self._window_error or exc
                self.request_stop()
            if self._ended.is_set():
                loop.quit()
                return
            timer.start(self._next_look(frames))

        timer.timeout.connect(tick)
        # The panels just locked and cleared for the run.
        frames.paint_now()
        thread = WorkerThread(target=work, daemon=True,
                              name="raptor-animated-run")
        begin_fast_handoff()
        try:
            thread.start()
        except BaseException:
            end_fast_handoff()
            raise
        self.input_hold = InputHold(self.gate, frames)
        timer.start(0)
        loop.exec()
        timer.stop()
        self.input_hold.close()
        self.input_hold = None
        if not self._ended.is_set():
            # The application is quitting, which ends every event loop.
            self.request_stop()
        thread.join()
        self._latest = None
        self._revert_a_last_edit()
        error = self._window_error or self._error
        if error is not None:
            raise error
        self._show_progress(last=True)
        return self._result

    def _revert_a_last_edit(self) -> None:
        """An edit handled with the batch's last events is still to be
        reverted. That is only done while the run is in progress, so do it
        now: the results would not match the model on screen."""
        if getattr(self.window, "_edit_during_run_guard", False):
            self.window._confirm_edit_during_run()

    def _next_look(self, frames: LiveFrames) -> int:
        """Milliseconds until the worker is looked at again."""
        wait = min(self.POLL_INTERVAL, frames.wait(self._animating()))
        return max(1, int(1000 * wait))

    def _animating(self) -> bool:
        return bool(self.window._live_sim_action.isChecked())

    def _look(self, frames: LiveFrames) -> None:
        """One look at the worker: pass on what the user changed, and show
        what the run did."""
        w = self.window
        if getattr(w, "_sync_stop", False):
            self.request_stop()
        if self.input_hold is not None:
            self.input_hold.watch_windows()
        animate = self._animating()
        self.live_view = self.live_view or animate
        self.gate.set_delay(w._effective_event_delay())
        question, self._question = self._question, None
        if question is not None and not self.stopping():
            self._keep_going = bool(w._ask_keep_going_after_runaway(*question))
            self._answered.set()
        stage, self._stage = self._stage, None
        if stage is not None:
            w._report_stage_progress(*stage)
        if self._ended.is_set() or frames.wait(animate):
            return
        with frames.moment() as parked:
            if parked:
                self._show_picture(frames, animate)
                self._show_progress()

    def _show_picture(self, frames: LiveFrames, animate: bool) -> None:
        if not self.live_view or self._latest is None:
            return
        w = self.window
        scheduler, system_state, blocks, cap_data, model = self._latest
        # System-status square and Raptor 7's status panels 2/3/4: cycles completed,
        # the current phase name, and MISSION/Nonmission (phased models).
        w._update_system_swatch(getattr(system_state, "color", None))
        w._update_phase_labels(system_state)
        # `model` is the live engine model: node/link/event/hierarchy colours are
        # painted from it (the canvas's own objects are a stale separate parse).
        frames.draw(blocks, model=model, system_state=system_state,
                    cap_data=cap_data)
        # While Animate is on this is the sole writer of the status text.
        if animate:
            self._show_clock(self.runs_done + 1, done=self.runs_done,
                             t=float(scheduler.time))
        else:
            self._show_clock(self.runs_done, complete=True)

    def _show_clock(self, current: int, **how: Any) -> None:
        w = self.window
        delay = w._effective_event_delay()
        if delay:
            words = i18n.tr("Animating at {speed} ev/s — Esc stops").format(
                speed=f"{1.0 / delay:g}")
        elif self._animating():
            words = i18n.tr("Animating at full speed — Esc stops")
        else:
            words = i18n.tr("Running ({threads})").format(
                threads=i18n.translate_source(w._threads_label(1)))
        w._show_run_clock(words, current, self.num_runs,
                          mode_tip=w._go_faster_tip() if delay else "", **how)

    def _show_progress(self, *, last: bool = False) -> None:
        """Show the runs finished since the last call. `last`: the batch
        has ended, so its results replace the charts of the runs so far."""
        completed, total = self.runs_done, self.num_runs
        if completed == self._runs_shown:
            return
        self._runs_shown = completed
        w = self.window
        pct = 100 * completed // max(total, 1)
        if not self.live_view:
            self._show_clock(completed, complete=True)
        w._run_progress.setValue(pct)
        w._run_progress.setVisible(True)
        w._run_progress_label.setText(f"{pct}%")
        w._run_progress_label.setVisible(True)
        # Cross-run averages (AvailMon.Mean semantics): refresh the permanent readouts
        # from every completed run's data, independent of any toggle.
        w._update_status_summary(self.report_data, self.units)
        w._results.show_live_overview(self.report_data, total, self.units)
        if last:
            return
        snap = self.partial
        if snap is not None and snap is not self._partial_shown \
                and self._lines_throttle.due():
            # The runs finished so far, with the recorded Ao, capacity and
            # cost rows: the Charts and Drivers pages fill in as the batch
            # runs, as they do for a background run, not only at its end.
            started = time.monotonic()
            self._partial_shown = snap
            w._results.show_partial(snap, ao_lines=self.ao_lines or None,
                                    cap_lines=self.cap_lines or None,
                                    cost_lines=self.cost_lines or None)
            self._show_results_dock()
            self._lines_throttle.done(started)
        elif (self.cap_lines or self.ao_lines) and self._lines_throttle.due():
            # Capacity analysis on, or the live Ao plot (Raptor 7 displays
            # it during a run): stream the rows so far into the Charts tab.
            # Each redraw re-reads every recorded row, so it waits on the
            # throttle rather than following every run: per run, it held
            # the window (and the batch) up as the rows grew.
            started = time.monotonic()
            w._results.update_live_lines(ao_lines=self.ao_lines or None,
                                         cap_lines=self.cap_lines or None)
            self._show_results_dock()
            self._lines_throttle.done(started)

    def _show_results_dock(self) -> None:
        if not self.window._results_dock.isVisible():
            self.window._results_dock.show()
