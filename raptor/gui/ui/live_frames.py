"""Live pictures of a simulation that runs on a worker thread.

An animated run and debug Continue both show their run through one
`LiveFrames`. Each picture is drawn with the worker parked between two steps
(`StepGate.hold`), so it shows one consistent moment of the run.
"""
from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent

from raptor.core.debug.step_gate import StepGate
from raptor.gui.ui.window_support import _live_state_signature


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
