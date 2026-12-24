"""A number whose digits roll to their new value, like an odometer.

A running batch's figures change every second or two. Swapping the text says
that something changed; rolling each digit up or down also says which way and,
as a bigger change passes more digits in the same time, how fast.

It is a `QLabel` all the same: `text()` is the value it stands at (or is
rolling to), and it takes its font and colour from the stylesheet.
"""
from __future__ import annotations

import re
import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetricsF, QPainter
from PySide6.QtWidgets import QLabel, QWidget

#: seconds a change takes, and the time between two pictures of it (ms)
ROLL_SECONDS = 0.6
FRAME_MS = 40

_NUMBER = re.compile(r"[\d,]*\.?\d+")


def _value(text: str) -> float | None:
    found = _NUMBER.search(text)
    return float(found.group().replace(",", "")) if found else None


def _point(text: str) -> int:
    """Where the digits line up: the decimal point, or the number's end."""
    found = _NUMBER.search(text)
    if not found:
        return len(text)
    dot = found.group().find(".")
    return found.end() if dot < 0 else found.start() + dot


class RollingNumber(QLabel):
    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._plain = text
        self._before = ""
        self._mark: tuple[str, QColor] | None = None
        self._began = 0.0
        self._frames = QTimer(self)
        self._frames.setInterval(FRAME_MS)
        self._frames.timeout.connect(self._step)

    def show_value(self, plain: str, rich: str = "", *, roll: bool = False,
                   mark: str = "", mark_colour: str = "") -> None:
        """Stand at `plain` (drawn as `rich` when given: the same words, with
        `mark` in its own colour before them). `roll`: move there."""
        before, self._plain = self._plain, plain
        self._mark = (mark, QColor(mark_colour)) if mark else None
        self.setTextFormat(Qt.TextFormat.RichText if rich
                           else Qt.TextFormat.PlainText)
        self.setText(rich or plain)
        if not roll or before == plain or not self._may_roll(before, plain):
            self._frames.stop()
            return
        self._before = before
        self._began = time.monotonic()
        self._frames.start()

    def rolling(self) -> bool:
        return self._frames.isActive()

    def _may_roll(self, before: str, after: str) -> bool:
        from raptor.gui.ui import settings
        return (self.isVisible() and _value(before) is not None
                and _value(after) is not None
                and settings.get_bool("appearance/rolling_numbers", True)
                and not settings.get_bool("appearance/reduce_motion", False))

    def _step(self) -> None:
        if (time.monotonic() - self._began >= ROLL_SECONDS
                or not self.isVisible()):
            self._frames.stop()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt name
        if not self._frames.isActive():
            super().paintEvent(event)
            return
        done = min(1.0, (time.monotonic() - self._began) / ROLL_SECONDS)
        self._paint_rolling(1.0 - (1.0 - done) ** 3)

    def _paint_rolling(self, done: float) -> None:
        """Each digit on its own strip, `done` (0 to 1) of the way."""
        painter = QPainter(self)
        painter.setFont(self.font())
        metrics = QFontMetricsF(self.font())
        area = QRectF(self.contentsRect())
        painter.setClipRect(area)
        ink = self.palette().color(self.foregroundRole())
        x, height = area.left(), metrics.height()
        top = area.top() + (area.height() - height) / 2
        left = Qt.AlignmentFlag.AlignLeft
        if self._mark is not None:
            text, colour = self._mark
            painter.setPen(colour)
            painter.drawText(QRectF(x, top, area.width(), height), left, text)
            x += metrics.horizontalAdvance(text)
        painter.setPen(ink)
        up = (_value(self._plain) or 0.0) >= (_value(self._before) or 0.0)
        shift = _point(self._before) - _point(self._plain)
        for i, char in enumerate(self._plain):
            width = metrics.horizontalAdvance(char)
            old = (self._before[i + shift]
                   if 0 <= i + shift < len(self._before) else "")
            cell = QRectF(x, top, width + 1, height)
            if char.isdecimal() and old != char:
                start = int(old) if old.isdecimal() else 0
                steps = ((int(char) - start) if up else (start - int(char))) % 10
                at = steps * done
                whole, part = int(at), at - int(at)
                way = 1 if up else -1
                painter.save()
                painter.setClipRect(cell, Qt.ClipOperation.IntersectClip)
                for k in (0, 1):
                    digit = (start + way * (whole + k)) % 10
                    painter.drawText(
                        cell.translated(0, way * (k - part) * height), left,
                        str(digit))
                painter.restore()
            else:
                painter.drawText(cell, left, char)
            x += width
        painter.end()
