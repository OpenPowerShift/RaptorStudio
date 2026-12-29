"""The per-test hygiene deletes the canvases a test built, with Qt.

A shown `DiagramView` left to the cyclic collector segfaulted CI inside
`gc.collect()`; `_dispose_new_views` (tests/conftest.py) frees it in Qt's
own order instead.
"""
from __future__ import annotations

import weakref

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from raptor.gui.ui.diagram import DiagramView
from tests.conftest import (_dispose_new_views, _hide_new_windows,
                            _release_held_buttons, _views, _visible_windows)


def _app():
    return QApplication.instance() or QApplication([])


def test_a_view_built_after_the_snapshot_is_deleted():
    _app()
    before = weakref.WeakSet(_views)
    v = DiagramView()
    v.show()
    _dispose_new_views(before)
    assert not isValid(v)


def test_a_view_that_existed_before_is_left_alone():
    _app()
    v = DiagramView()
    try:
        _dispose_new_views(weakref.WeakSet(_views))   # v is in the snapshot
        assert isValid(v)
    finally:
        v.deleteLater()


def test_a_view_inside_a_window_is_left_to_the_window():
    _app()
    before = weakref.WeakSet(_views)
    host = QWidget()
    v = DiagramView(host)
    try:
        _dispose_new_views(before)
        assert isValid(v)
    finally:
        host.deleteLater()


def test_a_view_a_fixture_already_deleted_is_skipped():
    _app()
    before = weakref.WeakSet(_views)
    v = DiagramView()
    v.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _dispose_new_views(before)                # must not raise


def test_a_button_left_down_does_not_reach_the_next_test():
    """#715: with it held, `underMouse()` is False on the next window."""
    _app()
    leaky, later = QWidget(), QWidget()
    try:
        leaky.show()
        QTest.mousePress(leaky, Qt.MouseButton.LeftButton)
        _release_held_buttons()
        assert QApplication.mouseButtons() == Qt.MouseButton.NoButton
        later.resize(200, 200)
        later.show()
        QTest.mouseMove(later, QPoint(50, 50))
        assert later.underMouse()
    finally:
        leaky.deleteLater()
        later.deleteLater()


def test_a_window_left_on_screen_does_not_cover_the_next_module():
    """#715: a leftover ResultsDock took the mouse moves of the window
    under it."""
    _app()
    kept, left = QWidget(), QWidget()
    try:
        kept.show()
        before = _visible_windows()
        left.show()
        _hide_new_windows(before)
        assert kept.isVisible() and not left.isVisible()
    finally:
        kept.deleteLater()
        left.deleteLater()
