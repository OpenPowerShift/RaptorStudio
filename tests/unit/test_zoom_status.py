"""The zoom chip: status bar at wide widths, canvas corner at narrow ones.

The canvas zoom used to be visible only in the View ribbon tab and inside
the Zoom Percent dialog. The chip keeps the percentage on screen and
makes it the place the zoom controls live. At narrow widths it moves to
the canvas so the status bar keeps its result readouts.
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


def test_both_chips_read_the_canvas_zoom_whatever_changed_it(win):
    v = win._diagram_dock.view
    status, canvas = win._zoom_chip, win._canvas_zoom_chip
    assert status.isVisibleTo(win._statusbar)
    assert not canvas.isVisibleTo(win)
    for chip in (status, canvas):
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
        for chip in (status, canvas):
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


def test_each_chip_menu_mirrors_the_zoom_commands(win):
    from PySide6.QtWidgets import QToolButton
    v = win._diagram_dock.view
    for chip in (win._zoom_chip, win._canvas_zoom_chip):
        menu = chip.menu()
        assert menu is not None
        assert chip.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup
        actions = menu.actions()
        for action in (win._zoom_in_action, win._zoom_out_action,
                       win._fit_action, win._actual_size_action,
                       win._zoom_selection_action, win._zoom_hierarchy_action,
                       win._zoom_percent_action):
            assert action in actions
        v.set_zoom_percent(55)
        win._actual_size_action.trigger()
        _settle()
        assert v.zoom_percent() == 100
        assert chip.text() == "100%"
        win._fit_action.trigger()
        _settle()
        assert chip.text() == f"{v.zoom_percent()}%"


def test_wide_uses_the_status_bar_and_narrow_uses_the_canvas(win):
    bar = win._statusbar
    status, canvas = win._zoom_chip, win._canvas_zoom_chip
    assert status.isVisibleTo(bar)
    assert not canvas.isVisibleTo(win)

    win.resize(1280, 900)
    _settle()
    assert not status.isVisibleTo(bar)
    assert canvas.isVisibleTo(win)
    assert win._readouts.isVisibleTo(bar)

    win.resize(1600, 900)
    _settle()
    assert status.isVisibleTo(bar)
    assert not canvas.isVisibleTo(win)


def test_the_canvas_chip_sits_inside_the_canvas_corner(win):
    win.resize(1280, 900)
    _settle()
    chip = win._canvas_zoom_chip
    view = win._diagram_dock.view
    assert chip.isVisibleTo(view)
    vp = view.viewport().geometry()
    g = chip.geometry()
    assert g.top() - vp.top() == 10
    assert 9 <= vp.right() - g.right() <= 11
    # Top-right: clear of the minimap and the state-colour legend, which
    # both live at the bottom of the viewport.
    assert g.left() > vp.center().x()
    # A five-digit zoom grows the chip; it still stays inside the inset.
    chip.set_zoom(10000)
    _settle()
    assert vp.right() - chip.geometry().right() >= 9


def test_a_long_message_does_not_take_the_readouts_at_1280(win):
    """The status bar yields the zoom chip to the canvas instead of
    dropping the live Ao/MTBDE/MDT/Red readouts for a full-sentence
    Loaded/Completed message."""
    bar = win._statusbar
    win.resize(1280, 900)
    _settle()
    bar.showMessage("Loaded: NewModel — 1 blocks, 2 nodes, 0 events, 2 links")
    _settle()
    assert win._readouts.isVisibleTo(bar)
    assert win._readouts.width() >= win._readouts.sizeHint().width()
    assert win._canvas_zoom_chip.isVisibleTo(win)
    assert not win._zoom_chip.isVisibleTo(bar)


def test_the_chips_leave_with_the_model(win):
    bar = win._statusbar
    status, canvas = win._zoom_chip, win._canvas_zoom_chip
    win._close_current_file()
    _settle()
    assert win._rbd is None
    assert not status.isVisibleTo(bar)
    assert not canvas.isVisibleTo(win)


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
