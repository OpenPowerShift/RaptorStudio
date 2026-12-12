"""The status bar's zoom chip.

The canvas zoom used to be visible only in the View ribbon tab and inside
the Zoom Percent dialog. The chip keeps the percentage on screen, and
makes it the place the zoom controls live.
"""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui


def _settle():
    for _ in range(3):
        QApplication.processEvents()


@pytest.fixture
def win():
    from raptor.core.edit.new_model import build_new_model
    from raptor.gui.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w._load_into_app(build_new_model("NewModel"), None)
    w.resize(1600, 900)
    w.show()
    for _ in range(3):
        app.processEvents()
    yield w
    w._run_in_progress = False
    w._bg_state = None
    w._dirty = False
    w.close()


def test_the_chip_reads_the_canvas_zoom_whatever_changed_it(win):
    v = win._diagram_dock.view
    chip = win._zoom_chip
    assert chip.isVisibleTo(win._statusbar)
    assert chip.text() == f"{v.zoom_percent()}%"
    assert chip.zoom_percent() == v.zoom_percent()
    assert "Zoom" in chip.toolTip()
    assert chip.accessibleName() == f"Zoom {v.zoom_percent()}%"

    for change in (
            lambda: v.zoom_by(0.8),                    # wheel / Ctrl+-
            lambda: v.set_zoom_percent(55),            # exact value
            lambda: v.reset_zoom(),                    # Fit
            lambda: v.zoom_by(1.25),                   # wheel / Ctrl+=
    ):
        change()
        _settle()
        assert chip.text() == f"{v.zoom_percent()}%"
        assert chip.zoom_percent() == v.zoom_percent()


def test_the_value_keeps_one_cell_for_every_ordinary_zoom(win):
    """9% to 1000% must not move the menu arrow or the readouts left of it."""
    chip = win._zoom_chip
    widths = set()
    for percent in (9, 55, 100, 999, 1000):
        chip.set_zoom(percent)
        widths.add(chip.width())
    assert len(widths) == 1, widths
    # A five-digit zoom is only reachable through the dialog; rather than
    # cut the number, the chip grows.
    before = chip.width()
    chip.set_zoom(10000)
    assert chip.width() > before
    assert chip.text() == "10000%"


def test_the_chip_reports_the_cell_it_actually_occupies(win):
    """The bar's fit code measures `sizeHint`; a reserved cell wider than
    the current text must be reported, or the readouts get squeezed."""
    chip = win._zoom_chip
    for percent in (9, 100, 1000):
        chip.set_zoom(percent)
        assert chip.sizeHint().width() >= chip.width()
        assert chip.sizeHint().width() == chip.minimumSizeHint().width()


def test_the_chip_menu_mirrors_the_zoom_commands(win):
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QToolButton
    chip = win._zoom_chip
    menu = chip.menu()
    assert menu is not None
    assert chip.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup
    actions = menu.actions()
    for action in (win._zoom_in_action, win._zoom_out_action,
                   win._fit_action, win._zoom_selection_action,
                   win._zoom_hierarchy_action, win._zoom_percent_action):
        assert action in actions
    actual = next(a for a in actions if isinstance(a, QAction)
                  and a.text().startswith("Actual Size"))
    v = win._diagram_dock.view
    v.set_zoom_percent(55)
    actual.trigger()
    _settle()
    assert v.zoom_percent() == 100
    assert chip.text() == "100%"
    win._fit_action.trigger()
    _settle()
    assert chip.text() == f"{v.zoom_percent()}%"


def test_the_chip_is_in_the_bar_at_1600_and_leaves_with_the_model(win):
    bar = win._statusbar
    chip = win._zoom_chip
    assert chip.isVisibleTo(bar)
    # Right of the cores readout, with no overlap.
    assert chip.geometry().left() > win._cores_chip.geometry().right()
    win._close_current_file()
    _settle()
    assert win._rbd is None
    assert not chip.isVisibleTo(bar)


def test_at_1280_the_chip_and_the_readouts_share_the_bar_when_it_is_free(win):
    """1280 is the bar's design floor. With a message showing, the
    readouts still step aside (their existing rule); with the message
    cleared -- the normal state once a run clears it -- both stay."""
    bar = win._statusbar
    win.resize(1280, 900)
    _settle()
    bar.clearMessage()
    win._fit_status_readouts()
    _settle()
    assert win._zoom_chip.isVisibleTo(bar)
    assert win._readouts.isVisibleTo(bar)
    assert win._readouts.width() >= win._readouts.sizeHint().width()


def test_a_blank_model_opens_at_a_usable_zoom(win):
    """File > New used to put Start, the block and End 45 grid units
    apart: a 6,480 px strip fitted at 13 %, with the block a speck. The
    three elements are now adjacent layers, so the model opens readable."""
    v = win._diagram_dock.view
    assert v.zoom_percent() >= 100
    # The single row is the whole model: no huge empty span between the
    # three elements or above/below them.
    assert v._content_rect.width() < 900
    assert v._content_rect.height() < 300
