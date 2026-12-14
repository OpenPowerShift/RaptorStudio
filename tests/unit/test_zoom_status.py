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


@pytest.fixture(params=["default", "DejaVu Sans"])
def font_win(request, monkeypatch):
    """The preferred font, and the wider DejaVu fallback CI's Ubuntu
    runner gets. The zoom/readout breakpoint must follow the bar's
    measured text, not a hard-coded pixel width."""
    from PySide6.QtGui import QFont, QFontInfo

    from raptor.core.edit.new_model import build_new_model
    from raptor.gui.resources import design_tokens
    from raptor.gui.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    theme = design_tokens.ThemeManager.instance()
    if request.param != "default":
        if QFontInfo(QFont(request.param)).family() != request.param:
            pytest.skip(f"{request.param} is not installed")
        monkeypatch.setitem(design_tokens.TYPE, "family",
                            f"'{request.param}'")
    theme._apply()
    w = MainWindow()
    w._load_into_app(build_new_model("NewModel"), None)
    w.show()
    for _ in range(3):
        app.processEvents()
    yield w
    w._run_in_progress = False
    w._bg_state = None
    w._dirty = False
    w.close()
    monkeypatch.undo()
    theme._apply()


def _readouts_whole_or_hidden(win) -> bool:
    """The design invariant: a visible readout group is never squeezed."""
    ro = win._readouts
    return not ro.isVisibleTo(win._statusbar) or \
        ro.width() >= ro.sizeHint().width()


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
    """1% to 500% must not move the menu arrow or the readouts left of it."""
    chip = win._zoom_chip
    widths = set()
    for percent in (1, 9, 55, 100, 250, 500):
        chip.set_zoom(percent)
        widths.add(chip.width())
    assert len(widths) == 1, widths


def test_zoom_paths_are_clamped_to_1_to_500_percent(win):
    v = win._diagram_dock.view
    for change in (
            lambda: v.set_zoom_percent(0.1),
            lambda: v.zoom_by(0.0001),
            lambda: v.fit_all(),
            lambda: v.reset_zoom(),
    ):
        change()
        assert 1 <= v.zoom_percent() <= 500
    v.set_zoom_percent(500)
    assert v.zoom_percent() == 500
    v.zoom_by(10)
    assert v.zoom_percent() == 500
    v.set_zoom_percent(1)
    assert v.zoom_percent() == 1
    v.zoom_by(0.01)
    assert v.zoom_percent() == 1


def test_the_chip_reports_the_cell_it_actually_occupies(win):
    """The bar's fit code measures `sizeHint`; a reserved cell wider than
    the current text must be reported, or the readouts get squeezed."""
    chip = win._zoom_chip
    for percent in (1, 100, 500):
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
    assert _readouts_whole_or_hidden(win)

    win.resize(1600, 900)
    _settle()
    assert status.isVisibleTo(bar)
    assert not canvas.isVisibleTo(win)


def test_the_run_clock_keeps_its_mode_with_the_chip(font_win):
    """The zoom chip never makes the run clock elide a longer mode while
    the window has room; one chip is still visible."""
    win = font_win
    win.resize(1920, 900)
    _settle()
    win._start_run_eta()
    win._show_run_clock("Stopping (12 cores)", 2, 10, t=2.0,
                        eta="x", eta_short="≈ 4 min left")
    _settle()
    assert win._run_clock._mode.text() == "Stopping (12 cores)"
    status, canvas = win._zoom_chip, win._canvas_zoom_chip
    assert status.isVisibleTo(win._statusbar) != canvas.isVisibleTo(win)


@pytest.mark.parametrize("width", [1280, 1366, 1600])
def test_the_chip_never_forces_a_squeezed_readout(font_win, width):
    """Whatever the font, the chip is placed before the readouts would
    be cut; a visible status chip means the bar had room for both."""
    win = font_win
    bar = win._statusbar
    win.resize(width, 900)
    _settle()
    status, canvas = win._zoom_chip, win._canvas_zoom_chip
    assert status.isVisibleTo(bar) != canvas.isVisibleTo(win)
    assert _readouts_whole_or_hidden(win)
    if status.isVisibleTo(bar):
        assert win._readouts.isVisibleTo(bar)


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
    # The largest supported zoom still stays inside the inset.
    chip.set_zoom(500)
    _settle()
    assert vp.right() - chip.geometry().right() >= 9


def test_a_long_message_does_not_squeeze_the_readouts_at_1280(win):
    """The status bar yields the zoom chip to the canvas; a full-sentence
    Loaded/Completed message never squeezes the live Ao/MTBDE/MDT/Red
    readouts. (At 1280 with the wide DejaVu fallback the message alone
    can still hide them; they are then hidden whole, never cut.)"""
    bar = win._statusbar
    win.resize(1280, 900)
    _settle()
    bar.showMessage("Loaded: NewModel — 1 blocks, 2 nodes, 0 events, 2 links")
    _settle()
    assert _readouts_whole_or_hidden(win)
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
