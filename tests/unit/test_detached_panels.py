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
from PySide6.QtWidgets import QApplication, QLineEdit, QTableWidget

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


def _load(w):
    from raptor.core.fileio.model_file import load_model_file
    path = "new_docs/models/SolarFarm1.rbds"
    w._load_into_app(load_model_file(path), path)
    _pump()


def _select_a_block(w):
    v = w._diagram_dock.view
    v._scene.clearSelection()
    next(iter(v._block_items.values())).setSelected(True)
    _pump()


def _blocks(w):
    return len(w._rbd.sections["BLOCK_DATA"].rows)


@pytest.mark.parametrize("name", PANELS)
def test_canvas_keys_stay_out_of_detached_panels(win, name):
    w = win()
    _load(w)
    dock = _detach(w, name)
    shared = {a.shortcut().toString() for a in dock.actions()}
    canvas = {"Ctrl+A", "Ctrl+D", "Ctrl+Alt+D", "Ctrl+Shift+V", "Ctrl+G",
              "Ctrl+L", "Q", "Ctrl+2", "Ctrl+3", "Ctrl+4", "Ctrl+5",
              "Ctrl+6", "Ctrl+[", "Ctrl+]", "Ctrl+Shift+[", "Ctrl+Shift+]",
              "Alt+Up", "Ctrl+Shift+0"}
    every = {a.shortcut().toString() for a in w._window_shortcuts()}
    assert canvas < every and not shared & canvas
    assert {"Ctrl+S", "Ctrl+Z", "F5"} <= shared
    # Rows of these two are elements: a click selects the element on the
    # canvas, and Delete is for that one.
    assert ("Del" in shared) == (name in ("explorer", "data_tables"))
    w._redock(dock)
    assert not {a.shortcut().toString() for a in dock.actions()} - {""}


@pytest.mark.parametrize(("name", "deletes"), [
    ("results", False), ("inspector", False), ("data_tables", True)])
def test_select_all_and_delete_in_a_detached_panel(win, name, deletes):
    w = win()
    _load(w)
    _select_a_block(w)
    before = _blocks(w)
    dock = _detach(w, name)
    QTest.keyClick(dock, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    assert len(w._diagram_dock.view._scene.selectedItems()) == 1
    QTest.keyClick(dock, Qt.Key.Key_Delete)
    _pump()
    assert _blocks(w) == before - (1 if deletes else 0)


def test_text_and_table_keys_work_in_detached_panels(win):
    w = win()
    _load(w)
    ctrl = Qt.KeyboardModifier.ControlModifier
    clipboard = QApplication.clipboard()
    dock = _detach(w, "explorer")
    field = next(f for f in dock.findChildren(QLineEdit)
                 if f.isVisible() and f.placeholderText())
    field.setFocus()
    QTest.keyClicks(field, "Feeder")
    QTest.keyClick(field, Qt.Key.Key_A, ctrl)
    QTest.keyClick(field, Qt.Key.Key_C, ctrl)
    QTest.keyClick(field, Qt.Key.Key_Delete)
    assert clipboard.text() == "Feeder" and field.text() == ""
    QTest.keyClick(field, Qt.Key.Key_V, ctrl)
    assert field.text() == "Feeder"

    dock = _detach(w, "data_tables")
    table = next(t for t in dock.findChildren(QTableWidget)
                 if t.isVisible() and t.rowCount() > 2)
    table.setFocus()
    QTest.keyClick(table, Qt.Key.Key_A, ctrl)
    assert len({i.row() for i in table.selectedIndexes()}) > 2
    QTest.keyClick(table, Qt.Key.Key_C, ctrl)
    assert clipboard.text() == table.currentItem().text() != "Feeder"


@pytest.mark.parametrize("detached", [False, True])
def test_delete_in_the_breakpoint_list_is_for_the_breakpoint(win, detached):
    w = win()
    _load(w)
    _select_a_block(w)
    before = _blocks(w)
    dock = w._breakpoints_dock
    w._show_panel(dock)
    if detached:
        _detach(w, "breakpoints")
    else:
        w.activateWindow()
    _pump()
    tree = w._breakpoints_panel.tree
    from PySide6.QtWidgets import QTreeWidgetItem
    row = QTreeWidgetItem(["a breakpoint"])
    row.setData(0, Qt.ItemDataRole.UserRole, "bp-1")
    tree.addTopLevelItem(row)
    tree.setCurrentItem(row)
    tree.delete_key.disconnect()
    asked = []
    tree.delete_key.connect(asked.append)
    _select_a_block(w)
    tree.show()
    tree.setFocus()
    QTest.keyClick(tree, Qt.Key.Key_Delete)
    _pump()
    assert asked == ["bp-1"] and _blocks(w) == before


@pytest.mark.parametrize(("name", "edge"), [
    ("breakpoints", "right"), ("inspector", "left")])
def test_a_detached_panel_keeps_its_dock_over_a_restart(win, name, edge):
    src = win()
    dock = getattr(src, f"_{name}_dock")
    src._show_panel(dock)
    src._move_dock_to_edge(dock, edge)
    _pump()
    src._float_panel(dock, True)
    _pump()
    blob = json.loads(json.dumps(src._layout_blob()))
    old = json.loads(json.dumps(blob))
    for state in old["chrome"].values():        # saved without it
        state.pop("edge", None)
    for saved in (blob, old):
        w = win()
        assert w._apply_layout_blob(saved)
        _pump()
        dock = getattr(w, f"_{name}_dock")
        assert dock.isFloating() and w._panel_edge(dock) == edge
        w._redock(dock)
        _pump()
        assert w._panel_edge(dock) == edge
