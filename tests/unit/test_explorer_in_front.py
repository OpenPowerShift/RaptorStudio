"""A first launch shows the Model Explorer, not the Part Library, in front.

The Explorer was raised over the Part Library while both docks were still
hidden, which Qt ignores, so the first show put the Part Library in front:
the screen a new user first sees was an empty "No parts yet" list."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QTabBar


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _left_tab(win):
    for bar in win.findChildren(QTabBar):
        titles = [bar.tabText(i) for i in range(bar.count())]
        if "Part Library" in titles and bar.isVisible():
            return bar.tabText(bar.currentIndex())
    return None


def test_the_first_show_puts_the_model_explorer_in_front(qapp):
    from raptor.gui.ui.main_window import MainWindow
    win = MainWindow()
    win.resize(1600, 1000)
    win.show()
    for _ in range(10):
        qapp.processEvents()
    assert _left_tab(win) == "Model Explorer"
    assert not win._explorer_dock.visibleRegion().isEmpty()
    win.close()
