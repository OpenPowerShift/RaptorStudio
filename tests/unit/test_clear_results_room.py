"""Clear Results gives the canvas back the room a finished run took (#767)."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from raptor.core.fileio.model_file import load_model_file
from raptor.gui.ui.main_window import MainWindow

MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"


@pytest.fixture
def win():
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w.resize(1400, 1000)
    w.show()
    w._load_into_app(load_model_file(MODEL), None)
    app.processEvents()
    w._give_canvas_room(force=True)
    QTest.qWait(50)
    w._results_dock.raise_()
    w._confirm_clear_results = lambda: True
    yield w
    w._dirty = False
    w.close()


def _present(win) -> int:
    win._present_results()
    QTest.qWait(50)
    return win._results_dock.height()


def test_clear_results_gives_the_room_back(win):
    before = win._results_dock.height()
    assert before < 280
    assert _present(win) > before + 100
    win._clear_results_clicked()
    QTest.qWait(50)
    assert win._results_dock.height() <= max(
        before, win._results_dock.minimumSizeHint().height()) + 2


def test_clear_results_keeps_a_height_the_user_chose(win):
    grown = _present(win)
    win.resizeDocks([win._results_dock], [grown - 90], Qt.Orientation.Vertical)
    QTest.qWait(50)
    chosen = win._results_dock.height()
    assert chosen != grown
    win._clear_results_clicked()
    QTest.qWait(50)
    assert win._results_dock.height() == chosen


def test_clear_results_releases_the_height_the_results_needed(win):
    """The dock kept the finished run's minimum, so the canvas stayed short."""
    dock = win._results_dock
    before, floor = dock.height(), dock.minimumHeight()
    _present(win)
    dock.setMinimumHeight(before + 60)          # as a shown result leaves it
    win._clear_results_clicked()
    QTest.qWait(50)
    assert dock.minimumHeight() == floor
    assert abs(dock.height() - before) <= 2


def _live_log_rows(win) -> int:
    return win._live_log_panel.tree.topLevelItemCount()


def test_clear_results_empties_and_closes_the_live_log(win):
    """It has nothing to show without the results of the run it lists."""
    win._on_step()
    QTest.qWait(50)
    assert _live_log_rows(win) and not win._live_log_dock.isHidden()
    win._on_step_terminate()
    for _ in range(100):
        QTest.qWait(50)
        if win._results_are_displayed() and win._step_session is None:
            break
    win._show_live_log_dock(True)
    win._clear_results_clicked()
    QTest.qWait(50)
    assert _live_log_rows(win) == 0
    assert win._live_log_dock.isHidden()
    assert not win._live_log_toggle_action.isChecked()
    assert not win._live_log_toggle_action.isEnabled()
    assert not win._inspector_dock.isHidden()


def test_clear_results_leaves_the_log_of_an_open_stepped_run(win):
    win._on_step()
    QTest.qWait(50)
    rows = _live_log_rows(win)
    win._discard_results()
    assert _live_log_rows(win) == rows > 0
    assert not win._live_log_dock.isHidden()
    win._invalidate_step_session()
