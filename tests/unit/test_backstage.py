"""The full-page File view: start page, examples gallery, recent list.

It opens at start-up (`MainWindow.show_start_page`), so the first screen
says what to do -- a blank model, an example, a recent file, or the User
Guide -- instead of an empty canvas.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QPushButton

from raptor.gui.examples import EXAMPLES, TUTORIALS, thumbnail
from raptor.gui.ui import help_targets

pytestmark = pytest.mark.gui

ROOT = Path(__file__).resolve().parents[2]
MODEL = str(ROOT / "tests/golden/TwoBlockRedundancy/input.rbd")


@pytest.mark.parametrize("ex", (*EXAMPLES, *TUTORIALS),
                         ids=lambda e: e.file)
def test_every_example_exists_and_has_both_thumbnails(ex):
    assert (ROOT / "new_docs" / "models" / ex.file).is_file()
    for dark in (False, True):
        assert thumbnail(ex, dark).is_file(), (
            f"{thumbnail(ex, dark).name} missing: run "
            "tools/make_example_thumbnails.py")


@pytest.fixture
def win():
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    # The start page is a user preference another test may have turned
    # off; this file asserts it opens, so it owns the setting.
    old_start = settings.get("startup/show_start_page", None)
    settings.remove("startup/show_start_page")
    settings.set_value("files/recent", [MODEL])
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    try:
        yield w
    finally:
        w._dirty = False
        w.close()
        if old_start is None:
            settings.remove("startup/show_start_page")
        else:
            settings.set_value("startup/show_start_page", old_start)


def test_start_up_opens_on_the_home_page(win):
    win.show_start_page()
    bs = win._backstage
    assert bs.isVisible()
    assert bs._pages.currentWidget() is bs._home_page
    rows = bs._home_page.findChildren(QPushButton, "BackstageRecentRow")
    assert [r.toolTip() for r in rows] == [MODEL]


def test_the_start_page_can_be_turned_off(win):
    from raptor.gui.ui import settings
    from raptor.gui.ui.backstage import START_KEY
    settings.set_value(START_KEY, False)
    try:
        win.show_start_page()
        assert getattr(win, "_backstage", None) is None \
            or not win._backstage.isVisible()
    finally:
        settings.set_value(START_KEY, True)


def test_no_start_page_over_an_open_model(win):
    from raptor.core.fileio.rbd import load_rbd
    win._load_into_app(load_rbd(MODEL), MODEL)
    win.show_start_page()
    assert getattr(win, "_backstage", None) is None \
        or not win._backstage.isVisible()


def test_the_new_page_lists_every_tutorial_example(win):
    win._show_backstage("New")
    shown = {c.property("example").file for c in win._backstage._cards
             if c.property("example") is not None}
    assert {ex.file for ex in (*EXAMPLES, *TUTORIALS)} <= shown


def test_an_example_opens_as_an_unsaved_copy(win):
    win._show_backstage("New")
    card = next(c for c in win._backstage._cards
                if c.property("example") is EXAMPLES[0])
    card.click()
    assert not win._backstage.isVisible()
    assert win._current_file is None          # Save cannot overwrite it
    assert win._rbd is not None and win._diagram_dock.view.blocks


def test_the_blank_card_makes_a_new_model(win):
    win._show_backstage("New")
    blank = next(c for c in win._backstage._cards
                 if c.property("example") is None)
    blank.click()
    assert win._rbd is not None
    assert [b.name for b in win._diagram_dock.view.blocks.values()] == ["Block_1"]


def test_search_filters_the_recent_list(win, tmp_path):
    from raptor.gui.ui import settings
    a, b = tmp_path / "pump_station.rbd", tmp_path / "boiler.rbd"
    for p in (a, b):
        p.write_bytes(Path(MODEL).read_bytes())
    settings.set_value("files/recent", [str(a), str(b)])
    win._show_backstage("Recent")
    bs = win._backstage
    bs._search.setText("pump")
    assert bs.visible_paths() == [str(a)]
    bs._search.setText("nothing-like-this")
    assert bs.visible_paths() == [] and bs._empty.isVisible()


def test_print_and_export_tiles_refresh_their_unavailable_reason(win):
    """The File view is built before a model opens; its tiles must follow
    the actions afterwards, not keep "open or create a model first"."""
    win._show_backstage("Print and Export")
    bs = win._backstage
    assert all("Unavailable:" in tile.toolTip() for tile in bs._tiles
               if not tile.property("tileAction").isEnabled())
    win._new_file()
    QApplication.processEvents()
    assert all("Unavailable:" not in tile.toolTip() for tile in bs._tiles)
    assert all(tile.isEnabled() for tile in bs._tiles)


def test_ai_assistant_is_a_top_level_file_view_link_to_the_docs(
        win, monkeypatch):
    fired = []
    monkeypatch.setattr(
        win, "_open_doc",
        lambda name, anchor=None: fired.append((name, anchor)))
    win._show_backstage()
    bs = win._backstage
    button = next(b for b in bs.findChildren(QPushButton, "BackstageNavItem")
                  if b.text() == "AI Assistant")
    button.click()
    assert fired == [(help_targets.MCP, None)]
    assert not bs.isVisible()          # the help viewer replaces the view


def test_the_learn_links_run_the_help_commands(win, monkeypatch):
    fired = []
    monkeypatch.setattr(win._guide_action, "trigger", lambda: fired.append(1))
    win._show_backstage("Home")
    btn = next(b for b in win._backstage.findChildren(QPushButton, "BackstageLearn")
               if b.text() == "User Guide")
    btn.click()
    assert fired == [1]


def test_it_follows_the_window_size(win):
    win._show_backstage()
    win.resize(1100, 700)
    QApplication.processEvents()
    assert win._backstage.size() == win.size()


def test_escape_closes_the_file_view(win):
    """Two Esc shortcuts (the window's and the File view's) were ambiguous,
    so Qt fired neither and Esc never closed the view."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    app = QApplication.instance()
    win.show_start_page()
    app.processEvents()
    assert win._backstage.isVisible()
    QTest.keyClick(win, Qt.Key.Key_Escape)
    app.processEvents()
    assert not win._backstage.isVisible()


def test_a_dock_raised_while_the_file_view_is_open_stays_under_it(win):
    """A run finishing raised the Results dock over the File view."""
    from PySide6.QtWidgets import QWidget
    win._show_backstage()
    app = QApplication.instance()
    win._results_dock.raise_()
    app.processEvents()
    widgets = [c for c in win.children() if isinstance(c, QWidget)
               and c.isVisible()]
    assert widgets[-1] is win._backstage


def test_no_model_ok_badge_without_a_model(win):
    win._dirty = False
    win._close_current_file()
    QApplication.processEvents()
    assert not win._validation_badge.isVisible()
    win._new_file()
    QApplication.processEvents()
    assert win._validation_badge.isVisible()
    assert win._untitled_save_path().endswith("Untitled.rbds")


def test_down_arrow_from_the_search_box_moves_into_the_list(win):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    win._show_backstage("Recent")
    bs = win._backstage
    QTest.keyClick(bs._search, Qt.Key.Key_Down)
    assert bs._list.hasFocus() or bs._list.currentItem() is not None
    assert bs._list.currentItem() is bs._list.topLevelItem(0)


def test_a_refresh_during_a_press_does_not_lose_the_recent_click(win):
    """Pressing a Home recent row moves focus, and a focus change refreshes
    the commands; that used to rebuild the rows, destroying the pressed
    button so its release never completed and the file did not open."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    win.show_start_page()
    bs = win._backstage
    row = bs._home_page.findChildren(QPushButton, "BackstageRecentRow")[0]
    pt = row.mapTo(win, QPoint(row.width() // 2, row.height() // 2))
    QTest.mousePress(win.windowHandle(), Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, pt)
    win._refresh_commands()                 # what a focus change triggers
    QApplication.processEvents()
    QTest.mouseRelease(win.windowHandle(), Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier, pt)
    QApplication.processEvents()
    assert win._current_file == MODEL
    assert not bs.isVisible()


def test_a_refresh_with_an_unchanged_list_keeps_the_rows(win):
    win.show_start_page()
    bs = win._backstage
    before = bs._home_page.findChildren(QPushButton, "BackstageRecentRow")
    win._refresh_commands()
    QApplication.processEvents()
    after = bs._home_page.findChildren(QPushButton, "BackstageRecentRow")
    assert [id(b) for b in before if b.isVisible()] \
        == [id(b) for b in after if b.isVisible()]


def test_the_file_view_has_an_import_page_with_availability_workbench(win):
    """Importers sit on their own Import page (one tile per format), not
    among Open/Save in the nav column."""
    from raptor.gui.command_table import BACKSTAGE
    sections = dict(BACKSTAGE)
    assert sections["Import"] == ("file.import_awb", "data.import_table",
                                  "data.import_template")
    assert "file.import_awb" not in sections["File"]
    win._show_backstage("Import")
    bs = win._backstage
    names = [b.text() for b in bs._nav_buttons]
    assert names.index("Import") == names.index("Print and Export") - 1
    page, _btn = bs._page_by_name["Import"]
    tiles = [t for t in bs._tiles if page.isAncestorOf(t)]
    assert [t.accessibleName() for t in tiles] == [
        "Import Availability Workbench…", "Import Table…",
        "Data Table Template…"]


def test_the_view_is_called_file_and_the_back_button_says_where_it_goes(win):
    """G8: the button, the nav item and the page title all say "File", and
    the back arrow is labelled rather than a bare chevron."""
    from PySide6.QtWidgets import QLabel
    win._show_backstage("Home")
    bs = win._backstage
    page, btn = bs._page_by_name["Home"]
    assert btn.text() == "File" and btn.isChecked()
    assert "Home" not in [b.text() for b in bs._nav_buttons]
    titles = [lab.text() for lab in page.findChildren(QLabel, "BackstageTitle")]
    assert titles == ["File"]
    assert bs._back.text() == "Back to model"
    assert bs._back.accessibleName() == "Back to model"
    assert bs._back.toolTip() == "Back to model (Esc)"
    bs._back.click()
    assert not bs.isVisible()
