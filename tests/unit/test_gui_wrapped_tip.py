"""Long tooltips are shown wrapped; the tooltip text itself is unchanged."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPoint
from PySide6.QtGui import QAction, QHelpEvent
from PySide6.QtWidgets import QApplication, QToolTip

from raptor.gui.widgets.wrapped_tip import LINE, WRAP_FROM, show_wrapped, wrapped

LONG = ("Give every block that shares a random stream a failure and repair "
        "stream of its own, saved in the model, so a change to one block "
        "does not shift the others' draws & <keeps> the rest.\n\nUndoable")


@pytest.fixture(autouse=True)
def _qapp():
    return QApplication.instance() or QApplication([])


def test_short_and_rich_text_are_left_alone():
    assert wrapped("Run") == "Run"
    assert wrapped("x" * (WRAP_FROM - 1)) == "x" * (WRAP_FROM - 1)
    rich = "<b>bold</b> " + "y " * WRAP_FROM
    assert wrapped(rich) == rich


def test_a_long_tooltip_is_broken_into_reading_width_lines():
    shown = wrapped(LONG)
    body = shown.removeprefix("<p style='white-space:pre'>").removesuffix("</p>")
    lines = body.split("<br>")
    assert all(len(line.replace("&amp;", "&").replace("&lt;", "<")
                   .replace("&gt;", ">")) <= LINE for line in lines)
    # the paragraph break is kept, and the text is escaped, not read as HTML
    assert "" in lines and lines[-1] == "Undoable"
    assert "&amp; &lt;keeps&gt;" in body


def test_a_ribbon_button_shows_its_tooltip_wrapped_but_keeps_its_text():
    from raptor.gui.widgets.ribbon import RibbonButton
    action = QAction("Own Streams")
    action.setToolTip(LONG)
    button = RibbonButton(action, large=True)
    button.show()
    assert button.toolTip() == LONG
    event = QHelpEvent(QEvent.Type.ToolTip, QPoint(2, 2),
                       button.mapToGlobal(QPoint(2, 2)))
    assert show_wrapped(button, event)
    assert QToolTip.text() == wrapped(LONG)
    QToolTip.hideText()
    button.close()


def test_a_short_tooltip_is_left_to_qt():
    from PySide6.QtWidgets import QPushButton
    button = QPushButton("Go")
    button.setToolTip("Go there")
    event = QHelpEvent(QEvent.Type.ToolTip, QPoint(1, 1), QPoint(1, 1))
    assert not show_wrapped(button, event)


# ---- whole panels and dialogs (#376) ----------------------------------------

def _hover(widget, pos):
    """A tooltip event as Qt sends it; the text that is then shown."""
    QToolTip.hideText()
    QToolTip.showText(QPoint(0, 0), "")
    event = QHelpEvent(QEvent.Type.ToolTip, pos, widget.mapToGlobal(pos))
    QApplication.sendEvent(widget, event)
    return QToolTip.text()


@pytest.fixture
def surface():
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    from raptor.gui.widgets.wrapped_tip import keep_tooltips_wrapped
    root = QWidget()
    QVBoxLayout(root)
    keep_tooltips_wrapped(root)
    yield root
    QToolTip.hideText()
    root.close()


def test_a_field_in_a_surface_is_wrapped_and_keeps_its_text(surface):
    from PySide6.QtWidgets import QLineEdit
    field = QLineEdit()
    field.setToolTip(LONG)
    surface.layout().addWidget(field)
    surface.show()
    assert _hover(field, QPoint(3, 3)) == wrapped(LONG)
    assert field.toolTip() == LONG


def test_a_field_added_later_is_wrapped_when_the_pointer_comes_in(surface):
    from PySide6.QtWidgets import QLineEdit
    surface.show()
    field = QLineEdit()
    field.setToolTip(LONG)
    surface.layout().addWidget(field)
    field.show()
    QApplication.sendEvent(surface, QEvent(QEvent.Type.Enter))
    assert _hover(field, QPoint(3, 3)) == wrapped(LONG)


def test_cells_and_headers_are_wrapped(surface):
    from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
    table = QTableWidget(2, 1)
    for row, tip in enumerate((LONG, "short")):
        item = QTableWidgetItem("x")
        item.setToolTip(tip)
        table.setItem(row, 0, item)
    head = QTableWidgetItem("Head")
    head.setToolTip(LONG)
    table.setHorizontalHeaderItem(0, head)
    surface.layout().addWidget(table)
    surface.resize(400, 300)
    surface.show()
    QApplication.processEvents()

    def cell(row):
        return table.visualItemRect(table.item(row, 0)).center()

    assert _hover(table.viewport(), cell(0)) == wrapped(LONG)
    assert _hover(table.viewport(), cell(1)) == "short"
    assert _hover(table.horizontalHeader().viewport(),
                  QPoint(5, 5)) == wrapped(LONG)


def test_menu_entries_and_tabs_are_wrapped(surface):
    from PySide6.QtWidgets import QMenu, QTabWidget, QWidget

    from raptor.gui.widgets.wrapped_tip import wrap_tooltips
    tabs = QTabWidget()
    tabs.addTab(QWidget(), "One")
    tabs.setTabToolTip(0, LONG)
    surface.layout().addWidget(tabs)
    surface.show()
    QApplication.processEvents()
    bar = tabs.tabBar()
    assert _hover(bar, bar.tabRect(0).center()) == wrapped(LONG)

    menu = QMenu()
    menu.setToolTipsVisible(True)
    action = menu.addAction("Entry")
    action.setToolTip(LONG)
    wrap_tooltips(menu)
    menu.popup(QPoint(0, 0))
    assert _hover(menu, menu.actionGeometry(action).center()) == wrapped(LONG)
    menu.close()


def test_a_delegate_with_its_own_tooltip_is_left_alone(surface):
    from PySide6.QtWidgets import QTableWidget, QTableWidgetItem

    from raptor.gui.ui.phasing_dialog import _ChangeMarks
    from raptor.gui.widgets.wrapped_tip import _show_part
    table = QTableWidget(1, 1)
    item = QTableWidgetItem("x")
    item.setToolTip(LONG)
    table.setItem(0, 0, item)
    table.setItemDelegate(_ChangeMarks("block", table))
    surface.layout().addWidget(table)
    surface.show()
    spot = table.visualItemRect(item).center()
    event = QHelpEvent(QEvent.Type.ToolTip, spot,
                       table.viewport().mapToGlobal(spot))
    assert not _show_part(table.viewport(), event)
