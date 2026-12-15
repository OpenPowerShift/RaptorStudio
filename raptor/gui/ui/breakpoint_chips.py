"""Small breakpoint badges anchored on canvas elements."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QGraphicsItem

from raptor.gui.resources.design_tokens import active_colour
from raptor.gui.ui.contrast import readable_text_colour


class BreakpointChip(QGraphicsItem):
    """A tiny badge (glyph + optional count) attached to one element.

    Drawn in scene units (not ``ItemIgnoresTransformations``) so the badge
    stays proportional to blocks and nodes when the canvas zooms, and is
    measured from the element's actual shape rather than its padded
    bounding rect so it sits snug against the corner.
    """

    HEIGHT = 18.0

    def __init__(self, text: str, tooltip: str, on_click: Callable[[], None],
                 *, dimmed: bool = False, warn: bool = False,
                 log_only: bool = False) -> None:
        super().__init__()
        self._text = str(text)
        self._glyph = self._text[:1]
        self._count = self._text[1:] if self._glyph in ("●", "✎") else ""
        self._on_click = on_click
        self._dimmed = dimmed
        self._warn = warn
        self._log_only = log_only
        self._font = QFont("sans-serif")
        self._font.setPixelSize(max(9, round(self.HEIGHT * 0.62)))
        self._font.setBold(True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setZValue(30)
        self._w = self._measure_width()

    def _measure_width(self) -> float:
        metrics = QFontMetricsF(self._font)
        if self._glyph == "●":
            diameter = self.HEIGHT * 0.44
            if self._count:
                return max(
                    self.HEIGHT,
                    diameter + 2.0
                    + metrics.horizontalAdvance(self._count) + 9.0)
            return self.HEIGHT
        return max(
            self.HEIGHT,
            metrics.horizontalAdvance(self._text) + 10.0)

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
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(ink))
        if self._glyph == "●":
            # Draw the state dot geometrically: a font glyph's optical
            # centre sits low and made the circle look off-centre.
            diameter = self.HEIGHT * 0.44
            cy = rect.center().y()
            if self._count:
                metrics = QFontMetricsF(self._font)
                text_w = metrics.horizontalAdvance(self._count)
                total = diameter + 2.0 + text_w
                left = rect.center().x() - total / 2.0
                dot_rect = QRectF(left, cy - diameter / 2.0,
                                  diameter, diameter)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(ink))
                painter.drawEllipse(dot_rect)
                painter.setPen(QPen(ink))
                painter.setFont(self._font)
                text_rect = QRectF(left + diameter + 2.0, rect.top(),
                                  text_w + 2.0, rect.height())
                painter.drawText(
                    text_rect,
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    self._count)
            else:
                dot_rect = QRectF(rect.center().x() - diameter / 2.0,
                                  cy - diameter / 2.0,
                                  diameter, diameter)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(ink))
                painter.drawEllipse(dot_rect)
        else:
            painter.setFont(self._font)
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
    """Scene point at an item's visual top-right corner.

    Blocks and nodes carry generous painting bounds for their labels and
    corner badges; anchoring to ``sceneBoundingRect`` floated the chip
    well away from the shape. Use the item's own rect when it has one.
    """
    try:
        rect = item.rect()
        if rect is not None and hasattr(item, "mapToScene"):
            return item.mapToScene(rect.topRight())
    except Exception:
        pass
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
