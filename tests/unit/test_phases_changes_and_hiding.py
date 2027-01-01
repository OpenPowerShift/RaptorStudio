"""The Phases dialog: fixed columns, marked changes, hidden rows (#877)."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui

MODEL = "new_docs/models/Airliner1.rbds"


@pytest.fixture
def dlg():
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    from raptor.gui.ui.phasing_dialog import PhasingDialog
    QApplication.instance() or QApplication([])
    settings.set_value("startup/show_start_page", False)
    w = MainWindow()
    w._load_into_app(load_rbds(MODEL), MODEL)
    d = PhasingDialog(w)
    d.resize(900, 600)
    d.show()
    QTest.qWait(30)
    yield d
    d.close()
    w._dirty = False
    w.close()


def _table(d, kind="block"):
    d._tabs.setCurrentIndex(d._kinds.index(kind))
    return d._tables[kind]


def _phased(t):
    return [t.item(r, 1).checkState() == Qt.CheckState.Checked
            for r in range(t.rowCount())]


def _mark(t, row, col):
    return t.itemDelegate().changed_from(t.model().index(row, col)) is not None


def test_the_names_stay_while_the_phases_scroll(dlg):
    t = _table(dlg)
    dlg.resize(420, 500)
    for c in range(2, t.columnCount()):
        t.setColumnWidth(c, 200)
    QTest.qWait(20)
    bar = t.horizontalScrollBar()
    assert bar.maximum() > 0
    bar.setValue(bar.maximum())
    QTest.qWait(20)
    edge = t.fixed.width() - 3
    assert t.fixed.isVisible() and t.fixed.x() <= t.frameWidth()
    assert t.columnAt(5) == 0 and t.columnAt(edge) == 1
    assert t.itemAt(QPoint(5, 5)) is t.item(0, 0)
    # A cell reached with the keyboard is not left behind the names.
    t.setCurrentCell(0, 2)
    assert t.visualItemRect(t.item(0, 2)).left() >= t.fixed.width() - 3
    assert all(t.fixed.rowHeight(r) == t.rowHeight(r)
               for r in range(t.rowCount()))


def test_a_tick_in_the_fixed_column_is_the_tables_tick(dlg):
    t = _table(dlg)
    before = _phased(t)[0]
    index = t.model().index(0, 1)
    box = t.fixed.visualRect(index)
    QTest.mouseClick(t.fixed.viewport(), Qt.MouseButton.LeftButton,
                     pos=QPoint(box.left() + 10, box.center().y()))
    assert _phased(t)[0] != before


def test_a_cell_that_differs_from_the_phase_before_is_marked(dlg):
    t = _table(dlg)
    for c, (mode, value) in enumerate(
            [("A", 1.0), ("A", 1.0), ("A", 2.0), ("C", 0.0)], start=2):
        t.setItem(0, c, dlg._make_cell("block", mode, value))
    assert [_mark(t, 0, c) for c in range(2, 6)] == [False, False, True, True]
    text = t.itemDelegate().change_text(t.model().index(0, 5))
    assert t.item(0, 4).text() in text
    assert t.horizontalHeaderItem(4).text() in text


def test_hiding_what_is_not_phased_and_showing_it_again(dlg):
    t = _table(dlg)
    for r in range(t.rowCount()):
        t.item(r, 1).setCheckState(
            Qt.CheckState.Checked if r == 0 else Qt.CheckState.Unchecked)
    button = dlg._hide_button
    button.click()
    assert dlg._rows_shown(t) == [0]
    assert t.fixed.isRowHidden(1)
    assert str(t.rowCount() - 1) in button.text()
    # Clearing the tick leaves the row where it is.
    t.item(0, 1).setCheckState(Qt.CheckState.Unchecked)
    assert dlg._rows_shown(t) == [0]
    button.click()
    assert len(dlg._rows_shown(t)) == t.rowCount()
    assert not button.isEnabled() and button.toolTip()


@pytest.mark.parametrize("default", [False, True])
def test_a_column_command_leaves_hidden_rows_alone(dlg, default):
    t = _table(dlg)
    for r in range(t.rowCount()):
        for c in range(2, t.columnCount()):
            t.setItem(r, c, dlg._make_cell("block", "A", 3.0))
        t.item(r, 1).setCheckState(
            Qt.CheckState.Checked if r < 2 else Qt.CheckState.Unchecked)
    dlg._hide_button.click()
    t.setItem(0, 2, dlg._make_cell("block", "C", 0.0))
    t.setCurrentCell(0, 2)
    dlg._fill_column(default=default)
    changed = [r for r in range(t.rowCount())
               if t.item(r, 2).text() != dlg._make_cell(
                   "block", "A", 3.0).text()]
    assert changed == [0, 1]


def test_hidden_rows_stay_hidden_when_a_phase_is_added(dlg):
    t = _table(dlg)
    t.item(0, 1).setCheckState(Qt.CheckState.Checked)
    t.item(1, 1).setCheckState(Qt.CheckState.Unchecked)
    dlg._hide_button.click()
    shown = len(dlg._rows_shown(t))
    assert shown < t.rowCount()
    dlg._commit_cells()
    dlg._rebuild_assign()
    assert len(dlg._rows_shown(dlg._tables["block"])) == shown
