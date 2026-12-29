"""The raw reports are set in a fixed-width font, in the themed window (#776)."""
from __future__ import annotations

import pytest
from PySide6.QtGui import QFontInfo, QFontMetrics
from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui


def test_report_text_columns_line_up_under_the_theme():
    app = QApplication.instance() or QApplication([])
    from raptor.gui.ui.main_window import MainWindow
    window = MainWindow()                 # applies the theme's style sheet
    try:
        results = window._results
        views = [*results._raw_views.values(), results._interim_cost_view]
        assert len(views) == 3
        for view in views:
            view.ensurePolished()
            app.processEvents()
            metrics = QFontMetrics(view.font())
            assert metrics.horizontalAdvance("1" * 20) == metrics.horizontalAdvance("M" * 20), \
                QFontInfo(view.font()).family()
    finally:
        window._dirty = False
        window.close()
