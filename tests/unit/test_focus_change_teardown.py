"""A focus change while a model window is being torn down must not reach
its command refresh (#824 item 9: "Unexpected Error: ... QTabBar already
deleted" from `MainWindow._on_focus_changed` -> `_command_state`).

Destroying a window that holds the keyboard focus moves the focus while
its children are going: the app-wide `focusChanged` used to call the
window's own slot then, which refreshed commands on deleted widgets."""
from __future__ import annotations

import sys

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui


@pytest.fixture
def app():
    from raptor.gui.ui import settings
    a = QApplication.instance() or QApplication([])
    settings.set_value("startup/show_start_page", False)
    return a


def _focused_window():
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    w.show()
    w.resize(900, 600)
    QApplication.processEvents()
    w.activateWindow()
    w._find_edit.setEnabled(True)
    w._find_edit.setFocus()
    QApplication.processEvents()
    w._dirty = False
    return w


def _errors_while(fn, monkeypatch) -> list[BaseException]:
    seen: list[BaseException] = []
    monkeypatch.setattr(sys, "excepthook",
                        lambda _t, value, _tb: seen.append(value))
    fn()
    QApplication.processEvents()
    return seen


def test_deleting_a_focused_window_refreshes_nothing(app, monkeypatch):
    from raptor.gui.ui.main_window import MainWindow
    other = _focused_window()             # a window that stays open
    w = _focused_window()
    calls = []
    real = MainWindow._command_state

    def spy(self, **kw):
        calls.append(self is w)
        return real(self, **kw)
    monkeypatch.setattr(MainWindow, "_command_state", spy)

    def delete():
        w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    errors = _errors_while(delete, monkeypatch)
    assert not [e for e in errors if "already deleted" in str(e)], errors
    assert True not in calls          # the dying window refreshed nothing
    other.close()


def test_a_closed_window_leaves_the_focus_signal(app, monkeypatch):
    from raptor.gui.ui.main_window import MainWindow
    w = _focused_window()
    w.close()
    QApplication.processEvents()
    calls = []
    monkeypatch.setattr(MainWindow, "_on_clipboard_changed",
                        lambda self: calls.append(self))
    other = _focused_window()             # moves the focus
    assert w not in calls
    other.close()
