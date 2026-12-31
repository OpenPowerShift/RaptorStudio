"""A detached panel is a window: its shortcuts, its place and its end."""
from __future__ import annotations

import json
import os
from functools import partial

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QSettings, Qt
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui

PANELS = ("explorer", "library", "breakpoints", "inspector", "advisor",
          "tags", "results", "data_tables", "run")


def _pump(turns: int = 10) -> None:
    for _ in range(turns):
        QApplication.processEvents()


@pytest.fixture
def win():
    app = QApplication.instance() or QApplication([])
    QSettings().clear()
    windows = []

    def make():
        w = MainWindow()
        w._dirty = False
        w.resize(1400, 800)
        w.show()
        _pump()
        windows.append(w)
        return w
    yield make
    for w in windows:
        w._dirty = False
        w.close()
    app.processEvents()
    QSettings().clear()


def _detach(w, name):
    dock = getattr(w, f"_{name}_dock")
    w._show_panel(dock)
    w._float_panel(dock, True)
    dock.activateWindow()
    dock.setFocus()
    _pump()
    assert QApplication.activeWindow() is dock
    return dock


def _detach_at(w, dock, rect):
    w._dock_chrome_entries[dock]["float_geometry"] = rect
    w._float_panel(dock, True)


@pytest.mark.parametrize("name", PANELS)
def test_the_main_windows_shortcuts_work_from_a_detached_panel(win, name):
    w = win()
    commands = {a.shortcut().toString(): a for a in w._window_shortcuts()}
    ran = []
    for key in ("Ctrl+S", "Ctrl+Z", "F5", "F10"):
        commands[key].triggered.disconnect()
        commands[key].triggered.connect(lambda _c=False, k=key: ran.append(k))
        commands[key].setEnabled(True)
    dock = _detach(w, name)

    def press():
        ran.clear()
        target = QApplication.activeWindow()
        for key, mods in ((Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier),
                          (Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier),
                          (Qt.Key.Key_F5, Qt.KeyboardModifier.NoModifier),
                          (Qt.Key.Key_F10, Qt.KeyboardModifier.NoModifier)):
            QTest.keyClick(target, key, mods)
        return list(ran)

    assert press() == ["Ctrl+S", "Ctrl+Z", "F5", "F10"]
    # Docked again, each still answers once.
    w._redock(dock)
    w.activateWindow()
    _pump()
    assert press() == ["Ctrl+S", "Ctrl+Z", "F5", "F10"]


def test_a_detached_panel_keeps_its_own_keys(win):
    w = win()
    dock = _detach(w, "data_tables")
    table = w._data_tables_dock.widget()
    calls = []
    own = [s for s in table.findChildren(QShortcut)
           if s.key() in (QKeySequence("Ctrl+F"), QKeySequence("Ctrl+H"))
           and s.parent().isVisible()]
    for s in own:
        s.activatedAmbiguously.connect(lambda: calls.append("ambiguous"))
        s.activated.connect(partial(calls.append, s.key().toString()))
    page = next(s.parent() for s in own if s.key().toString() == "Ctrl+F")
    page.setFocus()
    for key in (Qt.Key.Key_F, Qt.Key.Key_H):
        QTest.keyClick(page, key, Qt.KeyboardModifier.ControlModifier)
        _pump()
        for box in QApplication.topLevelWidgets():
            if box.isModal() and box.isVisible():
                box.close()
    assert calls == ["Ctrl+F", "Ctrl+H"]
    assert dock.isFloating()


def test_editing_a_field_in_a_detached_panel_keeps_undo_and_copy(win):
    w = win()
    from raptor.core.fileio.model_file import load_model_file
    path = "new_docs/models/SolarFarm1.rbds"
    w._load_into_app(load_model_file(path), path)
    _pump()
    undone = []
    undo = next(a for a in w._window_shortcuts()
                if a.shortcut().toString() == "Ctrl+Z")
    undo.triggered.connect(lambda: undone.append(1))
    undo.setEnabled(True)
    dock = _detach(w, "tags")
    field = next(f for f in dock.findChildren(QLineEdit)
                 if f.isVisible() and f.isEnabled())
    field.setFocus()
    QTest.keyClicks(field, "pump")
    field.selectAll()
    QTest.keyClick(field, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QApplication.clipboard().text() == "pump"
    QTest.keyClick(field, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert field.text() == "" and not undone


def test_escape_in_a_detached_panel_reaches_a_run(win):
    w = win()
    asked = []
    w._handle_escape = lambda: asked.append(1) or True
    dock = _detach(w, "results")
    QTest.keyClick(dock, Qt.Key.Key_Escape)
    assert asked == [1] and dock.isFloating()


def test_a_window_on_a_screen_that_is_gone_comes_back(win):
    w = win()
    dock = w._inspector_dock
    screen = QGuiApplication.primaryScreen().availableGeometry()
    for lost in (QRect(5000, 200, 400, 500), QRect(-3000, 40, 400, 500),
                 QRect(100, -900, 400, 500), QRect(60, 60, 4000, 3000)):
        _detach_at(w, dock, lost)
        _pump()
        assert screen.contains(dock.geometry()), lost
        w._redock(dock)
        _pump()
    # One left partly outside on purpose stays where it is.
    _detach_at(w, dock, QRect(screen.right() - 200, 50, 400, 300))
    _pump()
    assert dock.geometry().x() == screen.right() - 200


def test_a_restored_window_and_a_first_one_fit_the_screen(win):
    src = win()
    src._float_panel(src._inspector_dock, True)
    _pump()
    blob = json.loads(json.dumps(src._layout_blob()))
    blob["chrome"]["Inspector"]["float_geometry"] = [4000, 90, 420, 500]
    w = win()
    assert w._apply_layout_blob(blob)
    _pump()
    screen = QGuiApplication.primaryScreen().availableGeometry()
    assert screen.contains(w._inspector_dock.geometry())
    w.resize(3000, 2000)
    first = w._first_float_geometry(w._results_dock)
    assert first.width() <= screen.width()
    assert first.height() <= screen.height()


def test_a_maximised_window_keeps_its_own_size_over_a_restart(win):
    src = win()
    dock = src._data_tables_dock
    src._show_panel(dock)
    _detach_at(src, dock, QRect(40, 50, 500, 360))
    _pump()
    dock.showMaximized()
    _pump()
    blob = json.loads(json.dumps(src._layout_blob()))
    saved = blob["chrome"]["Data Tables"]
    assert saved["maximized"] is True
    assert saved["float_geometry"] == [40, 50, 500, 360]
    w = win()
    assert w._apply_layout_blob(blob)
    _pump()
    dock = w._data_tables_dock
    assert dock.isFloating() and dock.isMaximized()
    dock.showNormal()
    _pump()
    assert dock.geometry().getRect() == (40, 50, 500, 360)


def test_closing_everything_is_not_blocked_and_saves_the_panel_detached(win):
    w = win()
    w._float_panel(w._inspector_dock, True)
    w._show_panel(w._results_dock)
    w._float_panel(w._results_dock, True)
    _pump()
    # The order a log-out can use: the panels' windows first.
    assert w._inspector_dock.close() and w._results_dock.close()
    chrome = w._layout_blob()["chrome"]
    assert "float_geometry" in chrome["Inspector"]
    assert w._inspector_dock.isFloating() and not w._inspector_dock.isHidden()
    assert w.close()
    _pump()
    assert not w._inspector_dock.isVisible()
    assert not w._results_dock.isVisible()


def test_closing_one_model_window_takes_its_panels_with_it(win):
    first, second = win(), win()
    for w in (first, second):
        w._float_panel(w._inspector_dock, True)
    _pump()
    assert second.close()
    _pump()
    assert not second._inspector_dock.isVisible()
    assert first._inspector_dock.isVisible()
