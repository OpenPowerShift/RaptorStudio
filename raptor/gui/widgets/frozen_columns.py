"""A table whose first columns stay in sight while the others scroll.

Qt has no fixed columns. As in its own "frozen column" example, a second view
of the same model lies over the left edge and shows only those columns. It
shares the selection, the row heights, the hidden rows and the scrolling; the
table itself stays the one widget that other code talks to.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QTableView, QTableWidget, QTableWidgetItem,
)


class FrozenColumnsTable(QTableWidget):
    """A `QTableWidget` with its first `frozen` columns fixed."""

    def __init__(self, rows: int, columns: int, frozen: int) -> None:
        super().__init__(rows, columns)
        self._frozen = frozen
        per_pixel = QAbstractItemView.ScrollMode.ScrollPerPixel
        self.setHorizontalScrollMode(per_pixel)
        self.setVerticalScrollMode(per_pixel)
        self.fixed = fixed = QTableView(self)
        fixed.setObjectName("FrozenColumns")
        fixed.setFrameShape(QTableView.Shape.NoFrame)
        fixed.setModel(self.model())
        fixed.setSelectionModel(self.selectionModel())
        fixed.setSelectionBehavior(self.selectionBehavior())
        fixed.setVerticalScrollMode(per_pixel)
        fixed.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        fixed.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        fixed.verticalHeader().setVisible(False)
        fixed.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive)
        fixed.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # The keyboard stays with the table, which moves through every column.
        fixed.setFocusProxy(self)
        fixed.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        fixed.customContextMenuRequested.connect(
            self.customContextMenuRequested)
        fixed.clicked.connect(
            lambda i: self.cellClicked.emit(i.row(), i.column()))
        for column in range(frozen, columns):
            fixed.setColumnHidden(column, True)
        self.horizontalHeader().sectionResized.connect(self._on_column)
        fixed.horizontalHeader().sectionResized.connect(self._on_fixed_column)
        self.verticalHeader().sectionResized.connect(
            lambda row, _old, new: fixed.setRowHeight(row, new) if new else None)
        self.verticalScrollBar().valueChanged.connect(
            fixed.verticalScrollBar().setValue)
        fixed.verticalScrollBar().valueChanged.connect(
            self.verticalScrollBar().setValue)
        for row in range(rows):
            fixed.setRowHeight(row, self.rowHeight(row))
        self._place()

    # -- one size, one place -------------------------------------------------

    def _on_column(self, column: int, _old: int, new: int) -> None:
        if column < self._frozen:
            self.fixed.setColumnWidth(column, new)
            self._place()

    def _on_fixed_column(self, column: int, _old: int, new: int) -> None:
        if column < self._frozen and self.columnWidth(column) != new:
            self.setColumnWidth(column, new)

    def _fixed_width(self) -> int:
        return sum(self.columnWidth(c) for c in range(self._frozen))

    def _place(self) -> None:
        header = self.horizontalHeader().height()
        self.fixed.horizontalHeader().setFixedHeight(max(header, 1))
        self.fixed.setGeometry(
            self.frameWidth(), self.frameWidth(), self._fixed_width() + 2,
            self.viewport().height() + header)

    def updateGeometries(self) -> None:  # noqa: N802 - Qt name
        super().updateGeometries()
        if hasattr(self, "fixed"):
            self._place()

    def setRowHidden(self, row: int, hide: bool) -> None:  # noqa: N802
        super().setRowHidden(row, hide)
        self.fixed.setRowHidden(row, hide)

    # -- where a point or a cell is --------------------------------------------

    def columnAt(self, x: int) -> int:  # noqa: N802
        """The column seen at `x`: a fixed one covers what scrolled under it."""
        return (self.fixed.columnAt(x) if x < self._fixed_width()
                else super().columnAt(x))

    def itemAt(self, *at: Any) -> QTableWidgetItem | None:  # noqa: N802
        pos = at[0] if isinstance(at[0], QPoint) else QPoint(*at)
        row, column = self.rowAt(pos.y()), self.columnAt(pos.x())
        return self.item(row, column) if row >= 0 and column >= 0 else None

    def scrollTo(self, index: Any, hint: Any =  # noqa: N802
                 QAbstractItemView.ScrollHint.EnsureVisible) -> None:
        """Never leaves the cell behind the fixed columns."""
        if index.column() < self._frozen:
            bar = self.horizontalScrollBar()
            at = bar.value()
            super().scrollTo(index, hint)
            bar.setValue(at)            # it is in sight wherever that is
            return
        super().scrollTo(index, hint)
        behind = self._fixed_width() - self.visualRect(index).left()
        if behind > 0:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - behind)
