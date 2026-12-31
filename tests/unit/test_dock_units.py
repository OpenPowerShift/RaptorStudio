"""A dock (left, right, bottom) is one unit, a panel is shown or hidden.

`test_dock_layout.py` covers saving, floating and the first-load sizes; this
file covers what happens when several panels share a dock.
"""
from __future__ import annotations

import itertools
import json
import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabBar

from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui

RIGHT = ("inspector", "advisor", "tags", "fev_inspector", "live_log")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _clean_settings():
    QSettings().clear()
    yield
    QSettings().clear()


@pytest.fixture
def win(qapp):
    windows = []

    def make(width=1500, height=900):
        w = MainWindow()
        w._dirty = False
        w.resize(width, height)
        w.show()
        _pump()
        windows.append(w)
        return w
    yield make
    for w in windows:
        w._dirty = False
        w.close()


def _pump(turns: int = 10) -> None:
    for _ in range(turns):
        QApplication.processEvents()


def _dock(w, name):
    return getattr(w, f"_{name}_dock")


def _toggle(w, name):
    return getattr(w, f"_{name}_toggle_action")


def _tab_bar(w, dock):
    """The tab bar holding `dock`'s tab, or None."""
    return next((b for b in w.findChildren(QTabBar) if b.parent() is w
                 and b.isVisible() and b.count() > 1
                 and dock.windowTitle() in
                 [b.tabText(i) for i in range(b.count())]), None)


def _front(w, dock):
    bar = _tab_bar(w, dock)
    return bar.tabText(bar.currentIndex()) if bar else dock.windowTitle()


def _click_tab(w, dock):
    bar = _tab_bar(w, dock)
    index = [bar.tabText(i) for i in range(bar.count())].index(dock.windowTitle())
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton,
                     pos=bar.tabRect(index).center())
    _pump()


def _drag_divider(w, points, by: QPoint):
    """Drag the divider found at one of `points`."""
    start = next(p for p in points if w.isSeparator(p))
    QTest.mousePress(w, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(w, start + by)
    _pump()
    QTest.mouseRelease(w, Qt.MouseButton.LeftButton, pos=start + by)
    _pump()


def _drag_right(w, dock, by):
    left, y = dock.geometry().left(), dock.geometry().center().y()
    _drag_divider(w, [QPoint(x, y) for x in range(left - 1, left - 9, -1)],
                  QPoint(-by, 0))


def _drag_bottom(w, dock, by):
    top, x = dock.geometry().top(), w.width() // 2
    _drag_divider(w, [QPoint(x, y) for y in range(top - 3, top - 12, -1)],
                  QPoint(0, -by))


# ------------------------------------------------------------ one side dock


@pytest.mark.parametrize("how", ["min_btn", "close_btn"])
@pytest.mark.parametrize("first,second", itertools.permutations(RIGHT, 2))
def test_opening_a_panel_beside_a_collapsed_one_opens_the_dock(
        win, first, second, how):
    """The dock used to stay ~120 px wide and could not be dragged wider,
    because the collapsed panel behind the new one still fixed its width."""
    w = win()
    one, two = _dock(w, first), _dock(w, second)
    if first != "inspector":
        _toggle(w, "inspector").setChecked(False)
    _toggle(w, first).setChecked(True)
    _pump()
    w.resizeDocks([one], [400], Qt.Orientation.Horizontal)
    _pump()
    assert one.width() == 400

    w._dock_chrome_entries[one][how].click()
    _pump()
    _toggle(w, second).setChecked(True)
    _pump()

    assert abs(two.width() - 400) <= 2
    assert not two.widget().isHidden()
    assert _front(w, two) == two.windowTitle()
    if how == "min_btn":
        bar = _tab_bar(w, two)
        assert bar is not None and bar.height() > 15
        assert not one.widget().isHidden()      # its tab opens it, in full
    _drag_right(w, two, 60)
    assert abs(two.width() - 460) <= 4


@pytest.mark.parametrize("second", ["advisor", "tags"])
def test_opening_a_panel_in_a_narrow_window_opens_its_dock_only(win, second):
    w = win(900, 700)
    assert w._collapsed_docks == {"left", "right"}
    dock = _dock(w, second)
    _toggle(w, second).setChecked(True)
    _pump()
    assert dock.width() > 250          # not stuck at its 120 px minimum
    assert _tab_bar(w, dock).height() > 15
    assert _front(w, dock) == dock.windowTitle()
    assert w._explorer_dock.width() < 40
    # The dock the user opened is theirs; the other comes back by itself.
    w._set_dock_collapsed("right", True)
    w.resize(1500, 900)
    _pump()
    assert w._collapsed_docks == {"right"}


def test_expanding_a_dock_keeps_its_front_panel(win):
    """Collapsing and expanding the Advisor used to bring the Inspector to
    the front."""
    w = win()
    for name in ("advisor", "tags"):
        dock = _dock(w, name)
        _toggle(w, name).setChecked(True)
        _pump()
        for _ in range(2):
            w._dock_chrome_entries[dock]["min_btn"].click()
            _pump()
        assert _front(w, dock) == dock.windowTitle()


def test_a_collapsed_dock_is_one_strip_naming_every_panel(win):
    w = win()
    w._show_panel(w._advisor_dock)
    w._show_panel(w._tags_dock)
    _pump()
    width = w._tags_dock.width()
    w._set_dock_collapsed("right", True)
    _pump()
    strip = w._tags_dock.titleBarWidget()
    assert w._tags_dock.width() == strip.thickness() < 40
    assert w.centralWidget().geometry().right() >= w.width() - 40
    segments = strip.segments()
    assert [d for d, _r in segments] == [
        w._inspector_dock, w._advisor_dock, w._tags_dock]

    # A click on a name opens the dock with that panel in front.
    QTest.mouseClick(strip, Qt.MouseButton.LeftButton,
                     pos=segments[1][1].center())
    _pump()
    assert not w._collapsed_docks
    assert _front(w, w._advisor_dock) == w._advisor_dock.windowTitle()
    assert w._advisor_dock.width() == width

    # Anywhere else opens it as it was.
    w._set_dock_collapsed("right", True)
    _pump()
    strip = w._front_panel("right").titleBarWidget()
    QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    _pump()
    assert _front(w, w._advisor_dock) == w._advisor_dock.windowTitle()


def test_collapsing_and_expanding_never_changes_the_width(win):
    w = win()
    w.resizeDocks([w._explorer_dock, w._inspector_dock], [290, 430],
                  Qt.Orientation.Horizontal)
    _pump()
    for _ in range(4):
        for edge in ("left", "right", "bottom"):
            w._toggle_dock(edge)
        _pump()
    assert w._explorer_dock.width() == 290
    assert w._inspector_dock.width() == 430


def test_a_moved_panel_belongs_to_its_new_dock(win):
    w = win()
    inspector = w._inspector_dock
    w._move_dock_to_edge(inspector, "left")
    _pump()
    w._set_dock_collapsed("left", True)
    _pump()
    assert inspector.width() < 40
    assert inspector in w._dock_panels("left", shown=True)
    w._show_panel(w._advisor_dock)      # the right dock is a different unit
    _pump()
    assert w._collapsed_docks == {"left"}
    assert w._advisor_dock.width() > 300


# ------------------------------------------------- panels: shown or hidden


def test_hiding_a_panel_takes_its_tab_and_leaves_no_strip(win):
    w = win()
    w._show_panel(w._advisor_dock)
    _pump()
    w._dock_chrome_entries[w._advisor_dock]["close_btn"].click()
    _pump()
    assert w._advisor_dock.isHidden()
    assert not w._advisor_toggle_action.isChecked()
    assert w._inspector_dock.width() > 100
    w._dock_chrome_entries[w._inspector_dock]["close_btn"].click()
    _pump()
    assert w.centralWidget().geometry().right() >= w.width() - 3
    w._inspector_toggle_action.trigger()
    _pump()
    assert w._inspector_dock.isVisible() and w._inspector_dock.width() > 100


def test_a_panel_shortcut_shows_a_covered_panel_and_hides_a_front_one(win):
    w = win()
    w._show_panel(w._advisor_dock)
    _pump()
    action = w._inspector_toggle_action
    assert action.isChecked()                    # shown, behind the Advisor
    action.trigger()
    _pump()
    assert _front(w, w._inspector_dock) == "Inspector" and action.isChecked()
    action.trigger()
    _pump()
    assert w._inspector_dock.isHidden() and not action.isChecked()


def test_every_panel_has_the_same_title_bar_and_one_name(win):
    w = win()
    for dock in w._panels():
        entry = w._dock_chrome_entries[dock]
        assert dock.titleBarWidget() is entry["titlebar"]
        assert entry["label"].text() == dock.windowTitle()
        for key in ("min_btn", "float_btn", "close_btn"):
            assert entry[key].toolTip()


# ------------------------------------------------------- the bottom strip


def test_each_bottom_panel_keeps_its_own_height(win):
    """Results 536 -> Run -> Results came back at Run's 347."""
    w = win(1600, 1000)
    results, run = w._results_dock, w._run_dock
    w.resizeDocks([results], [500], Qt.Orientation.Vertical)
    _pump()
    height = results.height()
    _click_tab(w, run)
    assert run.height() < height - 50
    _click_tab(w, results)
    assert results.height() == height
    # The Simulate ribbon tab raises Run by itself.
    w._ribbon.select_page("Simulate")
    _pump()
    assert w._front_panel("bottom") is run and run.height() < height - 50
    _click_tab(w, results)
    assert results.height() == height
    # Going round again loses nothing.
    for dock in (w._data_tables_dock, run, results) * 2:
        _click_tab(w, dock)
    assert results.height() == height


def test_a_run_panel_dragged_shorter_stays_shorter(win):
    w = win(1600, 1000)
    w._show_panel(w._run_dock)
    _pump()
    full = w._run_dock.height()
    _drag_bottom(w, w._run_dock, -120)
    short = w._run_dock.height()
    assert short < full - 80
    _click_tab(w, w._results_dock)
    _click_tab(w, w._run_dock)
    assert abs(w._run_dock.height() - short) <= 2


def test_the_bottom_dock_drags_up_past_the_usual_canvas_room(win):
    w = win(1600, 1000)
    results = w._results_dock
    _drag_bottom(w, results, 900)
    assert w.centralWidget().height() < 100
    status = w.statusBar().geometry()
    assert status.bottom() <= w.height() and status.height() > 10
    tall = results.height()
    _click_tab(w, w._run_dock)
    _click_tab(w, results)
    assert results.height() == tall
    # A shorter window and back: the status bar stays, the height returns.
    w.resize(1600, 700)
    _pump()
    assert w.statusBar().geometry().bottom() <= w.height()
    w.resize(1600, 1000)
    _pump()
    assert results.height() == tall
    # The window itself still leaves the canvas its room.
    w._results._report_data = {"x": 1}
    w._show_results_full()
    _pump()
    assert w.centralWidget().height() >= 250


def test_a_collapsed_bottom_dock_opens_from_its_tabs(win):
    w = win(1600, 1000)
    w.resizeDocks([w._results_dock], [400], Qt.Orientation.Vertical)
    _pump()
    height = w._results_dock.height()
    w._set_dock_collapsed("bottom", True)
    _pump()
    assert w._results_dock.height() < 60
    assert w._results_dock.width() > 1500
    _click_tab(w, w._results_dock)
    assert not w._collapsed_docks
    assert w._results_dock.height() == height


def test_simulate_opens_a_collapsed_bottom_dock_at_runs_height(win):
    w = win(1600, 1000)
    w._set_dock_collapsed("bottom", True)
    _pump()
    w._ribbon.select_page("Simulate")
    _pump()
    assert w._front_panel("bottom") is w._run_dock
    assert w._run_dock.height() > 100


# -------------------------------------------------------- detached panels


def test_a_detached_panel_reopens_where_it_was(win):
    w = win()
    tables = w._data_tables_dock
    w._show_panel(tables)
    _pump()
    docked = tables.height()
    w._float_panel(tables, True)
    _pump()
    tables.setGeometry(60, 70, 640, 420)
    _pump()
    w._redock(tables)
    _pump()
    assert not tables.isFloating() and tables.height() == docked
    w._float_panel(tables, True)
    _pump()
    assert tables.geometry().getRect() == (60, 70, 640, 420)


@pytest.mark.parametrize("name", ["results", "data_tables"])
def test_a_wide_panel_maximises_from_its_dock_and_goes_back(win, name):
    w = win(780, 780)           # no larger than the offscreen display
    dock = _dock(w, name)
    w._show_panel(dock)
    _pump()
    docked = dock.height()
    button = w._dock_chrome_entries[dock]["max_btn"]
    assert button.text() == "Maximise"
    button.click()
    _pump()
    assert dock.isFloating() and dock.isMaximized()
    assert button.text() == "Restore"
    button.click()
    _pump(20)
    assert not dock.isFloating() and dock.height() == docked
    # Closing its window means "seen it", not "take it away".
    w._float_panel(dock, True)
    dock.close()
    _pump()
    assert not dock.isFloating() and dock.isVisible()


@pytest.mark.parametrize("name", ["inspector", "library", "run"])
def test_closing_any_detached_window_docks_the_panel(win, name):
    w = win()
    dock = _dock(w, name)
    w._show_panel(dock)
    w._float_panel(dock, True)
    _pump()
    dock.setGeometry(50, 60, 420, 510)
    assert dock.close()         # accepted: a refusal would block a log-out
    _pump()
    assert not dock.isFloating() and dock.isVisible()
    assert _toggle(w, name).isChecked()
    w._float_panel(dock, True)
    _pump()
    assert dock.geometry().getRect() == (50, 60, 420, 510)


# ------------------------------------------------- layouts from 0.13.0


def _as_0_13(w, chrome, **extra):
    """A layout as 0.13.0 saved it: per-panel states, no docks."""
    blob = json.loads(json.dumps(w._layout_blob()))
    del blob["collapsed"], blob["compact"]
    blob["chrome"] = {
        "Model Explorer": {"closed": False, "minimized": False},
        "Inspector": {"closed": False, "minimized": False},
        "Results": {"closed": False, "minimized": False},
        **chrome}
    blob.update(extra)
    return blob


def test_an_old_layout_with_one_collapsed_panel_opens_its_dock(win):
    """0.13.0 saved the stuck state of #864: the Inspector collapsed behind
    an open Advisor, and the narrow width that left the dock with."""
    src = win()
    src._show_panel(src._advisor_dock)
    _pump()
    blob = _as_0_13(
        src, {"Inspector": {"closed": False, "minimized": True,
                            "docked_width": 420}},
        side_widths={"left": 300, "right": 127})
    w = win()
    assert w._apply_layout_blob(blob)
    _pump()
    assert not w._collapsed_docks
    assert w._advisor_dock.width() == 420
    assert _tab_bar(w, w._advisor_dock).height() > 15
    _click_tab(w, w._inspector_dock)
    assert not w._inspector_dock.widget().isHidden()
    _drag_right(w, w._inspector_dock, 50)
    assert abs(w._inspector_dock.width() - 470) <= 4


def test_an_old_layout_hides_a_closed_panel_beside_an_open_one(win):
    src = win()
    src._show_panel(src._advisor_dock)
    _pump()
    blob = _as_0_13(src, {"Inspector": {
        "closed": True, "minimized": False, "docked_width": 420}})
    w = win()
    assert w._apply_layout_blob(blob)
    _pump()
    assert w._inspector_dock.isHidden() and w._advisor_dock.width() == 420
    assert not w._inspector_toggle_action.isChecked()


@pytest.mark.parametrize("state", ["closed", "minimized"])
def test_an_old_layout_with_nothing_open_on_a_side_collapses_it(win, state):
    blob = _as_0_13(win(), {"Inspector": {
        "closed": False, "minimized": False, "docked_width": 420,
        state: True}}, side_widths={"left": 300, "right": 26})
    w = win()
    assert w._apply_layout_blob(blob)
    _pump()
    assert w._collapsed_docks == {"right"}
    w._set_dock_collapsed("right", False)
    _pump()
    assert w._inspector_dock.width() == 420


def test_a_new_layout_round_trips_docks_heights_and_windows(win):
    src = win(1600, 1000)
    src._show_panel(src._tags_dock)
    src._float_panel(src._advisor_dock, True)
    src._advisor_dock.setGeometry(40, 50, 450, 520)
    src.resizeDocks([src._results_dock], [450], Qt.Orientation.Vertical)
    _pump()
    height = src._results_dock.height()
    src._set_dock_collapsed("right", True)
    src._show_panel(src._run_dock)
    _pump()
    blob = json.loads(json.dumps(src._layout_blob()))

    w = win(1600, 1000)
    assert w._apply_layout_blob(blob)
    _pump()
    assert w._collapsed_docks == {"right"}
    assert not w._tags_dock.isHidden() and w._tags_toggle_action.isChecked()
    assert w._advisor_dock.isFloating() and w._advisor_dock.isVisible()
    assert w._advisor_dock.windowType() == Qt.WindowType.Window
    assert w._advisor_dock.geometry().getRect() == (40, 50, 450, 520)
    assert _front(w, w._run_dock) == "Run"
    _click_tab(w, w._results_dock)
    assert w._results_dock.height() == height


@pytest.mark.parametrize("fronts", [
    ("explorer", "inspector", "data_tables"),
    ("library", "advisor", "run"),
])
def test_the_front_tabs_are_the_same_after_a_restart(win, fronts):
    src = win()
    src._show_panel(src._advisor_dock)
    for name in fronts:
        src._show_panel(_dock(src, name))
    _pump()
    blob = json.loads(json.dumps(src._layout_blob()))
    w = win()
    assert w._apply_layout_blob(blob)
    QTest.qWait(150)            # nothing queued changes it either
    for name in fronts:
        assert _front(w, _dock(w, name)) == _dock(w, name).windowTitle()


def test_a_0_13_layout_with_the_explorer_closed_adds_no_breakpoints_tab(win):
    """0.13.0 left the hidden Breakpoints panel in the strip as well."""
    closed = {"closed": True, "minimized": False}
    src = win()
    src._breakpoints_dock.show()
    _pump()
    blob = _as_0_13(src, {
        "Model Explorer": {**closed, "docked_width": 240},
        "Part Library": {**closed, "docked_width": 121},
        "Breakpoints": {**closed, "docked_width": 121}})
    w = win()
    assert w._apply_layout_blob(blob)
    _pump()
    assert w._collapsed_docks == {"left"} and w._breakpoints_dock.isHidden()


def test_a_layout_collapsed_by_a_narrow_window_opens_in_a_wide_one(win):
    src = win(900, 700)
    assert src._compact_collapsed == {"left", "right"}
    blob = json.loads(json.dumps(src._layout_blob()))
    w = win(1500, 900)
    assert w._apply_layout_blob(blob)
    _pump()
    assert not w._collapsed_docks and w._explorer_dock.width() > 100


def test_a_side_dock_reopens_at_its_reset_width(win):
    w = win()
    w.reset_layout()
    QTest.qWait(150)
    width = w._explorer_dock.width()
    assert width == w.SIDE_DEFAULT_WIDTHS["left"]
    w._hide_panel(w._library_dock)
    w._hide_panel(w._explorer_dock)
    _pump()
    w._show_panel(w._explorer_dock)
    QTest.qWait(50)
    assert w._explorer_dock.width() == width


def test_the_strip_works_from_the_keyboard(win):
    w = win()
    w._show_panel(w._advisor_dock)
    w._set_dock_collapsed("right", True)
    _pump()
    strip = w._dock_chrome_entries[w._front_panel("right")]["chrome"].strip
    assert strip.focusPolicy() & Qt.FocusPolicy.TabFocus
    assert strip.accessibleName() == \
        "Right dock, collapsed: Inspector, Advisor"
    strip.setFocus()
    QTest.keyClick(strip, Qt.Key.Key_Down)      # from the Advisor, round
    assert strip.accessibleDescription() == "Show Inspector"
    QTest.keyClick(strip, Qt.Key.Key_Return)
    _pump()
    assert not w._collapsed_docks
    assert _front(w, w._inspector_dock) == "Inspector"


@pytest.mark.parametrize("name", ["tags", "library", "breakpoints"])
def test_a_tall_form_scrolls_in_a_short_dock(win, name):
    """No part of the form is smaller than it can be: at 1280 x 800 the
    fields of the Tags panel were drawn on top of each other."""
    w = win(1280, 800)
    dock = _dock(w, name)
    w._show_panel(dock)
    _pump()
    w.resizeDocks([w._results_dock], [450], Qt.Orientation.Vertical)
    _pump()
    area = dock.widget()
    panel = area.widget()
    assert area.height() < panel.minimumSizeHint().height()
    assert panel.height() >= panel.minimumSizeHint().height()
    assert area.verticalScrollBar().maximum() > 0
    assert panel.width() <= area.viewport().width()
    if name == "tags":
        # A note that wraps gets its lines without covering its neighbours.
        panel._selection_label.setText("Select elements on the canvas. " * 5)
        _pump()
        assert panel._selection_label.height() >= \
            panel._selection_label.heightForWidth(
                panel._selection_label.width())
        assert panel._list.geometry().bottom() < \
            panel._new_button.geometry().top()


def test_the_three_dock_buttons_shrink_together(win):
    from raptor.gui.widgets.ribbon import ICON_ONLY
    w = win(1500, 800)
    w._ribbon.select_page_index(w._view_page_index)
    seen = set()
    for width in range(1500, 640, -40):
        w.resize(width, 800)
        _pump(4)
        modes = {b.mode() for b in w._dock_buttons.values()
                 if b.isVisible()}
        assert len(modes) <= 1, width
        seen |= modes
    assert len(seen) > 1 and ICON_ONLY not in seen


def test_the_tag_buttons_are_never_cut(win):
    w = win()
    w._show_panel(w._tags_dock)
    panel = w._tags_panel
    pair = (panel._add_sel, panel._remove_sel)
    for width in (520, 400, 300):
        w.resizeDocks([w._tags_dock], [width], Qt.Orientation.Horizontal)
        _pump()
        for button in pair:
            assert button.width() >= button.sizeHint().width(), width
        assert not pair[0].geometry().intersects(pair[1].geometry())
    assert pair[0].y() < pair[1].y()        # one above the other


def test_a_panel_that_shows_while_its_dock_collapses_does_not_open_it(win):
    """Qt can bring another tab forward while the front one is drawn as a
    strip. Taken for a panel the user opened, it left the front one pinned to
    the strip's width in an open dock, which no longer had a divider."""
    w = win()
    chrome = w._dock_chrome_entries[w._explorer_dock]["chrome"]
    describe = chrome.strip.describe

    def showing_another():
        describe()
        w._on_panel_visibility(w._library_dock, True)
    chrome.strip.describe = showing_another
    w._set_dock_collapsed("left", True)
    _pump()
    assert w._collapsed_docks == {"left"}
    w._set_dock_collapsed("left", False)
    _pump()
    assert w._explorer_dock.maximumWidth() > 10_000
    assert w._explorer_dock.width() > 100
