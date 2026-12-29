"""Right-aligned columns of numbers, with the heading over them.

Figures are compared by their place value, so units have to stand under
units: that needs the right edge, not the left.  Name the columns that hold
numbers once, when the table is built; a delegate does the rest, only for the
cells on screen, so a large model costs nothing extra.
"""
from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRect, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QLineEdit, QStyle,
                               QStyledItemDelegate, QStyleOptionHeader,
                               QStyleOptionViewItem, QTableWidget,
                               QTableWidgetItem, QTreeWidget)

LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


class NumberDelegate(QStyledItemDelegate):
    """Draws a cell against the right edge, whatever the item says."""

    def initStyleOption(self, option: QStyleOptionViewItem,
                        index: QModelIndex | QPersistentModelIndex) -> None:
        super().initStyleOption(option, index)
        option.displayAlignment = RIGHT


class SortHeader(QHeaderView):
    """A table heading whose sort arrow stands clear of a right-aligned text.

    The style draws the arrow at the right edge whatever the alignment, over
    the end of a number column's heading; here it goes to the left edge of
    such a section, and a heading too long for the room left is elided.
    """

    #: room for the arrow: its width and the gap on each side of it
    ARROW, GAP = 8, 4

    def __init__(self, table: QTableWidget) -> None:
        super().__init__(Qt.Orientation.Horizontal, table)
        # What a table view gives the header it makes for itself.
        self.setSectionsClickable(True)
        self.setHighlightSections(True)

    def _arrow_on_the_left(self, section: int) -> bool:
        if not self.isSortIndicatorShown() or section != self.sortIndicatorSection():
            return False
        alignment = self.model().headerData(
            section, self.orientation(), Qt.ItemDataRole.TextAlignmentRole)
        return alignment is not None and bool(
            Qt.AlignmentFlag(alignment) & Qt.AlignmentFlag.AlignRight)

    def initStyleOptionForIndex(self, option: QStyleOptionHeader,  # noqa: N802
                                section: int) -> None:
        super().initStyleOptionForIndex(option, section)
        if self._arrow_on_the_left(section):
            option.sortIndicator = QStyleOptionHeader.SortIndicator.None_  # type: ignore[attr-defined]
            option.text = option.fontMetrics.elidedText(
                option.text, Qt.TextElideMode.ElideRight,
                self.sectionSize(section) - self.ARROW - 4 * self.GAP)

    def paintSection(self, painter: QPainter, rect: QRect, section: int) -> None:  # noqa: N802
        super().paintSection(painter, rect, section)
        if not self._arrow_on_the_left(section):
            return
        arrow = QStyleOptionHeader()
        arrow.initFrom(self)
        arrow.rect = QRect(rect.left() + self.GAP, rect.center().y() - self.ARROW // 2 + 2,
                           self.ARROW, self.ARROW)
        # As the style's own: an ascending order is drawn as SortDown.
        arrow.sortIndicator = (
            QStyleOptionHeader.SortIndicator.SortDown
            if self.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
            else QStyleOptionHeader.SortIndicator.SortUp)
        self.style().drawPrimitive(
            QStyle.PrimitiveElement.PE_IndicatorHeaderArrow, arrow, painter, self)


def align_number_columns(view: QAbstractItemView, columns: Iterable[int]) -> None:
    """Right-align `columns` of `view` and their headings; the headings of the
    other columns of a table go left, over their text.

    Call it again after replacing a heading item.
    """
    if isinstance(view, QTableWidget):
        view.horizontalHeader().setDefaultAlignment(LEFT)
    for column in columns:
        if not is_number_column(view, column):
            view.setItemDelegateForColumn(column, NumberDelegate(view))
        if isinstance(view, QTableWidget):
            heading = view.horizontalHeaderItem(column)
            if heading is None:
                heading = QTableWidgetItem(str(column + 1))
                view.setHorizontalHeaderItem(column, heading)
            heading.setTextAlignment(RIGHT)
        elif isinstance(view, QTreeWidget):
            view.headerItem().setTextAlignment(column, RIGHT)


def is_number_column(view: QAbstractItemView, column: int) -> bool:
    return isinstance(view.itemDelegateForColumn(column), NumberDelegate)


def align_editor(view: QAbstractItemView, column: int, edit: QLineEdit) -> None:
    """Give an edit field that fills a cell its column's alignment."""
    if is_number_column(view, column):
        edit.setAlignment(RIGHT)
