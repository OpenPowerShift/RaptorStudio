"""How the canvas shows a pattern (#759): a mark on every element that is part
of one, and inside its hierarchy a bar that names it and opens its answers.

The mark is a child of the element's item, so that it moves, hides and goes
with it, and no element class has to know about patterns.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QGraphicsItem, QPushButton

from raptor.core import patterns as records
from raptor.gui import i18n
from raptor.gui.resources import icons
from raptor.gui.resources.design_tokens import ThemeManager, active_colour

_SIZE = 20.0


def kind_name(kind: str) -> str:
    return i18n.tr("Fault isolation") if kind == records.FAULT_ISOLATION \
        else i18n.tr("Common cause")


class PatternMark(QGraphicsItem):
    """The patterns icon on a round badge, at the top left corner."""

    def __init__(self, parent: QGraphicsItem, tip: str) -> None:
        super().__init__(parent)
        rect = parent.rect() if hasattr(parent, "rect") else parent.boundingRect()
        # An oval's corner is outside it: sit on its edge instead.
        inset = 0.146 if hasattr(parent, "_hier_id") else 0.0
        self.setPos(rect.left() + inset * rect.width(), rect.top() + inset * rect.height())
        self.setToolTip(tip)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(5)

    def boundingRect(self) -> QRectF:
        return QRectF(-_SIZE / 2 - 1, -_SIZE / 2 - 1, _SIZE + 2, _SIZE + 2)

    def paint(self, painter: QPainter, _option: Any, _widget: Any = None) -> None:
        c = active_colour()
        disc = QRectF(-_SIZE / 2, -_SIZE / 2, _SIZE, _SIZE)
        painter.setPen(QPen(QColor(c["relationship"]), 1.4))
        painter.setBrush(QColor(c["surface"]))
        painter.drawEllipse(disc)
        icons.patterns_icon(c["relationship"]).paint(
            painter, disc.adjusted(3, 3, -3, -3).toRect())


def mark(view: Any) -> None:
    """Put the marks on the level that `view` shows, and take old ones off."""
    rbd = view._rbd_ref
    for kind, items in (("hier", view._hier_items), ("block", view._block_items)):
        for oid, item in items.items():
            for child in item.childItems():
                if isinstance(child, PatternMark):
                    child.scene().removeItem(child)
            anchor = records.of_element(rbd, kind, oid) if rbd is not None else None
            if anchor is None:
                continue
            record = rbd.patterns[anchor]
            name = kind_name(record["kind"])
            PatternMark(item, (
                i18n.tr("{pattern} pattern. Right-click and choose Edit Pattern… to "
                        "change its answers.") if anchor == f"{kind}:{oid}" else
                i18n.tr("Part of a {pattern} pattern. Right-click and choose Edit "
                        "Pattern… to change its answers.")).format(pattern=name))


class PatternBar(QPushButton):
    """At the top left of the canvas while a pattern's own level is shown."""

    edit = Signal(str, int)

    def __init__(self, view: Any) -> None:
        super().__init__(view)
        self._view = view
        self._level = 0
        self.setObjectName("PatternBar")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setVisible(False)
        self.clicked.connect(lambda: self.edit.emit("hier", self._level))
        view.viewport().installEventFilter(self)
        ThemeManager.instance().on_changed(self._restyle)
        self._restyle()

    def _restyle(self, _dark: bool | None = None) -> None:
        self.setIcon(icons.patterns_icon(active_colour()["relationship"]))

    def refresh(self) -> None:
        """Name the pattern that the shown level belongs to, or hide."""
        self._level = int(self._view._current_parent or 0)
        rbd = self._view._rbd_ref
        anchor = (records.of_element(rbd, "hier", self._level)
                  if rbd is not None and self._level else None)
        self.setVisible(anchor is not None)
        if anchor is not None:
            self.setText(i18n.tr("Pattern: {pattern}. Edit Pattern…").format(
                pattern=kind_name(rbd.patterns[anchor]["kind"])))
            self.setToolTip(i18n.tr("Change the answers this pattern was built from"))
            self.adjustSize()
            self._place()

    def _place(self) -> None:
        at = self._view.viewport().geometry().topLeft()
        # under the breadcrumbs, which have the corner
        self.move(at.x() + 10, at.y() + 10 + self._view._crumb_strip())
        self.raise_()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:   # noqa: N802
        try:
            if event.type() == QEvent.Type.Resize:
                self._place()
            return super().eventFilter(obj, event)
        except RuntimeError:          # the view is being torn down
            return False


__all__ = ["PatternBar", "PatternMark", "mark"]
