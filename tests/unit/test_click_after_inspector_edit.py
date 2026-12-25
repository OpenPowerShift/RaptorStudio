"""A click made straight from an unfinished Inspector edit is not lost (#262).

The press takes the focus from the field, which commits the edit; the refresh
that follows must not delete the pressed widget before the release. The mouse
events go to the window, not to a widget, so `QApplication.mouseButtons()` is
what it is for a person.
"""
from __future__ import annotations

import os

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QLineEdit, QTreeWidget)

from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui import main_window
from raptor.gui.ui.main_window import MainWindow

MODEL = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "golden", "HierarchyExample", "input.rbd")
LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def window():
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w.resize(1500, 950)
    w.show()
    w._load_into_app(load_rbd(MODEL), None)
    w._explorer_dock.show()
    w._explorer_dock.raise_()
    w._inspector_dock.show()
    w._inspector_dock.raise_()
    w.resizeDocks([w._inspector_dock], [340], Qt.Orientation.Horizontal)
    w.activateWindow()
    QTest.qWait(150)
    yield w
    QTest.mouseRelease(w.windowHandle(), LEFT, pos=QPoint(1, 1))
    w._dirty = False
    w.close()
    app.processEvents()


def _edit_a_number(w):
    """Type into a number field of a selected block, and leave it there."""
    view = w._diagram_dock.view
    bid = next(b for b in view.blocks if b)
    w._inspector.show_block(bid, view.blocks)
    QTest.qWait(50)
    spin = next(s for s in w._inspector.findChildren(QAbstractSpinBox)
                if s.isVisible() and s.isEnabled() and not s.isReadOnly())
    spin.setFocus()
    spin.selectAll()
    QTest.keyClicks(spin, "7")
    assert not w._dirty, "the edit is not committed yet"
    return bid


def _row(w, label):
    tree = w._explorer.findChild(QTreeWidget)
    found = tree.findItems(label, Qt.MatchFlag.MatchStartsWith
                           | Qt.MatchFlag.MatchRecursive)
    assert found, label
    tree.scrollToItem(found[0])
    centre = tree.visualItemRect(found[0]).center()
    return tree.viewport().mapTo(w, centre)


def _press(w, pos, hold=60):
    QTest.mousePress(w.windowHandle(), LEFT, pos=pos)
    QTest.qWait(hold)


def _release(w, pos):
    QTest.mouseRelease(w.windowHandle(), LEFT, pos=pos)


def test_a_hierarchy_clicked_in_the_explorer_is_selected(window):
    _edit_a_number(window)
    hid, hier = next(iter(window._diagram_dock.view.hiers.items()))
    pos = _row(window, f"{hier.name} (")
    _press(window, pos)
    assert window._dirty, "the press commits the edit"
    _release(window, pos)
    QTest.qWait(300)
    assert window._inspector.current_target() == ("hier", hid)


def test_a_block_clicked_in_the_explorer_is_selected(window):
    bid = _edit_a_number(window)
    blocks = window._diagram_dock.view.blocks
    other = next(b for b in blocks if b and b != bid)
    pos = _row(window, f"{blocks[other].name} (")
    _press(window, pos)
    _release(window, pos)
    QTest.qWait(300)
    assert window._inspector.current_target() == ("block", other)


@pytest.mark.parametrize("edited", [False, True])
def test_a_hierarchy_double_clicked_in_the_explorer_is_opened(window, edited):
    if edited:
        _edit_a_number(window)
    view = window._diagram_dock.view
    levels = []
    view.level_changed.connect(levels.append)
    hid, hier = next(iter(view.hiers.items()))
    pos = _row(window, f"{hier.name} (")
    _press(window, pos)
    _release(window, pos)
    QTest.qWait(60)
    # QTest spaces two window presses too far apart to be a double-click, so
    # the second press goes to the tree as the event Qt would make of it.
    viewport = window._explorer.findChild(QTreeWidget).viewport()
    QTest.mouseDClick(viewport, LEFT, pos=viewport.mapFrom(window, pos))
    QTest.qWait(300)
    assert levels and levels[-1] == hid


def test_a_check_box_in_the_inspector_takes_the_click(window):
    view = window._diagram_dock.view
    hid = next(iter(view.hiers))
    window._inspector.show_hier(view.hiers[hid])
    QTest.qWait(50)
    field = next(e for e in window._inspector.findChildren(QLineEdit)
                 if e.isVisible() and not e.isReadOnly())
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(field, "Renamed")
    box = next(b for b in window._inspector.findChildren(QCheckBox)
               if b.isVisible())
    was = box.isChecked()
    pos = box.mapTo(window, QPoint(8, box.height() // 2))
    _press(window, pos)
    _release(window, pos)
    QTest.qWait(300)
    assert view.hiers[hid].name == "Renamed"
    assert bool(view.hiers[hid].uses_phasing) is not was


def test_the_explorer_still_shows_the_new_name_after_the_click(window):
    view = window._diagram_dock.view
    hid = next(iter(view.hiers))
    window._inspector.show_hier(view.hiers[hid])
    QTest.qWait(50)
    field = next(e for e in window._inspector.findChildren(QLineEdit)
                 if e.isVisible() and not e.isReadOnly())
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(field, "Renamed")
    block = next(b for b in view.blocks.values() if b.id)
    pos = _row(window, f"{block.name} (")
    _press(window, pos)
    _release(window, pos)
    QTest.qWait(QApplication.doubleClickInterval() + 300)
    tree = window._explorer.findChild(QTreeWidget)
    assert tree.findItems("Renamed (", Qt.MatchFlag.MatchStartsWith
                          | Qt.MatchFlag.MatchRecursive)
    assert window._inspector.current_target() == ("block", block.id)


def test_a_release_that_never_comes_does_not_stop_the_refresh(
        window, monkeypatch):
    monkeypatch.setattr(main_window, "VIEW_REFRESH_MAX_WAIT_MS", 200)
    done = []
    monkeypatch.setattr(window, "_do_view_refresh", lambda **_: done.append(1))
    _press(window, QPoint(1, 1), hold=10)
    window._schedule_view_refresh()
    QTest.qWait(60)
    assert not done
    QTest.qWait(300)
    assert done
