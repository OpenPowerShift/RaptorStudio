"""The Model Explorer's editable tag selector must not clip "All elements"."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from raptor.core.edit.new_model import build_new_model
from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui


@pytest.fixture
def win():
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w._load_into_app(build_new_model("NewModel"), None)
    w.resize(1200, 800)
    w.show()
    app.processEvents()
    yield w, app
    w._dirty = False
    w.close()


def test_all_elements_fits_in_the_editable_combo(win):
    w, app = win
    combo = w._explorer._group_combo
    line = combo.lineEdit()
    app.processEvents()
    text_w = line.fontMetrics().horizontalAdvance(combo.currentText())
    assert line.width() >= text_w + 8, (line.width(), text_w)
    assert combo.minimumWidth() >= text_w + 40
    assert combo.minimumWidth() > 90


def test_width_grows_with_the_ui_font(win):
    w, _app = win
    combo = w._explorer._group_combo
    before = combo.minimumWidth()
    combo.setStyleSheet("QComboBox { font-size: 24px; }")
    combo.ensurePolished()
    w._explorer._sync_group_combo_width()
    assert combo.minimumWidth() > before


def test_embedded_editor_does_not_inherit_a_second_border():
    from raptor.gui.resources.design_tokens import global_stylesheet
    css = global_stylesheet()
    assert "QComboBox QLineEdit" in css
