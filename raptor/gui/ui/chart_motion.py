"""Playing a chart: a clock that uncovers what a `ChartWidget` shows."""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal

from raptor.gui.ui.chart_widget import ChartWidget

#: Milliseconds between frames (about 30 a second).
FRAME_MS = 33
#: The longest step one frame may take. A busy window slows the drawing down
#: rather than skipping the part the reader was meant to see.
MAX_STEP = 0.1


class RevealClock(QObject):
    """Moves one chart's reveal from 0 to 1 over a given time.

    Never started on its own: the reader presses a button, and callers check
    the Reduce motion setting first."""

    #: seconds since the start, for every frame
    ticked = Signal(float)
    finished = Signal()

    def __init__(self, chart: ChartWidget) -> None:
        super().__init__(chart)
        self._chart = chart
        self._seconds = 0.0
        self._elapsed = 0.0
        self._last = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._tick)

    def is_running(self) -> bool:
        return self._timer.isActive()

    def elapsed(self) -> float:
        return self._elapsed

    def start(self, seconds: float, at: float = 0.0) -> None:
        """Draw the chart over `seconds`, from `at` seconds in."""
        self._seconds = max(0.0, seconds)
        self._last = time.monotonic()
        self._timer.start()
        self.seek(at)

    def seek(self, elapsed: float) -> None:
        """Show the chart as it is `elapsed` seconds in."""
        self._elapsed = max(0.0, elapsed)
        if self._seconds <= 0 or self._elapsed >= self._seconds:
            self._chart.set_reveal(None)
            self._timer.stop()
            self.ticked.emit(self._elapsed)
            self.finished.emit()
            return
        self._chart.set_reveal(self._elapsed / self._seconds)
        self.ticked.emit(self._elapsed)

    def pause(self) -> None:
        self._timer.stop()

    def finish(self) -> None:
        """Stop, and show the whole chart."""
        self._timer.stop()
        self._chart.set_reveal(None)

    def _tick(self) -> None:
        now = time.monotonic()
        step, self._last = min(MAX_STEP, now - self._last), now
        self.seek(self._elapsed + step)
