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


@pytest.mark.parametrize("order", [Qt.SortOrder.AscendingOrder,
                                   Qt.SortOrder.DescendingOrder])
def test_the_sort_arrow_stands_clear_of_a_right_aligned_heading(app, order) -> None:
    """#783: the style drew it over the end of "Ave Flow"."""
    from PySide6.QtGui import QImage
    from raptor.gui.widgets.number_columns import SortHeader

    def picture(sorted_by: int) -> tuple[QImage, int, int]:
        table = _table()
        table.setHorizontalHeader(SortHeader(table))
        align_number_columns(table, (1, 2))
        table.setSortingEnabled(True)
        header = table.horizontalHeader()
        header.setSortIndicator(sorted_by, order)
        for column in range(3):
            table.setColumnWidth(column, 120)
        table.resize(500, 100)
        image = header.viewport().grab().toImage()
        ratio = image.devicePixelRatio()
        return image, round(120 * ratio), round(240 * ratio)

    plain, left, right = picture(0)
    marked, _, _ = picture(1)
    changed = [x for x in range(left + 2, right - 2) for y in range(plain.height())
               if plain.pixel(x, y) != marked.pixel(x, y)]
    assert changed, "no arrow was drawn"
    assert max(changed) < left + (right - left) // 4


def test_a_long_heading_is_elided_beside_its_arrow(app) -> None:
    from PySide6.QtWidgets import QStyleOptionHeader
    from PySide6.QtWidgets import QTableWidget as Table
    from raptor.gui.widgets.number_columns import SortHeader
    table = Table(1, 2)
    header = SortHeader(table)
    table.setHorizontalHeader(header)
    table.setHorizontalHeaderLabels(["Name", "Delivered capacity fraction"])
    align_number_columns(table, (1,))
    table.setSortingEnabled(True)
    header.setSortIndicator(1, Qt.SortOrder.AscendingOrder)
    table.setColumnWidth(1, 80)
    option = QStyleOptionHeader()
    option.initFrom(header)
    header.initStyleOptionForIndex(option, 1)
    assert option.text.endswith("…")
    assert table.horizontalHeaderItem(1).text() == "Delivered capacity fraction"


def test_the_results_and_data_tables_use_that_heading(app) -> None:
    from raptor.gui.ui.data_tables import DataTablesDock
    from raptor.gui.widgets.number_columns import SortHeader
    table = DataTablesDock._make_table(["ID", "Name"])
    assert isinstance(table.horizontalHeader(), SortHeader)
    assert table.horizontalHeader().sectionsClickable()
