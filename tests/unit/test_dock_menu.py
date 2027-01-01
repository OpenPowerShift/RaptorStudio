"""View ▸ Panels: the Left, Right and Bottom lists of panels to show."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui


@pytest.fixture
def win():
    app = QApplication.instance() or QApplication([])
    QSettings().clear()
    w = MainWindow()
    w._dirty = False
    w.resize(1500, 900)
    w.show()
    _pump()
    yield w
    w._dirty = False
    w.close()
    app.processEvents()
    QSettings().clear()


def _pump(turns: int = 10) -> None:
    for _ in range(turns):
        QApplication.processEvents()


def _open(w, edge):
    menu = w._dock_buttons[edge].defaultAction().menu()
    menu.popup(w.mapToGlobal(QPoint(200, 120)))
    _pump()
    return menu


def _names(menu):
    """The panel rows, without their shortcuts."""
    return [row.text().split("\t")[0] for row in menu._rows.values()]


def _row(menu, name):
    return next(a for a in menu.actions() if a.text().startswith(name))


def _click(menu, row):
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton,
                     pos=menu.actionGeometry(row).center())
    _pump()


def test_every_panel_is_in_exactly_one_list(win):
    listed = [name.split(" — ")[0] for edge in ("left", "right", "bottom")
              for name in _names(_open(win, edge))]
    assert sorted(listed) == sorted(
        a.text() for a in win._panel_commands().values())
    # One name for a panel, wherever it is written.
    for dock, action in win._panel_commands().items():
        assert action.text() == dock.windowTitle()


def test_the_list_opens_from_the_whole_button(win):
    from PySide6.QtWidgets import QToolButton
    for button in win._dock_buttons.values():
        assert button.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup
        assert button.toolTip()


def test_ticking_shows_and_hides_panels_and_the_list_stays_open(win):
    menu = _open(win, "right")
    advisor, inspector = _row(menu, "Advisor"), _row(menu, "Inspector")
    assert inspector.isChecked() and not advisor.isChecked()
    _click(menu, advisor)
    assert menu.isVisible() and advisor.isChecked()
    assert win._advisor_dock.isVisible()
    # The Inspector is behind the Advisor now: the first click brings it
    # to the front, the second hides it.
    assert "in front" in advisor.text() and "in front" not in inspector.text()
    _click(menu, inspector)
    assert inspector.isChecked() and win._panel_is_front(win._inspector_dock)
    assert "in front" in inspector.text() and "in front" not in advisor.text()
    _click(menu, inspector)
    assert menu.isVisible() and not inspector.isChecked()
    assert win._inspector_dock.isHidden()
    # The keyboard too.
    menu.setActiveAction(advisor)
    QTest.keyClick(menu, Qt.Key.Key_Space)
    _pump()
    assert menu.isVisible() and win._advisor_dock.isHidden()
    menu.close()


def test_a_row_in_a_collapsed_dock_opens_it(win):
    win._show_panel(win._advisor_dock)
    win._set_dock_collapsed("right", True)
    _pump()
    menu = _open(win, "right")
    assert not any("in front" in name for name in _names(menu))
    _click(menu, _row(menu, "Inspector"))
    assert not win._collapsed_docks
    assert win._panel_is_front(win._inspector_dock)
    menu.close()


def test_the_advisor_with_findings_leaves_the_list_open(win):
    """A card's buttons were shown before they had a parent: a window for a
    moment, which closed the list and took the focus."""
    from raptor.core.fileio.model_file import load_model_file
    win._load_into_app(load_model_file("new_docs/models/SolarFarm1.rbds"),
                       "new_docs/models/SolarFarm1.rbds")
    _pump()
    shown = []

    class Windows(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) \
                    and obj.isWindow() and not isinstance(obj, QMenu):
                shown.append(type(obj).__name__)
            return False

    watch = Windows()
    app = QApplication.instance()
    menu = _open(win, "right")
    app.installEventFilter(watch)
    try:
        _click(menu, _row(menu, "Advisor"))
        QTest.qWait(300)
    finally:
        app.removeEventFilter(watch)
    assert win._advisor_panel.cards            # it did load findings
    assert not shown
    assert menu.isVisible()
    menu.close()
    win._advisor_toggle_action.trigger()
    _pump()
    assert win._advisor_dock.isHidden()


def test_the_first_line_collapses_and_expands_the_dock(win):
    menu = _open(win, "left")
    first = menu.actions()[0]
    assert first.text() == "Collapse the left dock"
    _click(menu, first)
    assert win._collapsed_docks == {"left"} and not menu.isVisible()
    menu = _open(win, "left")
    assert menu.actions()[0].text() == "Expand the left dock"
    # Ticking a panel opens the dock it is in.
    _click(menu, _row(menu, "Breakpoints") if
           _row(menu, "Breakpoints").isEnabled() else menu.actions()[0])
    assert not win._collapsed_docks
    menu.close()


def test_an_unavailable_panel_is_greyed_and_says_why(win):
    menu = _open(win, "right")
    for name in ("Live Log", "Failure Effects"):
        row = _row(menu, name)
        assert not row.isEnabled() and " — needs " in row.text()
        assert "Unavailable" in row.toolTip()
        _click(menu, row)
        assert menu.isVisible() and not row.isChecked()
    menu.close()


def test_the_lists_follow_panels_and_mark_detached_ones(win):
    win._move_dock_to_edge(win._inspector_dock, "left")
    _pump()
    assert "Inspector — in front" in _names(_open(win, "left"))
    assert "Inspector" not in _names(_open(win, "right"))
    win._float_panel(win._inspector_dock, True)
    _pump()
    menu = _open(win, "left")
    assert "Inspector — in its own window" in _names(menu)
    assert _row(menu, "Inspector").isChecked()
    _click(menu, _row(menu, "Inspector"))
    assert win._inspector_dock.isHidden()
    menu.close()


def test_an_emptied_dock_says_how_to_fill_it(win):
    for dock in list(win._panels()):
        if win._panel_edge(dock) == "left":
            win._move_dock_to_edge(dock, "right")
    _pump()
    menu = _open(win, "left")
    assert not menu._rows
    assert not menu.actions()[0].isEnabled()
    assert not menu.actions()[2].isEnabled()
    menu.close()


def test_a_key_tip_opens_the_list(win):
    win._show_page_tips("View")
    win._key_tips_active = True
    assert {"L", "R", "B"} <= {b.text() for b in win._key_tip_badges}
    from PySide6.QtCore import QEvent, QTimer
    from PySide6.QtGui import QKeyEvent
    menu = win._dock_buttons["right"].defaultAction().menu()
    seen = []
    QTimer.singleShot(200, lambda: (seen.append(menu.isVisible()),
                                    menu.close()))
    win._key_press_event_filter(win, QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_R,
        Qt.KeyboardModifier.NoModifier, "r"))
    QTest.qWait(300)
    assert seen == [True]


def test_reset_panels_undoes_every_kind_of_change(win):
    win._set_dock_collapsed("right", True)
    win._hide_panel(win._explorer_dock)
    win._float_panel(win._results_dock, True)
    _pump()
    win._reset_layout_action.trigger()
    _pump(20)
    assert not win._collapsed_docks
    assert win._explorer_dock.isVisible() and win._inspector_dock.isVisible()
    assert not win._results_dock.isFloating()
    assert win._statusbar.currentMessage() == "Panels reset"


def test_the_panel_shortcuts(win):
    keys = {a.text(): a.shortcut().toString()
            for a in win._panel_commands().values()}
    assert keys["Model Explorer"] == "Ctrl+Shift+E"
    assert keys["Inspector"] == "Ctrl+Shift+I"
    assert keys["Data Tables"] == "Ctrl+Shift+D"
    assert keys["Part Library"] == "Ctrl+Shift+L"
    assert keys["Breakpoints"] == "Ctrl+Shift+B"
    assert keys["Advisor"] == "Ctrl+Shift+A"
    assert keys["Tags"] == "Ctrl+Shift+T"


def test_command_search_tells_the_run_panel_from_run(win):
    from raptor.gui.ui.command_search import CommandSearch
    search = CommandSearch(win)
    search._fill("run")
    texts = [search.results.item(i).text()
             for i in range(search.results.count())]
    run = next(i for i, t in enumerate(texts) if t.startswith("Run    F5"))
    assert run < texts.index("Run (panel)")
    search._fill("reset panels")
    assert search.results.item(0).text() == "Reset Panels"
    search._fill("collapse")
    assert any("Left Dock" in search.results.item(i).text()
               for i in range(search.results.count()))
    search.deleteLater()


# -- moving panels to the other side (#883) --------------------------------

def _click_arrow(menu, name):
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton,
                     pos=menu.move_rect(_row(menu, name)).center())
    _pump()


def test_the_arrow_moves_a_panel_and_the_list_stays_open(win):
    menu = _open(win, "right")
    assert win._inspector_dock.isVisible()
    _click_arrow(menu, "Inspector")
    assert menu.isVisible()
    assert "Inspector" not in _names(menu)
    assert win._panel_edge(win._inspector_dock) == "left"
    assert not win._inspector_dock.isHidden()
    menu.close()
    assert "Inspector — in front" in _names(_open(win, "left"))


def test_a_hidden_panel_moves_and_stays_hidden(win):
    win._hide_panel(win._tags_dock)
    edge = win._panel_edge(win._tags_dock)
    menu = _open(win, edge)
    _click_arrow(menu, "Tags")
    assert win._panel_edge(win._tags_dock) != edge
    assert win._tags_dock.isHidden()
    menu.close()


@pytest.mark.parametrize("edge, key", [
    ("right", Qt.Key.Key_Left), ("left", Qt.Key.Key_Right)])
def test_the_arrow_key_moves_the_row(win, edge, key):
    menu = _open(win, edge)
    dock, row = next(iter(menu._rows.items()))
    menu.setActiveAction(row)
    QTest.keyClick(menu, key)
    _pump()
    assert win._panel_edge(dock) == ("left" if edge == "right" else "right")
    assert "arrow key" in row.toolTip() if row in menu._moves else True
    menu.close()


def test_the_bottom_list_has_no_arrows(win):
    menu = _open(win, "bottom")
    assert not menu._moves
    assert not any("Swap" in a.text() for a in menu.actions())
    menu.close()


def test_swap_moves_both_docks_with_their_widths_and_back(win):
    win._settle_side_width("left", 300)
    win._settle_side_width("right", 420)
    _pump()
    def state():
        return ({d.objectName(): (win._panel_edge(d), d.isHidden())
                 for d in win._panels()},
                {e: getattr(win._front_panel(e), "objectName", str)()
                 for e in ("left", "right")},
                {e: win._front_panel(e).width() for e in ("left", "right")})
    panels, front, width = state()
    _row(_open(win, "left"), "Swap").trigger()
    _pump(40)
    now, now_front, now_width = state()
    other = {"left": "right", "right": "left", "bottom": "bottom"}
    assert now == {n: (other[e], h) for n, (e, h) in panels.items()}
    assert now_front == {other[e]: n for e, n in front.items()}
    for e, w in width.items():
        assert abs(now_width[other[e]] - w) <= 12
    win._swap_sides()
    _pump(40)
    assert state()[:2] == (panels, front)


def test_swap_takes_a_collapsed_dock_across(win):
    win._set_dock_collapsed("left", True)
    _pump()
    win._swap_sides()
    _pump()
    assert win._dock_is_collapsed("right")
    assert not win._dock_is_collapsed("left")


def test_reset_panels_is_in_the_list(win):
    win._swap_sides()
    _pump()
    _row(_open(win, "left"), "Reset Panels").trigger()
    _pump()
    assert win._panel_edge(win._inspector_dock) == "right"
    assert win._panel_edge(win._explorer_dock) == "left"


def test_a_detached_panels_menu_belongs_to_its_window(win, monkeypatch):
    """Wayland puts a menu beside the window that it belongs to (#884)."""
    dock = win._inspector_dock
    win._float_panel(dock, True)
    _pump()
    assert win._dock_context_menu(dock).parent() is dock
