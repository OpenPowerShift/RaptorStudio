"""Column headings that stay in sight while a page of tables scrolls.

The Results pages scroll as a whole: a table is as tall as its rows, so its
heading left with the top of the page. `keep_headers` slides each table's own
header down inside the table as its top scrolls away. It stays the same
header: a click still sorts and a drag still resizes.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint
from PySide6.QtWidgets import QHeaderView, QScrollArea, QTableWidget


class _Sticky(QObject):
    def __init__(self, page: QScrollArea) -> None:
        super().__init__(page)
        self._page = page
        self._moving = False
        self._watched: set[int] = set()
        page.verticalScrollBar().valueChanged.connect(self.place)
        page.verticalScrollBar().rangeChanged.connect(self.place)

    def place(self, *_args: object) -> None:
        if self._moving or self._page.widget() is None:
            return
        self._moving = True
        try:
            for table in self._page.findChildren(QTableWidget):
                header = table.horizontalHeader()
                if id(header) not in self._watched:
                    self._watched.add(id(header))
                    header.installEventFilter(self)
                if table.isVisible() and header.isVisible():
                    self._place(table, header)
        finally:
            self._moving = False

    def _place(self, table: QTableWidget, header: QHeaderView) -> None:
        above = -table.mapTo(self._page.viewport(), QPoint(0, 0)).y()
        # Not past the last row: the heading leaves with its table.
        row = table.verticalHeader().defaultSectionSize()
        room = table.height() - header.height() - row
        top = max(table.frameWidth(), min(above, room))
        if header.y() != top:
            header.move(header.x(), top)
            header.raise_()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        # A resize or a new row lets the table put its header back.
        if event.type() in (QEvent.Type.Move, QEvent.Type.Resize,
                            QEvent.Type.Show):
            self.place()
        return False


def keep_headers(page: QScrollArea) -> None:
    """Keep the headings of the tables on `page` in sight as it scrolls."""
    _Sticky(page)
