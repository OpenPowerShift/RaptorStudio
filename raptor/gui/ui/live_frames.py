"""Showing a simulation that runs on a worker thread, and sharing the
interpreter with it. An animated run and debug Continue both use these.

`LiveFrames` draws the pictures. Each is drawn with the worker parked between
two steps (`StepGate.hold`), so it shows one consistent moment of the run.

`InputHold` parks the worker while the window answers a click, a key or the
wheel.

`VisibleSteps` is the worker's: it tells the steps a user can see from the
rest, so that the animation delay is spent on those only.
"""
from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer
from PySide6.QtGui import QGuiApplication

from raptor.core.debug.step_gate import StepGate
from raptor.gui.ui.window_support import _live_state_signature


class VisibleSteps:
    """Which steps of a run show: those that move the clock or change the
    picture. Used on the worker, between steps; it only reads the engine."""

    #: Unchanged steps in a row before the picture is compared less often.
    PATIENCE = 8
    #: Most steps left out between two comparisons.
    LONGEST_SKIP = 64

    def __init__(self) -> None:
        self._time: float | None = None
        self._signature: tuple | None = None
        self._same = 0
        self._skip = self._skipped = 0

    def shows(self, time_now: float, blocks: Any, *, model: Any,
              system_state: Any, cap_data: tuple | None = None) -> bool:
        """Whether the step just done can be seen."""
        moved = time_now != self._time
        # The start of a run is one step for each block, all at time 0 and
        # with nothing to see. Comparing a big diagram each time would take
        # longer than the steps do, so look less and less often.
        if self._skip and not moved:
            self._skip -= 1
            return False
        signature = _live_state_signature(blocks, cap_data, model,
                                          system_state)
        changed = moved or signature != self._signature
        self._time, self._signature = time_now, signature
        self._same = 0 if changed else self._same + 1 + self._skipped
        self._skip = self._skipped = min(self._same // self.PATIENCE,
                                         self.LONGEST_SKIP)
        return changed


class LiveFrames:
    """When the next picture is due, and the drawing of it."""

    #: Seconds between pictures with Animate on: about 30 a second.
    ANIMATED = 1 / 30
    #: ... and with Animate off, where the run goes at full speed and the
    #: canvas only has to follow it.
    FULL_SPEED = 0.25
    #: How long a picture waits for the worker to finish its step. It is
    #: skipped after that (the worker is busy between runs), so the window
    #: keeps handling events.
    PARK_WAIT = 0.015

    def __init__(self, view: Any, gate: StepGate) -> None:
        self._view = view
        self._gate = gate
        self._started = 0.0
        self._cost = 0.0
        self._signature: tuple | None = None

    def wait(self, animate: bool) -> float:
        """Seconds until the next picture is due (0 when it is). The run
        gets at least as long between two pictures as a picture takes, so a
        diagram that is slow to draw cannot hold it up."""
        interval = self.ANIMATED if animate else self.FULL_SPEED
        due = self._started + max(interval, 2 * self._cost)
        return max(0.0, due - time.monotonic())

    @contextmanager
    def moment(self) -> Iterator[bool]:
        """Park the worker for the block. Yields False, with nothing to
        draw, when the worker did not reach the end of its step in time."""
        with self._gate.hold(self.PARK_WAIT) as parked:
            if not parked:
                # Between runs: try again at the next picture's time.
                self._started = time.monotonic()
                yield False
                return
            self._started = time.monotonic()
            try:
                yield True
                self.paint_now()
            finally:
                self._cost = time.monotonic() - self._started

    def paint_now(self) -> None:
        """Paint what has changed in the window, while no worker runs or it
        is parked. Qt would paint it from the event loop, against the running
        worker, and each item's Python paint code would wait for the
        interpreter lock. Only the scene's update and the window's repaint
        are sent: input and timers wait for the event loop."""
        view = self._view
        QCoreApplication.sendPostedEvents(
            view.scene(), QEvent.Type.MetaCall.value)
        QCoreApplication.sendPostedEvents(
            None, QEvent.Type.LayoutRequest.value)
        QCoreApplication.sendPostedEvents(
            view.window(), QEvent.Type.UpdateRequest.value)

    def draw(self, blocks: Any, *, model: Any, system_state: Any,
             cap_data: tuple | None = None) -> None:
        """Repaint the canvas, unless nothing it shows has changed. Many
        steps change nothing: the start of a run is thousands of them.
        Call it inside `moment`."""
        signature = _live_state_signature(blocks, cap_data, model,
                                          system_state)
        if signature == self._signature:
            return
        self._signature = signature
        self._view.update_live_states(
            blocks, cap_data=cap_data, model=model,
            phase=getattr(system_state, "current_phase", None))


class InputHold(QObject):
    """Park the worker from an input event until the window has dealt with it.

    Each Qt call the window makes hands the interpreter to a busy worker and
    waits to get it back, so a click that rebuilds a panel took several times
    as long as with nothing running. The worker is held for the event itself
    and for what it puts off to the next turn of the event loop: a refresh,
    and the painting.

    The filter sits on the application's windows, which get every input event
    before a widget does. A filter on the application would be called, against
    the running worker, for every event there is.
    """

    _PRESSES = frozenset((
        QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
        QEvent.Type.MouseButtonDblClick, QEvent.Type.KeyPress,
        QEvent.Type.KeyRelease, QEvent.Type.Wheel))

    def __init__(self, gate: StepGate, frames: LiveFrames) -> None:
        super().__init__()
        self._gate, self._frames = gate, frames
        self._windows: list[Any] = []
        self._held = self._closed = False
        self._turns = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._turn)
        self.watch_windows()

    def watch_windows(self) -> None:
        """Also watch the windows opened since the last call: a menu, a
        dialog or a floating panel is a window of its own."""
        windows = QGuiApplication.topLevelWindows()
        for window in windows:
            if window not in self._windows:
                window.installEventFilter(self)
        self._windows = windows

    def eventFilter(self, _obj, event) -> bool:  # noqa: N802 - Qt's name
        kind = event.type()
        if kind in self._PRESSES or (
                kind == QEvent.Type.MouseMove
                and event.buttons() != event.buttons().NoButton):
            self.take()
        return False

    def take(self) -> bool:
        """Hold the worker until the event loop has come round. Returns
        whether it is parked. Does nothing after `close`: the worker can end
        inside `during`, while a dialog is open."""
        if self._closed:
            return False
        if not self._held:
            self._held = True
            self._gate.begin_hold(LiveFrames.PARK_WAIT)
        # Two turns: what the event puts off is queued behind the first.
        self._turns = 2
        self._timer.start()
        return self._gate.parked

    def let_go(self) -> None:
        """Let the worker go on now: the window is about to wait for it."""
        self._release()

    @contextmanager
    def during(self) -> Iterator[bool]:
        """Hold the worker for the block, even if it handles events, and
        then as `take` does."""
        with self._gate.hold(LiveFrames.PARK_WAIT) as parked:
            try:
                yield parked
            finally:
                self.take()

    def _turn(self) -> None:
        self._turns -= 1
        if self._turns > 0:
            self._timer.start()
            return
        try:
            self._frames.paint_now()
        finally:
            self._release()

    def _release(self) -> None:
        if self._held:
            self._held = False
            self._gate.end_hold()

    def close(self) -> None:
        """The worker has ended, or is about to."""
        self._closed = True
        self._timer.stop()
        for window in QGuiApplication.topLevelWindows():
            window.removeEventFilter(self)
        self._windows = []
        self._release()
        self.deleteLater()
