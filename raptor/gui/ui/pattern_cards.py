"""The pictures on the first page of the Patterns dialog: one card to click
for each pattern, with a small drawing of what it does."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from raptor.core.patterns import FAULT_ISOLATION
from raptor.gui.resources.design_tokens import SPACING, active_colour, px

_W, _H = 320.0, 92.0


class _Picture(QWidget):
    def __init__(self, kind: str) -> None:
        super().__init__()
        self._kind = kind
        self.setFixedHeight(px(120))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, _event: Any) -> None:            # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min(self.width() / _W, self.height() / _H)
        p.translate((self.width() - _W * scale) / 2, (self.height() - _H * scale) / 2)
        p.scale(scale, scale)
        (self._line if self._kind == FAULT_ISOLATION else self._units)(p)
        p.end()

    @staticmethod
    def _wire(p: QPainter, *points: tuple[float, float]) -> None:
        p.setPen(QPen(QColor(active_colour()["muted"]), 2))
        p.drawPolyline([QPointF(*q) for q in points])

    @staticmethod
    def _box(p: QPainter, x: float, y: float, w: float, h: float, colour: str,
             failed: bool = False) -> None:
        c = active_colour()
        rect, pen = QRectF(x, y, w, h), QColor(c[colour])
        fill = QColor(pen)
        fill.setAlpha(45)
        p.fillRect(rect, QColor(c["surface"]))
        p.setPen(QPen(pen, 2))
        p.setBrush(fill)
        p.drawRect(rect)
        if failed:
            m = rect.center()
            p.drawLine(m + QPointF(-7, -7), m + QPointF(7, 7))
            p.drawLine(m + QPointF(7, -7), m + QPointF(-7, 7))

    def _line(self, p: QPainter) -> None:
        self._wire(p, (10, 34), (310, 34))
        for x, on in ((99, True), (179, True), (276, False)):
            self._wire(p, (x, 34), (x, 64))
            colour = QColor(active_colour()["go" if on else "warn"])
            p.setPen(QPen(colour, 2))
            p.setBrush(colour if on else Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(x, 72), 8, 8)
        for x, failed in ((36, False), (116, False), (196, True)):
            self._box(p, x, 22, 46, 24, "stop" if failed else "go", failed)

    def _units(self, p: QPainter) -> None:
        self._wire(p, (10, 46), (50, 46))
        for y in (20, 72):
            self._wire(p, (50, 46), (50, y), (190, y), (190, 46))
        self._wire(p, (190, 46), (310, 46))
        for y in (8, 60):
            self._box(p, 90, y, 60, 24, "accent")
        self._box(p, 220, 33, 62, 26, "stop", True)


class PatternCard(QPushButton):
    """A pattern to choose: its picture, its name and what it is for."""

    def __init__(self, kind: str, title: str, text: str, examples: str) -> None:
        super().__init__()
        self.setObjectName("PatternCard")
        self.setAccessibleName(title)
        self.setAccessibleDescription(f"{text} {examples}")
        self.setAutoDefault(False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(*[SPACING["lg"]] * 4)
        lay.setSpacing(SPACING["sm"])
        lay.addWidget(_Picture(kind))
        c = active_colour()
        for words, style in (
                (title, f"font-size: {px(17)}px; font-weight: bold;"),
                (text, ""), (examples, f"color: {c['muted']};")):
            label = QLabel(words)
            label.setWordWrap(True)
            label.setStyleSheet(f"{style} background: transparent;")
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(label)
        self.setStyleSheet(
            f"QPushButton#PatternCard {{ background: {c['surface']}; "
            f"border: 1px solid {c['border']}; border-radius: 10px; }}"
            f"QPushButton#PatternCard:hover, QPushButton#PatternCard:focus "
            f"{{ border: 2px solid {c['accent']}; }}")

    def sizeHint(self) -> QSize:                          # noqa: N802
        return QSize(px(420), self.minimumHeight())

    def minimumSizeHint(self) -> QSize:                   # noqa: N802
        return QSize(px(280), self.minimumHeight())

    def resizeEvent(self, event: Any) -> None:            # noqa: N802
        super().resizeEvent(event)
        lay = self.layout()
        if lay is not None:
            self.setMinimumHeight(lay.totalHeightForWidth(self.width()))


__all__ = ["PatternCard"]
