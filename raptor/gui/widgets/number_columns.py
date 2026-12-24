"""Right-aligned columns of numbers, with the heading over them.

Figures are compared by their place value, so units have to stand under
units: that needs the right edge, not the left.  Name the columns that hold
numbers once, when the table is built; a delegate does the rest, only for the
cells on screen, so a large model costs nothing extra.
"""
from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtWidgets import (QAbstractItemView, QLineEdit, QStyledItemDelegate,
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
