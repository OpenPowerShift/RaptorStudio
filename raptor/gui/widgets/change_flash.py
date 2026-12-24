"""A soft tint over the numbers the last update changed, fading in a second.

`note(table)` remembers what a table shows; `flash(table, before)` marks the
cells that differ now, by the *Highlight changes* preference: any change that
can be seen, or only changes bigger than a share of the number.
"""
from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem, QWidget

SETTING = "appearance/highlight_changes"
#: (stored value, words): the choices of the preference
CHOICES = (("off", "Off"), ("any", "Any visible change"),
           ("1", "Changes over 1%"), ("5", "Changes over 5%"))
FADE_SECONDS = 1.2
FRAME_MS = 60

Shown = dict[tuple[str, str], tuple[str, Any]]


def least_change() -> float | None:
    """The share a number has to change by; 0 is any visible change and None
    is no highlight at all."""
    from raptor.gui.ui import settings
    if settings.get_bool("appearance/reduce_motion", False):
        return None
    chosen = str(settings.get(SETTING, "any") or "any")
    if chosen == "off":
        return None
    return {"1": 0.01, "5": 0.05}.get(chosen, 0.0)


def changed(before: tuple[str, Any], now: tuple[str, Any], least: float) -> bool:
    """Whether one figure, as (text, number), changed enough to show."""
    if before[0] == now[0]:
        return False
    old, new = before[1], now[1]
    if not isinstance(old, (int, float)) or not isinstance(new, (int, float)):
        return least == 0
    return least == 0 or abs(new - old) > least * abs(old)


def note(table: QTableWidget) -> Shown:
    """What each cell shows, by its row's name and its column's heading: rows
    move when a sorted column changes."""
    from raptor.gui.ui.results_common import RAW_VALUE_ROLE
    out: Shown = {}
    for key, item in _cells(table):
        out[key] = (item.text(), item.data(RAW_VALUE_ROLE))
    return out


def _cells(table: QTableWidget) -> list[tuple[tuple[str, str], QTableWidgetItem]]:
    heads = [h.text() if (h := table.horizontalHeaderItem(c)) is not None else ""
             for c in range(table.columnCount())]
    out = []
    for r in range(table.rowCount()):
        first = table.item(r, 0)
        if first is None:
            continue
        name = str(first.data(Qt.ItemDataRole.UserRole) or first.text())
        for c in range(1, table.columnCount()):
            item = table.item(r, c)
            if item is not None:
                out.append(((name, heads[c]), item))
    return out


def flash(table: QTableWidget, before: Shown) -> int:
    """Tint the cells that changed since `before`; how many there are."""
    least = least_change()
    if least is None or not before:
        return 0
    now = note(table)
    items = [item for key, item in _cells(table)
             if key in before and changed(before[key], now[key], least)]
    if items:
        _Tint(table, items)
    return len(items)


class _Tint(QWidget):
    """Over the table's cells, out of the way of the mouse."""

    def __init__(self, table: QTableWidget, items: list[QTableWidgetItem]) -> None:
        super().__init__(table.viewport())
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._table, self._items = table, items
        self._began = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._step)
        self._timer.start()
        table.model().rowsRemoved.connect(self._end)
        self._cover()
        self.show()

    def _cover(self) -> None:
        self.setGeometry(self._table.viewport().rect())

    def _end(self, *_args: object) -> None:
        self._items = []
        self._timer.stop()
        self.hide()
        self.deleteLater()

    def _step(self) -> None:
        if time.monotonic() - self._began >= FADE_SECONDS:
            self._end()
            return
        self._cover()                   # scrolling moved it with the rows
        self.update()

    def paintEvent(self, _event: object) -> None:  # noqa: N802 - Qt name
        from raptor.gui.resources.design_tokens import active_colour
        left = 1 - (time.monotonic() - self._began) / FADE_SECONDS
        colour = QColor(active_colour()["accent"])
        colour.setAlphaF(max(0.0, 0.32 * left))
        painter = QPainter(self)
        seen = self.rect()
        for item in self._items:
            cell = self._table.visualItemRect(item)
            if cell.intersects(seen):
                painter.fillRect(cell, colour)
        painter.end()
