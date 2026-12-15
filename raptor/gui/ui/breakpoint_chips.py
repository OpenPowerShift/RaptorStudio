"""Small fixed-size breakpoint chips anchored on canvas elements."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QGraphicsItem

from raptor.gui.resources.design_tokens import active_colour, px
from raptor.gui.ui.contrast import readable_text_colour


class BreakpointChip(QGraphicsItem):
    """A tiny badge (glyph + optional count) attached to one element."""

    HEIGHT = float(max(24, px(22)))

    def __init__(self, text: str, tooltip: str, on_click: Callable[[], None],
                 *, dimmed: bool = False, warn: bool = False,
                 log_only: bool = False) -> None:
        super().__init__()
        self._text = text
        self._on_click = on_click
        self._dimmed = dimmed
        self._warn = warn
        self._log_only = log_only
        self._font = QFont("sans-serif", 8)
        self._font.setBold(True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations,
                     True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setZValue(30)
        metrics = self._metrics()
        self._w = max(self.HEIGHT, metrics + 14.0)

    def _metrics(self) -> float:
        from PySide6.QtGui import QFontMetricsF
        return float(QFontMetricsF(self._font).horizontalAdvance(self._text))

    def boundingRect(self) -> QRectF:  # noqa: N802
        # Anchored at the element's top-right corner, extending outward.
        return QRectF(0.0, -self.HEIGHT, self._w, self.HEIGHT)

    @staticmethod
    def fill_colour(colour_map: dict, *, dimmed: bool = False,
                    warn: bool = False, log_only: bool = False) -> QColor:
        """Chip fill with >=3:1 contrast against the canvas in every theme."""
        if dimmed:
            # A muted grey is clearly dimmer than the accent but still a
            # 4.5:1+ interactive boundary against every theme's canvas.
            return QColor(colour_map.get("muted", "#5D7080"))
        if warn:
            return QColor(colour_map.get("warn", "#B26A00"))
        if log_only:
            return QColor(colour_map.get("relationship", "#8A4B08"))
        return QColor(colour_map.get("accent", "#1371BB"))

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        colour_map = active_colour()
        fill = self.fill_colour(colour_map, dimmed=self._dimmed,
                                warn=self._warn, log_only=self._log_only)
        ink = readable_text_colour(fill.name())
        rect = self.boundingRect().adjusted(0.5, 0.5, -0.5, -0.5)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(fill.darker(125), 1))
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(rect, 6.0, 6.0)
        if self.hasFocus():
            # Focus ring uses the same high-contrast ink as the label; the
            # theme accent used to be invisible on an accent-filled chip.
            painter.setPen(QPen(ink, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1.5, 1.5, -1.5, -1.5),
                                    5.0, 5.0)
        painter.setFont(self._font)
        painter.setPen(QPen(ink))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._text)
        painter.restore()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            if self._on_click is not None:
                self._on_click()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter,
                           Qt.Key.Key_Space):
            event.accept()
            if self._on_click is not None:
                self._on_click()
            return
        super().keyPressEvent(event)


def anchor_top_right(item) -> QPointF:
    """Scene point at an item's top-right corner."""
    rect = item.sceneBoundingRect()
    return QPointF(rect.right(), rect.top())


def anchor_link_midpoint(item) -> QPointF:
    try:
        path = item.path()
        p = path.pointAtPercent(0.5)
        return item.mapToScene(p)
    except Exception:
        rect = item.sceneBoundingRect()
        return QPointF(rect.center())
