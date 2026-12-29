"""The status bar's layout: the results-in-file chip and the run clock.

The chip was a long sentence ("Results: removed on next Save") that took
the room the bar's message needed; it is now one glyph per state with the
sentence in its tooltip and accessible text. The run status was one
sentence re-set many times a second, whose numbers slid about as their
digit counts changed; the run clock gives each number a fixed cell.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QWidget

pytestmark = pytest.mark.gui

MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"


@pytest.fixture
def win():
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w._load_into_app(load_rbd(MODEL), MODEL)
    w.resize(1600, 900)
    w.show()
    app.processEvents()
    yield w
    w._run_in_progress = False
    w._bg_state = None
    w._dirty = False
    w.close()


# -- the results-in-file chip ----------------------------------------------

#: name: (file, setting on, bytes the file holds, results are the file's own,
#:        results on screen) -> expected chip state
_CASES = {
    "saved": ("/x/plant.rbdz", True, 12_400_000, True, True),
    "pending": ("/x/plant.rbdz", True, 0, False, True),
    "removed": ("/x/plant.rbdz", False, 12_400_000, False, True),
    "keeps": ("/x/old.rbds", True, 3_000_000, False, True),
    "": ("/x/plant.rbdz", False, 0, False, True),        # not saved in file
}


def _put(win, monkeypatch, case):
    path, on, size, own, shown = case
    monkeypatch.setattr(win._results, "has_results", lambda: shown)
    monkeypatch.setattr(win, "_screen_results_size",
                        lambda suffix=None: (5_000, False))
    win._current_file = path
    win._save_results = on
    win._file_results_bytes = size
    win._file_results_generation = win._content_generation if own else None
    win._update_results_indicator()


def _has_colour(icon, hex_colour: str) -> bool:
    image = icon.pixmap(48, 48).toImage()
    want = QColor(hex_colour)
    for y in range(image.height()):
        for x in range(image.width()):
            c = image.pixelColor(x, y)
            if c.alpha() > 200 and abs(c.red() - want.red()) < 8 \
                    and abs(c.green() - want.green()) < 8 \
                    and abs(c.blue() - want.blue()) < 8:
                return True
    return False


@pytest.mark.parametrize("state", ["saved", "pending", "removed", "keeps"])
def test_each_state_shows_its_glyph_with_the_sentence_in_its_text(
        win, monkeypatch, state):
    from raptor.gui.resources.design_tokens import active_colour
    _put(win, monkeypatch, _CASES[state])
    chip = win._results_chip
    sentence, why = win._results_indicator_text()
    assert win._results_chip_state == state
    assert not chip.isHidden()
    assert chip.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    assert not chip.icon().isNull()
    # Nothing is lost to the icon: the sentence and the explanation are
    # the tooltip and the accessible name / description.
    assert sentence.startswith("Results: ")
    assert chip.toolTip() == f"{sentence}\n{why}"
    assert chip.accessibleName() == sentence
    assert chip.accessibleDescription() == why
    # Amber only where the next Save loses results the user may expect
    # to keep. The amber follows the theme's warn token (the light theme's
    # is darker than the dark theme's).
    amber = _has_colour(chip.icon(), active_colour()["warn"])
    assert amber == (state in ("removed", "keeps"))
    # And it no longer takes the bar's width.
    assert chip.sizeHint().width() < 40


def test_the_informational_states_show_no_chip(win, monkeypatch):
    _put(win, monkeypatch, _CASES[""])
    assert win._results_chip.isHidden()
    assert win._results_chip_state == ""
    assert win._results_indicator_text()[0] == "Results: not saved in file"
    _put(win, monkeypatch, ("/x/m.rbds", False, 0, False, True))
    assert win._results_chip.isHidden()
    assert win._results_indicator_text()[0] == "Results: not kept in .rbds"


def test_the_four_glyphs_differ_in_shape_not_only_colour():
    from raptor.gui.resources import icons
    QApplication.instance() or QApplication([])
    images = {state: icons.results_file_state_icon(state, "#EAF2FB")
              .pixmap(48, 48).toImage()
              for state in icons.RESULTS_FILE_STATES}
    states = list(images)
    for i, a in enumerate(states):
        for b in states[i + 1:]:
            assert images[a] != images[b], (a, b)
    with pytest.raises(ValueError):
        icons.results_file_state_icon("bogus", "#EAF2FB")


def test_the_chip_menu_still_holds_the_setting_and_remove(win, monkeypatch):
    _put(win, monkeypatch, _CASES["removed"])
    menu = win._results_chip.menu()
    assert menu is not None
    actions = menu.actions()
    assert win._save_results_action in actions
    assert win._remove_results_action in actions
    # The menu's own action changes the setting (no QMenu.exec()).
    monkeypatch.setattr(win, "_can_hold_results", lambda path=None: True)
    win._save_results_action.trigger()
    assert win._save_results is True
    assert win._results_chip_state == "pending"   # the next Save writes them


# -- the run clock -----------------------------------------------------------

def _settle():
    for _ in range(3):
        QApplication.processEvents()


def test_the_time_field_keeps_its_place_as_the_time_grows(win):
    win._set_exp_field("term_condition", 8760.0)
    win._start_run_eta()
    clock = win._run_clock
    field = clock.time_field()
    seen = set()
    for run, t in ((1, 0.5), (1, 9.25), (3, 87.125), (9, 1234.5),
                   (10, 8759.999)):
        win._show_run_clock("Running (1 core)", run, 10, t=t)
        _settle()
        assert field.text() == f"{t:.3f}"
        geometry = field.geometry()
        seen.add((geometry.x(), geometry.right(), geometry.width()))
        assert field.alignment() & Qt.AlignmentFlag.AlignRight
    # One cell for every value, from 0.500 to 8759.999, and run 9 -> 10.
    assert len(seen) == 1, seen
    assert win._statusbar.currentMessage() == ""
    assert clock.isVisibleTo(win._statusbar)
    win._clear_run_eta()
    assert clock.isHidden()


def test_the_run_position_cell_is_sized_for_the_run_count(win):
    win._start_run_eta()
    clock = win._run_clock
    widths = set()
    for run in (1, 9, 10, 99, 100):
        win._show_run_clock("Running (1 core)", run, 100, t=1.0)
        _settle()
        widths.add((clock._run.geometry().right(), clock._run.width()))
    assert len(widths) == 1, widths
    assert clock._run.alignment() & Qt.AlignmentFlag.AlignRight


def test_the_mode_cell_reserves_room_but_grows_for_a_longer_mode(win):
    # 1920, not 1600: the status bar also carries the zoom chip now, so
    # on the wide DejaVu fallback 1600 can genuinely be short for a longer
    # mode (the mode then elides, with the full words in its tooltip).
    win.resize(1920, 900)
    for _ in range(3):
        QApplication.processEvents()
    win._start_run_eta()
    clock = win._run_clock
    # A mode within the reserved cell (sized for "Running (88 cores)")
    # does not move the estimate as it changes.
    win._show_run_clock("Running (1 core)", 1, 10, t=1.0,
                        eta="x", eta_short="≈ 4 min left")
    _settle()
    x = clock._eta.geometry().x()
    win._show_run_clock("Running (88 cores)", 2, 10, t=2.0,
                        eta="x", eta_short="≈ 4 min left")
    _settle()
    assert clock._mode.text() == "Running (88 cores)"
    assert clock._eta.geometry().x() == x
    # A longer mode grows the cell rather than being cut at the reserved
    # width while the bar has room; the estimate simply moves along.
    win._show_run_clock("Stopping (12 cores)", 2, 10, t=2.0,
                        eta="x", eta_short="≈ 4 min left")
    _settle()
    assert clock._mode.text() == "Stopping (12 cores)"
    assert clock._mode.toolTip() == "Stopping (12 cores)"
    assert clock._eta.geometry().x() > x
    # Only a genuinely short bar elides it, and then the full words stay
    # in the tooltip.
    clock.fit(clock.minimum_width() + 100)
    assert clock._mode.text().endswith("…")
    assert clock._mode.toolTip() == "Stopping (12 cores)"


@pytest.fixture(params=["default", "DejaVu Sans"])
def font_win(request, monkeypatch):
    """A window in the app's own font stack, and in DejaVu Sans: the wider
    fallback a machine without Inter / Segoe UI / Noto Sans gets (CI's
    Ubuntu runner does)."""
    from PySide6.QtGui import QFont, QFontInfo

    from raptor.core.fileio.rbd import load_rbd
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
    w._load_into_app(load_rbd(MODEL), MODEL)
    w.show()
    app.processEvents()
    yield w
    w._run_in_progress = False
    w._dirty = False
    w.close()
    monkeypatch.undo()
    theme._apply()


def _fits(label) -> bool:
    return label.fontMetrics().horizontalAdvance(label.text()) <= label.width()


@pytest.mark.parametrize("width", [1280, 1600])
@pytest.mark.parametrize("short", ["< 1 min left", "≈ 9 h 54 min left"])
def test_the_clock_never_cuts_its_numbers_or_squeezes_the_readouts(
        font_win, width, short):
    """Whatever the font: the numbers and the short estimate are whole;
    the readouts are either at their full width or stepped aside; and what
    gives way goes in order (the mode, then the captions, then the
    readouts)."""
    from raptor.gui.ui.run_eta import short_samples
    win = font_win
    win.resize(width, 900)
    win._set_exp_field("term_condition", 8760.0)
    win._start_run_eta()
    sentence = ("Approximately 9.9 hrs left, completion expected around "
                "7:12pm today")
    win._show_run_clock("Running (8 cores)", 10, 10, t=8759.999,
                        eta=sentence, eta_short=short)
    _settle()
    clock = win._run_clock
    eta = clock._eta
    assert eta.text() == short and _fits(eta)            # never elided
    fm = eta.fontMetrics()
    assert all(fm.horizontalAdvance(s) <= eta.width() for s in short_samples())
    assert eta.toolTip() == sentence
    assert eta.accessibleDescription() == sentence
    assert clock.time_field().text() == "8759.999" and _fits(clock.time_field())
    assert clock._run.text() == "10 of 10" and _fits(clock._run)
    assert "Running (8 cores)" in clock.text()
    readouts = win._readouts
    mode_shown = clock._mode.isVisibleTo(clock)
    captions_shown = clock._run_caption.isVisibleTo(clock)
    if readouts.isVisibleTo(win._statusbar):
        assert readouts.width() >= readouts.sizeHint().width()
        assert clock.geometry().right() < readouts.geometry().x()
    else:
        # The readouts step aside only when the clock's numbers and
        # estimate alone (no captions, no mode) cannot fit beside them;
        # then the clock may use the room they leave.
        bar = win._statusbar
        others = [child.sizeHint().width()
                  for child in bar.children()
                  if isinstance(child, QWidget) and child is not clock
                  and child is not readouts and child.isVisibleTo(bar)
                  and not child.isWindow()]
        spacing = 6 * (len(others) + 2)         # the bar's item spacing
        assert (clock.minimum_width() + readouts.sizeHint().width()
                + sum(others) + spacing > bar.contentsRect().width())
    if mode_shown:
        assert captions_shown                           # mode goes first
    if width == 1600:
        assert readouts.isVisibleTo(win._statusbar)
    # The run ends: the readouts come back.
    win._clear_run_eta()
    _settle()
    assert clock.isHidden()
    assert readouts.isVisibleTo(win._statusbar)
    assert readouts.width() >= readouts.sizeHint().width()


def test_a_temporary_message_covers_the_clock_and_the_next_tick_clears_it(win):
    win._start_run_eta()
    win._show_run_clock("Running (1 core)", 1, 10, t=1.0)
    win._statusbar.showMessage("Sim speed: maximum", 3000)
    assert win._statusbar.currentMessage() == "Sim speed: maximum"
    win._show_run_clock("Running (1 core)", 1, 10, t=2.0)
    assert win._statusbar.currentMessage() == ""
    assert win._run_clock.text() == "Run 1 of 10 · t = 2.000 · Running (1 core)"


def test_a_message_over_the_clock_does_not_bring_it_back_after_the_run(win):
    """Qt hides the clock while a message covers it and shows it again when
    the message goes. A run that ended meanwhile left "≈ 4 min left" up."""
    bar = win._statusbar
    win._start_run_eta()
    win._show_run_clock("Running (1 core)", 9, 10, eta="4 min left",
                        eta_short="≈ 4 min left")
    bar.showMessage("Processing results…")
    win._clear_run_eta()
    bar.clearMessage()
    assert not win._run_clock.isVisible()


def test_the_bar_says_how_the_run_ended_until_the_next_one(win):
    bar, outcome = win._statusbar, win._run_outcome
    done = "Completed 10 runs successfully — results ready"
    win._start_run_eta()
    win._show_run_clock("Running (1 core)", 10, 10)
    win._clear_run_eta()
    win._say_run_outcome(done)
    assert bar.currentMessage() == done and not outcome.isVisible()
    # Another message, or a menu's status tip, wipes the first one.
    bar.showMessage("Zoom 100%", 3000)
    assert not outcome.isVisible()
    bar.clearMessage()
    assert outcome.isVisible() and outcome.full_text() == done
    # Stepping a run uses the same place; the outcome returns after it.
    win._show_run_clock("Paused", 1, 1)
    assert not outcome.isVisible()
    win._clear_run_eta()
    assert outcome.isVisible()
    # The next run, or an edit that discards the results, ends it.
    win._start_run_eta()
    assert not outcome.isVisible()
    win._say_run_outcome(done)
    win._reset_status_summary()
    bar.clearMessage()
    assert not outcome.isVisible()


def _on_the_bar(win) -> str:
    """What takes the bar's room, for a failure that shows up only on CI."""
    bar = win._statusbar
    items = [(type(c).__name__, c.objectName(),
              c.text() if hasattr(c, "text") else "", c.sizeHint().width())
             for c in bar.children()
             if isinstance(c, QWidget) and c.isVisibleTo(bar)]
    return (f"window {win.width()}, bar {bar.contentsRect().width()}, readouts "
            f"{win._readouts.sizeHint().width()}, message "
            f"{bar.currentMessage()!r} (temporary: {bar._temporary}), {items}")


def test_a_load_progress_bar_steps_the_readouts_aside_instead_of_squeezing(
        win):
    """Opening an archive adds its progress bar while the window is
    already sized. On a bar that was just wide enough the fixed-width
    readouts used to be squeezed and cut; they now step aside whole while
    the progress row is there and return when the load ends."""
    from raptor.gui.ui.save_progress import SaveProgressBar, _WindowHost
    bar = win._statusbar
    bar.clearMessage()
    win.resize(1200, 900)
    _settle()
    ro = win._readouts
    assert ro.isVisibleTo(bar), _on_the_bar(win)
    assert ro.width() >= ro.sizeHint().width()

    progress = SaveProgressBar("a-long-archive-name.rbdz", kind="load")
    host = _WindowHost(win)
    host.add_progress_widget(progress)
    progress.show()
    _settle()
    # Never present but narrower than its own fixed cells; stepping aside
    # is the intended outcome when the row has no room.
    assert not ro.isVisibleTo(bar)

    host.remove_progress_widget(progress)
    progress.deleteLater()
    _settle()
    assert ro.isVisibleTo(bar)
    assert ro.width() >= ro.sizeHint().width()


def test_tabular_figures_make_every_digit_the_same_width():
    """With a font whose digits are proportional by default (Cantarell's
    are), the `tnum` feature evens them out."""
    from PySide6.QtGui import QFont, QFontInfo
    from PySide6.QtWidgets import QLabel

    from raptor.gui.ui.run_clock import tabular_figures, widest_width
    QApplication.instance() or QApplication([])
    lbl = QLabel()
    font = QFont("Cantarell", 10)
    if QFontInfo(font).family() != "Cantarell":
        pytest.skip("Cantarell (proportional digits) is not installed")
    lbl.setFont(font)
    fm = lbl.fontMetrics()
    if len({fm.horizontalAdvance(d) for d in "0123456789"}) == 1:
        pytest.skip("this Cantarell already has tabular digits")
    tabular_figures(lbl)
    fm = lbl.fontMetrics()
    assert len({fm.horizontalAdvance(d) for d in "0123456789"}) == 1
    # Room for any number of that shape (per-glyph sums round up a little).
    assert widest_width(fm, "1111.111") >= fm.horizontalAdvance("8888.888")


def test_the_state_percentages_are_padded_to_a_fixed_width(win):
    def row(green, yellow, red):
        return SimpleNamespace(availability=0.9, mtbde=1.0, mdt=1.0,
                               red_percent=red, green_percent=green,
                               yellow_percent=yellow, reliability=0.5)
    win._update_status_summary([row(5.0, 0.0, 95.0)], "hours")
    small = win._summary_labels["G/Y/R"].text()
    win._update_status_summary([row(100.0, 0.0, 0.0)], "hours")
    big = win._summary_labels["G/Y/R"].text()
    # Figure spaces stand in for the missing digits: "  5.0%" is as wide
    # as "100.0%", so the yellow and red dots do not move.
    assert "  5.0%" in small and " 95.0%" in small
    assert "100.0%" in big and "  0.0%" in big


def test_a_theme_switch_does_not_replay_a_cleared_summary(win):
    """The last summary is kept only so a theme switch can re-colour its
    dots. Resetting the readouts (new run, new model, cleared results)
    must forget it, or a later switch would bring the old numbers back."""
    from raptor.gui.resources.design_tokens import ThemeManager
    row = SimpleNamespace(availability=0.9, mtbde=1.0, mdt=1.0,
                          red_percent=5.0, green_percent=95.0,
                          yellow_percent=0.0, reliability=0.5)
    win._update_status_summary([row], "hours")
    assert win._summary_last is not None
    win._reset_status_summary()
    assert win._summary_last is None
    theme = ThemeManager.instance()
    start = theme.is_dark
    try:
        theme.set_dark(not start)
        _settle()
    finally:
        theme.set_dark(start)
    assert win._summary_labels["Ao"].text() == "Ao —"


# -- the readouts while a batch runs ---------------------------------------

def _row(mtbde, mdt=1.0):
    return SimpleNamespace(availability=0.99, mtbde=mtbde, mdt=mdt,
                           reliability=1.0, green_percent=99.0,
                           yellow_percent=0.0, red_percent=1.0)


def test_a_readouts_name_stays_put_as_its_number_gains_and_loses_a_digit(win):
    win._reset_status_summary()
    rows = [_row(101.0)]
    label = win._summary_labels["MTBDE"]
    seen = set()
    for value in (101.0, 90.0, 130.0, 60.0, 120.0):    # either side of 100
        rows.append(_row(value))
        win._update_status_summary(rows, "hours")
        seen.add(label.fontMetrics().horizontalAdvance(label.text()))
        assert label.width() >= max(seen)
    texts = label.text().replace("\u2007", "")
    assert texts.startswith("MTBDE ") and max(seen) - min(seen) <= 1
    win._reset_status_summary()                        # the next batch
    win._update_status_summary([_row(5.0)], "hours")
    assert label.text() == "MTBDE 5.000 hours"


def test_the_running_means_read_each_run_once():
    from raptor.gui.ui.status_summary_mixin import RunningMeans
    read = []

    class Rows(list):
        def __getitem__(self, i):
            read.append(len(range(*i.indices(len(self)))))
            return super().__getitem__(i)

    means, rows = RunningMeans("mtbde"), Rows([_row(2.0), _row(None)])
    assert means.of(rows) == {"mtbde": 2.0}
    rows.append(_row(4.0))
    assert means.of(rows) == {"mtbde": 3.0}
    assert read == [2, 1]
    assert means.of([_row(None)]) == {"mtbde": None}   # another batch


def test_the_padding_of_a_figure_goes_when_the_batch_ends(win):
    """#783: a mean that had been 10 or more left "MDT  8.192 hours"."""
    def rows(*mdt):
        return [SimpleNamespace(availability=0.9, mtbde=1.0, mdt=value,
                                red_percent=5.0, green_percent=95.0,
                                yellow_percent=0.0, reliability=0.5)
                for value in mdt]
    win._reset_status_summary()
    batch = rows(12.0)
    win._update_status_summary(batch, "hours")
    batch += rows(4.0)
    win._update_status_summary(batch, "hours")
    label = win._summary_labels["MDT"]
    assert label.text() == "MDT \u20078.000 hours"      # the name stays put
    win._update_status_summary(batch, "hours", final=True)
    assert label.text() == "MDT 8.000 hours"
    win._retheme_status_summary()
    assert label.text() == "MDT 8.000 hours"
