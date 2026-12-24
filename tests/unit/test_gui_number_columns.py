"""Columns of numbers stand against the right edge, headings included."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import (QApplication, QLineEdit, QStyleOptionViewItem,  # noqa: E402
                               QTableWidget, QTableWidgetItem, QTreeWidget)

from raptor.gui.widgets.number_columns import (LEFT, RIGHT, align_editor,  # noqa: E402
                                               align_number_columns, is_number_column)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _table() -> QTableWidget:
    table = QTableWidget(1, 3)
    table.setHorizontalHeaderLabels(["Name", "Mean", "Share"])
    for column, text in enumerate(("Pump", "1,000", "0.5")):
        table.setItem(0, column, QTableWidgetItem(text))
    align_number_columns(table, (1, 2))
    return table


def test_numbers_and_their_headings_go_right_and_names_stay(app) -> None:
    table = _table()
    assert [is_number_column(table, c) for c in range(3)] == [False, True, True]
    assert table.horizontalHeader().defaultAlignment() == LEFT
    for column in (1, 2):
        assert table.horizontalHeaderItem(column).textAlignment() == RIGHT
        option = QStyleOptionViewItem()
        table.itemDelegateForColumn(column).initStyleOption(
            option, table.model().index(0, column))
        assert option.displayAlignment == RIGHT
        assert option.text == ("1,000", "0.5")[column - 1]


def test_an_edit_field_follows_its_column(app) -> None:
    table = _table()
    name, value = QLineEdit(), QLineEdit()
    align_editor(table, 0, name)
    align_editor(table, 1, value)
    assert value.alignment() == RIGHT
    assert not name.alignment() & Qt.AlignmentFlag.AlignRight


def test_a_tree_heading_is_aligned_too(app) -> None:
    tree = QTreeWidget()
    tree.setHeaderLabels(["Time", "Type"])
    align_number_columns(tree, [0])
    assert Qt.AlignmentFlag(tree.headerItem().textAlignment(0)) == RIGHT


def test_every_number_heading_of_the_data_tables_exists(app) -> None:
    """A renamed column must not fall back to the left unnoticed."""
    from raptor.gui.ui import data_tables
    dock = data_tables.DataTablesDock()
    names = set()
    for table in dock.findChildren(data_tables._DataTable):
        for column in range(table.columnCount()):
            name = table.horizontalHeaderItem(column).text()
            names.add(name)
            assert is_number_column(table, column) == (
                name in data_tables._NUMBER_COLS), name
    assert names >= data_tables._NUMBER_COLS
