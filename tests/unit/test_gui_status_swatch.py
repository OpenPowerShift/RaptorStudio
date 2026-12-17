"""The status-bar system-status chip: compact, themed and informative."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from raptor.core.edit.new_model import build_new_model
from raptor.core.engine.system_status import SystemColor
from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui


@pytest.fixture
def win():
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w._load_into_app(build_new_model("NewModel"), None)
    w.resize(1400, 800)
    w.show()
    w._live_sim_action.setChecked(True)
    app.processEvents()
    yield w, app
    w._dirty = False
    w.close()


def test_swatch_is_compact_with_outer_spacing_and_no_black_border(win):
    w, app = win
    sw = w._system_swatch
    w._update_system_swatch(SystemColor.GREEN)
    app.processEvents()
    assert not sw.isHidden()
    assert sw.width() <= 12 and sw.height() <= 12
    assert sw.width() == sw.height() == 10
    assert "#0b1220" not in sw.styleSheet()
    assert "border: 1px solid" in sw.styleSheet()
    # The swatch now sits in the live-status group beside the phase chip.
    margins = w._live_status.layout().contentsMargins()
    assert margins.left() >= 4 and margins.right() >= 4


def test_swatch_explains_state_in_tooltip_and_accessible_name(win):
    w, _app = win
    sw = w._system_swatch
    w._update_system_swatch(SystemColor.RED)
    assert sw.accessibleName() == "System status: Red"
    assert "Red — fully down" in sw.toolTip()
    assert "Done" in sw.toolTip()
    w._update_system_swatch(SystemColor.YELLOW)
    assert sw.accessibleName() == "System status: Yellow"
    assert "degraded" in sw.toolTip().lower()


def test_swatch_repaints_on_theme_change(win):
    w, app = win
    sw = w._system_swatch
    w._update_system_swatch(SystemColor.GREEN)
    light = sw.styleSheet()
    w._toggle_theme(True)
    app.processEvents()
    dark = sw.styleSheet()
    assert "border" in dark and dark != ""
    w._toggle_theme(False)
    app.processEvents()
    assert "border" in light
    w._dirty = False
