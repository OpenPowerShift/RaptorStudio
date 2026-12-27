"""Enter in a list-editing dialog finishes the field and never adds,
deletes or closes (#824: Enter in Spare Pools added Pool, Pool_2 …)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.main_window import MainWindow
from raptor.gui.ui.phasing_dialog import PhasingDialog
from raptor.gui.ui.pool_dialogs import _EntityDialog
from raptor.gui.ui.rates_dialog import RatesDialog

pytestmark = pytest.mark.gui
TESTS = Path(__file__).resolve().parents[1]
GOLD = TESTS / "golden"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    w = MainWindow()
    w._load_into_app(load_rbd(str(GOLD / "LadL6Full" / "input.rbd")), None)
    yield w
    w._dirty = False


def _show(dlg):
    dlg.show()
    QApplication.processEvents()


def _enter(widget):
    widget.setFocus()
    QApplication.processEvents()
    for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        QTest.keyClick(widget, key)
        QApplication.processEvents()


def _no_default(dlg):
    return [b.text() for b in dlg.findChildren(QPushButton)
            if b.isDefault() or b.autoDefault()]


def test_enter_in_a_spare_pool_field_keeps_the_pool_count(win):
    dlg = _EntityDialog(win, "SPARE_POOL_DATA")
    _show(dlg)
    n = len(dlg.rows)
    live = len(win._rbd.sections["SPARE_POOL_DATA"].rows)
    stock = dlg._editors["NewSp"]
    stock.setValue(stock.value() + 2)
    _enter(stock)
    _enter(dlg._editors["PoolName"])
    assert len(dlg.rows) == n
    assert len(win._rbd.sections["SPARE_POOL_DATA"].rows) == live
    assert dlg.isVisible()
    assert _no_default(dlg) == []
    # The field kept its edit, still waiting for Apply.
    dlg._flush_form()
    assert dlg.rows[dlg.listw.currentRow()]["NewSp"] == str(stock.value())
    dlg.reject()


@pytest.mark.parametrize("section", ["RESOURCE_DATA", "TRIGGERS"])
def test_enter_in_other_entity_dialogs_adds_nothing(win, section):
    dlg = _EntityDialog(win, section)
    _show(dlg)
    n = len(dlg.rows)
    for editor in dlg._editors.values():
        if editor.isEnabled() and editor.focusPolicy() != Qt.FocusPolicy.NoFocus:
            _enter(editor)
    assert len(dlg.rows) == n and dlg.isVisible()
    dlg.reject()


def test_enter_in_the_rates_window_adds_no_rate(win):
    dlg = RatesDialog(win, win._rbd, win._mark_dirty, picker=False)
    _show(dlg)
    dlg._add_rate()
    dlg.name_edit.setText("Highway")
    dlg.expr_edit.setText("2 * 3")
    n = len(dlg.rates)
    _enter(dlg.expr_edit)
    _enter(dlg.name_edit)
    assert len(dlg.rates) == n and dlg.isVisible()
    assert _no_default(dlg) == []
    dlg.reject()


def test_enter_in_the_phases_window_neither_adds_nor_closes(qapp):
    w = MainWindow()
    w._load_into_app(load_rbd(str(TESTS / "data" / "phase_editing" / "input.rbd")), None)
    dlg = PhasingDialog(w)
    _show(dlg)
    n = dlg._define.rowCount()
    dlg._define.setCurrentCell(0, 0)
    _enter(dlg._define)
    assert dlg._define.rowCount() == n
    assert w._rbd.counts["Phases"] == n
    assert dlg.isVisible()
    assert _no_default(dlg) == []
    dlg.reject()
    w._dirty = False
