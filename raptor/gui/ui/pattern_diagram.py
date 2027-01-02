"""The Patterns dialog's diagram: click a block to see what its failure does.

It draws the pattern with the canvas's own shapes (blocks, a hierarchy oval,
round nodes). Any number of blocks fits: the chosen block and its neighbours
are drawn, the rest are a dashed "12 more" box on each side, and a strip of
bars above a long line shows where the lost flow comes from.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from raptor.api.patterns import Answers, Figures
from raptor.core.patterns import FAULT_ISOLATION
from raptor.gui import i18n
from raptor.gui.resources.design_tokens import active_colour, px

#: The index that stands for the common cause block.
CAUSE = -1
#: The most blocks drawn one by one.
_SHOWN = 5
_CENTRE = Qt.AlignmentFlag.AlignCenter


def short(number: float) -> str:
    """A time in a few characters: 5,000 or 350k or 1.2M."""
    if number >= 1e6:
        return f"{number / 1e6:.3g}M"
    if number >= 1e4:
        return f"{number / 1e3:.3g}k"
    if number >= 100:
        return f"{number:,.0f}"
    return f"{number:.3g}"


@dataclass
class _Cell:
    """One box: member `first` alone, or members `first` to `last`."""
    first: int
    last: int

    @property
    def group(self) -> bool:
        return self.last > self.first


def cells(count: int, chosen: int) -> list[_Cell]:
    """The boxes for `count` members with `chosen` and its neighbours drawn
    one by one. A group of one is drawn as the member itself."""
    if count <= _SHOWN:
        return [_Cell(i, i) for i in range(count)]
    chosen = max(0, chosen)
    low = min(max(0, chosen - 1), count - 3)
    out = [_Cell(0, low - 1)] if low else []
    out += [_Cell(i, i) for i in range(low, low + 3)]
    if low + 3 < count:
        out.append(_Cell(low + 3, count - 1))
    return out


class PatternDiagram(QWidget):
    """Emits `picked(index)`: a member, or `CAUSE`."""

    picked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._a: Answers | None = None
        self._f: Figures | None = None
        self.chosen = 0
        self.stage = "failed"
        self._hits: list[tuple[QRectF, int, str]] = []
        self._hover = -2
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(i18n.tr("Pattern diagram"))

    # -- state ------------------------------------------------------------

    def show_state(self, a: Answers | None, f: Figures | None, chosen: int,
                   stage: str) -> None:
        self._a, self._f, self.chosen, self.stage = a, f, chosen, stage
        self.updateGeometry()
        self.setFixedHeight(self.sizeHint().height())
        self.update()

    def sizeHint(self) -> QSize:                          # noqa: N802
        if self._a is None:
            return QSize(px(560), px(190))
        if self._a.kind == FAULT_ISOLATION:
            return QSize(px(560), px(250 if self._long() else 190))
        rows = len(cells(len(self._a.members), self.chosen))
        return QSize(px(560), px(max(150, 30 + 58 * rows)))

    def _long(self) -> bool:
        return self._a is not None and len(self._a.members) > _SHOWN

    # -- input ------------------------------------------------------------

    def _at(self, pos: QPointF) -> tuple[int, str] | None:
        return next(((i, tip) for rect, i, tip in reversed(self._hits)
                     if rect.contains(pos)), None)

    def mouseMoveEvent(self, event: Any) -> None:         # noqa: N802
        hit = self._at(event.position())
        index = hit[0] if hit else -2
        if index != self._hover:
            self._hover = index
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit
                           else Qt.CursorShape.ArrowCursor)
            QToolTip.showText(event.globalPosition().toPoint(),
                              hit[1] if hit else "", self)
            self.update()

    def leaveEvent(self, _event: Any) -> None:            # noqa: N802
        self._hover = -2
        self.update()

    def mousePressEvent(self, event: Any) -> None:        # noqa: N802
        hit = self._at(event.position())
        if hit and event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit(hit[0])

    def keyPressEvent(self, event: Any) -> None:          # noqa: N802
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Up: -1,
                Qt.Key.Key_Right: 1, Qt.Key.Key_Down: 1}.get(event.key())
        if step is None or self._a is None:
            super().keyPressEvent(event)
            return
        last = len(self._a.members) - 1
        self.picked.emit(min(last, max(0, self.chosen + step)))

    # -- painting ----------------------------------------------------------

    def paintEvent(self, _event: Any) -> None:            # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._hits = []
        if self._a is not None and self._f is not None:
            if self._a.kind == FAULT_ISOLATION:
                self._paint_line(p)
            else:
                self._paint_units(p)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(active_colour()["accent"]), 1, Qt.PenStyle.DotLine))
            p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()

    def _font(self, p: QPainter, size: int, bold: bool = False) -> None:
        font = QFont(self.font())
        font.setPixelSize(px(size))
        font.setBold(bold)
        p.setFont(font)

    def _state_colour(self, state: str) -> QColor:
        c = active_colour()
        return QColor(c[{"good": "go", "failed": "stop", "waits": "warn",
                         "new": "relationship", "plain": "accent"}[state]])

    def _line(self, p: QPainter, *points: tuple[float, float]) -> None:
        p.setPen(QPen(QColor(active_colour()["muted"]), 1.5))
        for a, b in pairwise(points):
            p.drawLine(QPointF(*a), QPointF(*b))

    def _text(self, p: QPainter, rect: QRectF, text: str, size: int = 11,
              colour: str = "text", bold: bool = False,
              align: Qt.AlignmentFlag = _CENTRE) -> None:
        self._font(p, size, bold)
        while size > 9 and p.fontMetrics().horizontalAdvance(text) > rect.width():
            size -= 1            # a smaller name says more than half a name
            self._font(p, size, bold)
        p.setPen(QColor(active_colour()[colour]))
        p.drawText(rect, align, p.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideMiddle, int(rect.width())))

    def _badge(self, p: QPainter, x: float, bottom: float, text: str, state: str) -> None:
        self._font(p, 10, True)
        w = p.fontMetrics().horizontalAdvance(text) + px(12)
        rect = QRectF(x - w / 2, bottom - px(16), w, px(16))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._state_colour(state))
        p.drawRoundedRect(rect, px(7), px(7))
        p.setPen(QColor(active_colour()["surface"]))
        p.drawText(rect, _CENTRE, text)

    def _round(self, p: QPainter, x: float, y: float, r: float, state: str,
               text: str = "") -> None:
        colour = self._state_colour(state)
        p.setPen(QPen(colour, 2))
        p.setBrush(QColor(active_colour()["surface"]))
        p.drawEllipse(QPointF(x, y), r, r)
        if text:
            self._text(p, QRectF(x - r, y - r, 2 * r, 2 * r), text, 10)

    def _end(self, p: QPainter, x: float, y: float, text: str) -> None:
        rect = QRectF(x - px(17), y - px(12), px(34), px(24))
        p.setPen(QPen(self._state_colour("plain"), 2))
        p.setBrush(QColor(active_colour()["surface"]))
        p.drawRoundedRect(rect, px(12), px(12))
        self._text(p, rect, text, 10)

    def _box(self, p: QPainter, rect: QRectF, cell: _Cell, state: str) -> None:
        """A member, or the box that stands for several."""
        assert self._a is not None and self._f is not None
        i, count = cell.first, len(self._a.members)
        target = i
        if cell.group:       # a click goes to the nearest one it hides
            target = cell.last if cell.first == 0 and self.chosen > cell.last else cell.first
        self._frame(p, rect, state, heavy=not cell.group and i == self.chosen,
                    dashed=cell.group, hover=self._hover == target)
        x, w, y = rect.x() + 1, rect.width() - 2, rect.y()
        if cell.group:
            size = cell.last - cell.first + 1
            self._text(p, QRectF(x, y + px(8), w, px(18)),
                       i18n.tr("{count} more").format(count=size), 12, bold=True)
            self._text(p, QRectF(x, y + px(26), w, px(14)), i18n.tr(
                "{first} to {last}").format(first=cell.first + 1, last=cell.last + 1),
                10, "muted")
            tip = i18n.tr("Click to go to {name}").format(
                name=self._a.members[target].name)
        else:
            name = self._a.members[i].name
            self._text(p, QRectF(x, y + px(4), w, px(16)), name, 12, bold=True)
            self._text(p, QRectF(x, y + px(20), w, px(13)),
                       "MTTF " + short(self._f.life[i]), 10)
            self._text(p, QRectF(x, y + px(33), w, px(13)),
                       "MTTR " + short(self._f.repair[i]), 10)
            tip = i18n.tr("{name}, {number} of {count}: click to make it fail").format(
                name=name, number=i + 1, count=count)
        self._hits.append((rect, target, tip))

    def _frame(self, p: QPainter, rect: QRectF, state: str, *, heavy: bool,
               dashed: bool = False, hover: bool = False) -> None:
        colour = self._state_colour(state)
        fill = QColor(colour)
        fill.setAlpha(60 if hover else 28)
        p.setBrush(QColor(active_colour()["surface"]))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRect(rect)
        p.setBrush(fill)
        p.setPen(QPen(colour, 3 if heavy or hover else 1.6,
                      Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine))
        p.drawRect(rect)

    # -- fault isolation ----------------------------------------------------

    def _member_state(self, i: int) -> str:
        if self.stage == "repaired":
            return "good"
        if i == self.chosen:
            return "failed"
        if self.stage == "failed" or (self.stage == "isolated" and i > self.chosen):
            return "waits"
        return "good"

    def _paint_line(self, p: QPainter) -> None:  # noqa: PLR0915 - one flat pass
        a, f = self._a, self._f
        assert a is not None and f is not None
        top = 0.0
        if self._long():
            self._paint_bars(p, QRectF(0, px(2), self.width(), px(46)))
            top = px(60)
        boxes = cells(len(a.members), self.chosen)
        y, w = top + px(56), float(self.width())
        bus = y + px(84)
        oval_w, pad = min(px(80), w * 0.115), px(38)
        start = pad + oval_w + px(8)
        pitch = (w - start - px(68)) / len(boxes)
        # room for the node between two blocks; in a small window, the names
        # need the width more
        box_w = min(px(100), pitch - min(px(36), max(px(22), pitch * 0.25)))
        gap = (pitch - box_w) / 2
        self._line(p, (px(18), y), (start + (len(boxes) - 1) * pitch + box_w, y))
        self._end(p, px(19), y, i18n.tr("In"))
        oval = QRectF(pad, y - px(24), oval_w, px(48))
        down = self.stage == "failed"
        colour = self._state_colour("failed" if down else "new")
        p.setPen(QPen(colour, 2))
        p.setBrush(QColor(active_colour()["surface"]))
        p.drawEllipse(oval)
        self._text(p, oval.adjusted(4, px(6), -4, -px(20)), i18n.tr("Isolation"), 11, bold=True)
        self._text(p, oval.adjusted(4, px(22), -4, -px(6)),
                   i18n.tr("{count} blocks").format(count=len(a.members)), 10, "muted")
        self._hits.append((oval, self.chosen, i18n.tr(
            "One ordinary block for each section. It fails with its section, "
            "and its repair time is the time to isolate.")))
        if down:
            self._badge(p, oval.center().x(), oval.top() - 4, i18n.tr("line off"), "failed")
        nodes = []
        for n, cell in enumerate(boxes):
            x = start + n * pitch
            states = {self._member_state(i) for i in (cell.first, cell.last)}
            state = "waits" if "waits" in states else states.pop()
            node = x + box_w + gap       # half way to the next block
            self._line(p, (x + box_w, y), (node, y), (node, bus))
            if n + 1 < len(boxes):
                self._line(p, (node, y), (x + pitch, y))
            rect = QRectF(x, y - px(25), box_w, px(50))
            self._box(p, rect, cell, state)
            fed = state == "good" or self.stage == "second_feed"
            self._round(p, node, y, px(9), "good" if fed else "waits")
            flow = sum(f.flows[cell.first:cell.last + 1]) if fed else 0
            self._text(p, QRectF(node - px(58), y + px(48), px(54), px(16)), f"{flow:,}",
                       11, "text" if fed else "warn", bold=True,
                       align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if state == "failed":
                self._badge(p, rect.center().x(), rect.top() - 4, i18n.tr("failed"), state)
            elif state == "waits":
                self._badge(p, rect.center().x(), rect.top() - 4, i18n.tr("no flow"), state)
            nodes.append(node)
        out = w - px(62)
        self._line(p, (nodes[0], bus), (w - px(20), bus))
        self._text(p, QRectF(nodes[0], bus + px(4), px(150), px(16)),
                   i18n.tr("flow to each load"), 10, "muted")
        self._round(p, out, bus, px(16), "plain", f"1/{len(a.members)}")
        self._end(p, w - px(20), bus, i18n.tr("Out"))

    def _paint_bars(self, p: QPainter, rect: QRectF) -> None:
        """Every member as a bar: taller loses more flow."""
        assert self._a is not None and self._f is not None
        c, parts = active_colour(), self._f.parts
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["surface"]))
        p.drawRoundedRect(rect, 4, 4)
        top, step = max(parts, default=0) or 1.0, rect.width() / max(1, len(parts))
        for i, part in enumerate(parts):
            h = max(px(3), (rect.height() - px(6)) * part / top)
            bar = QRectF(rect.x() + i * step + 0.5, rect.bottom() - h,
                         max(1.0, step - 1), h)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._state_colour("failed" if i == self.chosen else "plain"))
            p.drawRect(bar)
            self._hits.append((
                QRectF(rect.x() + i * step, rect.y(), step, rect.height()), i,
                i18n.tr("{name} loses {flow} on average").format(
                    name=self._a.members[i].name, flow=f"{part:.3g}")))

    # -- common cause --------------------------------------------------------

    def _paint_units(self, p: QPainter) -> None:
        a, f = self._a, self._f
        assert a is not None and f is not None
        boxes = cells(len(a.members), max(0, self.chosen))
        w, height = float(self.width()), float(self.height())
        y = height / 2
        fork, join = px(66), w * 0.56
        box_x, box_w = fork + px(64), px(108)
        cause = QRectF(join + (w - join) * 0.26, y - px(25), px(122), px(50))
        stopped = self.chosen == CAUSE and self.stage != "back"
        self._line(p, (px(20), y), (fork, y))
        self._line(p, (join, y), (w - px(20), y))
        for n, cell in enumerate(boxes):
            row = y + (n - (len(boxes) - 1) / 2) * px(58)
            self._line(p, (fork, y), (fork, row), (join, row), (join, y))
            failed = (self.stage != "back" and not cell.group
                      and cell.first == self.chosen)
            state = "waits" if stopped else "failed" if failed else "good"
            self._box(p, QRectF(box_x, row - px(24), box_w, px(48)), cell, state)
            flow = (0 if stopped else
                    sum(f.flows[cell.first:cell.last + 1]) if not failed else 0)
            self._text(p, QRectF(box_x + box_w + px(4), row - px(18),
                                 join - box_x - box_w - px(8), px(16)),
                       i18n.tr("flow {flow}").format(flow=f"{flow:,}"), 10,
                       "text" if flow else "warn", bold=True)
            if stopped or failed:
                self._badge(p, fork + px(34), row + px(8),
                            i18n.tr("stopped") if stopped else i18n.tr("failed"), state)
        self._end(p, px(20), y, i18n.tr("In"))
        self._round(p, fork, y, px(9), "plain")
        self._round(p, join, y, px(16), "plain", f"{f.needed}/{len(a.members)}")
        self._frame(p, cause, "failed" if stopped else "good", heavy=stopped,
                    hover=self._hover == CAUSE)
        self._text(p, QRectF(cause.x() + 3, cause.y() + px(4), cause.width() - 6, px(16)),
                   "Common_Cause", 12, bold=True)
        self._text(p, QRectF(cause.x(), cause.y() + px(20), cause.width(), px(13)),
                   "MTTF " + short(f.between), 10)
        self._text(p, QRectF(cause.x(), cause.y() + px(33), cause.width(), px(13)),
                   "MTTR " + short(f.restore), 10)
        self._hits.append((cause, CAUSE, i18n.tr("Click to stop all units at once")))
        if stopped:
            self._badge(p, cause.center().x(), cause.top() - 4, i18n.tr("failed"), "failed")
        self._end(p, w - px(20), y, i18n.tr("Out"))


__all__ = ["CAUSE", "PatternDiagram", "cells", "short"]
