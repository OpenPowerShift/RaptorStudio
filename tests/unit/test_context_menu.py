"""The right-click menus: names, icons, reasons, keys and groups (#889)."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from raptor.core.fileio.model_file import load_model_file
from raptor.gui.command_table import COMMANDS
from raptor.gui.ui import context_menu
from raptor.gui.ui.context_menu import Common, ContextMenu
from raptor.gui.ui.diagram import DiagramView

MODEL = "new_docs/models/SolarFarm1.rbds"
STATION = 107
COMMON = ["Cut", "Copy", "Paste", "Duplicate", "Delete"]


@pytest.fixture
def view():
    app = QApplication.instance() or QApplication([])
    QApplication.clipboard().clear()
    v = DiagramView()
    v.resize(900, 600)
    v.show()
    v.load_rbd(load_model_file(MODEL))
    app.processEvents()
    yield v
    v.close()


class _Event:
    def __init__(self, point: QPoint) -> None:
        self._point = QPointF(point)

    def position(self) -> QPointF:
        return self._point

    def accept(self) -> None:
        pass


def _menu(view, item, choose: str | None = None) -> ContextMenu:
    got = []

    def answer(menu, _event):
        got.append(menu)
        return next((a for a in menu.commands() if a.text() == choose), None)
    view._exec_menu = answer
    view.centerOn(item)
    view._show_context_menu(
        _Event(view.mapFromScene(item.sceneBoundingRect().center())))
    return got[0]


def _enter(view):
    view._set_level(STATION)
    return next(i for b, i in view._block_items.items()
                if view.blocks[b].name == "Comb_07_01")


def _top(menu) -> list[str]:
    """The menu's own lines, with "-" between the groups."""
    lines = ["-" if a.isSeparator() else a.text() for a in menu.actions()]
    return [line for line in lines if line]


def test_every_element_has_the_same_groups_in_the_same_order(view):
    oval = _menu(view, view._hier_items[STATION])
    assert [a.text() for a in oval.common_actions] == COMMON
    assert _top(oval) == [
        "-", "Open Hierarchy", "Properties", "Tags…", "Out of Service", "-",
        "Dissolve Hierarchy (keep contents)", "Remove Links",
        "Duplicate Special", "Paste Special", "-",
        "Convert Comment to Annotation", "Breakpoints"]
    block = _menu(view, _enter(view))
    assert [a.text() for a in block.common_actions] == COMMON
    assert _top(block) == [
        "-", "Properties", "Tags…", "Out of Service", "-", "Move to",
        "Remove Links", "Duplicate Special", "Paste Special", "-",
        "Convert Comment to Annotation", "Breakpoints"]


def test_several_selected_keep_the_common_commands(view):
    _enter(view)
    items = list(view._block_items.values())[:3]
    for item in items:
        item.setSelected(True)
    menu = _menu(view, items[0])
    assert [a.text() for a in menu.common_actions if a.isEnabled()] == \
        ["Cut", "Copy", "Duplicate", "Delete"]
    assert "Delete the 3 selected items" in menu.common_actions[-1].toolTip()
    assert "Align" in _top(menu)
    assert len(view._scene.selectedItems()) == 3


def test_a_menu_opened_on_something_else_is_about_that(view):
    """Delete would have removed the earlier selection, not the block under
    the pointer."""
    clicked = _enter(view)
    for item in list(view._block_items.values())[1:4]:
        item.setSelected(True)
    clicked.setSelected(False)
    _menu(view, clicked)
    assert view._scene.selectedItems() == [clicked]


def test_an_entry_that_is_not_available_says_why(view):
    menu = _menu(view, _enter(view))
    entries = {a.text(): a for a in menu.commands()}
    assert menu.toolTipsVisible()
    for text, why in (("Paste", "copy an element"),
                      ("Paste Special", "copy an element first"),
                      ("Convert Comment to Annotation", "has no comment")):
        assert not entries[text].isEnabled(), text
        assert why in entries[text].toolTip(), text


def test_every_disabled_entry_has_a_reason(view):
    start = next(i for n, i in view._node_items.items()
                 if view.nodes[n].type_node == 1)
    for find in (lambda: start, lambda: view._hier_items[STATION],
                 lambda: _enter(view)):
        menu = _menu(view, find())
        silent = [a.text() for a in menu.commands() if not a.isEnabled()
                  and not a.toolTip().strip(a.text())
                  # inside a submenu that is off, and says why itself
                  and not a.text().startswith("Paste ")]
        assert silent == []


def test_the_menu_does_what_the_entry_says(view):
    block = _enter(view)
    before = len(view.blocks)
    _menu(view, block, choose="Duplicate")
    assert len(view.blocks) == before + 1
    _menu(view, _enter(view), choose="Delete")
    assert len(view.blocks) == before


def test_a_command_has_the_ribbons_name_and_icon():
    """One command, one name, one icon: `command` takes them from the table.
    A name of its own is only for a label that the ribbon's group completes."""
    specs = {s.id: s for s in COMMANDS}
    _app = QApplication.instance() or QApplication([])
    menu = ContextMenu()
    for spec in specs.values():
        action = menu.command(spec.id, lambda: None)
        expected = "Delete" if spec.id == "model.delete" else spec.text
        assert action.text() == expected
        assert action.icon().isNull() == (not spec.icon)
        assert action.shortcut().isEmpty() or \
            action.shortcutContext() == Qt.ShortcutContext.WidgetShortcut


def test_the_canvas_menus_use_no_other_name_for_a_ribbon_icon(view):
    """An entry made by hand must not be a second name for a command."""
    own = {s.icon.partition(":")[0] for s in COMMANDS
           if s.id in ("home.cut", "home.copy", "home.paste",
                       "home.duplicate", "model.delete", "data.tags")}
    import inspect
    from raptor.gui.ui import diagram_menu
    source = inspect.getsource(diagram_menu)
    by_hand = {name for name in own if f'"{name}:' in source}
    assert by_hand == {"delete_icon"}            # *Delete Routing Point*


# -- the row at the top -----------------------------------------------------

@pytest.fixture
def row_menu():
    QApplication.instance() or QApplication([])
    did = []
    menu = ContextMenu()
    menu.common(
        Common("home.cut", lambda: did.append("cut")),
        Common("home.copy", lambda: did.append("copy")),
        Common("home.paste", lambda: did.append("paste"), False, "no clip"),
        Common("model.delete", lambda: did.append("delete")))
    menu.item("Below", lambda: did.append("below"))
    return menu, did


def _ask(menu, drive) -> None:
    """Open the menu as `exec` does, drive it, and run the choice."""
    def go() -> None:
        try:
            drive()
        finally:
            menu.close()
    QTimer.singleShot(50, go)
    menu.run(menu.ask(QPoint(10, 10)))


def test_enter_on_a_menu_just_opened_does_nothing(row_menu):
    menu, did = row_menu
    _ask(menu, lambda: QTest.keyClick(menu, Qt.Key.Key_Return))
    assert did == []


def test_the_arrows_reach_the_row_and_skip_what_is_off(row_menu):
    menu, did = row_menu

    def drive() -> None:
        QTest.keyClick(menu, Qt.Key.Key_Down)
        for _ in range(2):
            QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Right)
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Return)
    _ask(menu, drive)
    assert did == ["delete"]


def test_down_leaves_the_row(row_menu):
    menu, did = row_menu

    def drive() -> None:
        QTest.keyClick(menu, Qt.Key.Key_Down)
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Down)
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Return)
    _ask(menu, drive)
    assert did == ["below"]


def test_a_click_in_the_row_closes_the_menu_and_runs_once(row_menu):
    menu, did = row_menu
    _ask(menu, lambda: QTest.mouseClick(menu._row.buttons[1],
                                        Qt.MouseButton.LeftButton))
    assert did == ["copy"] and not menu.isVisible()


def test_the_rows_buttons_have_names_and_keys(row_menu):
    menu, _did = row_menu
    assert [b.text() for b in menu._row.buttons] == \
        ["Cut", "Copy", "Paste", "Delete"]
    assert "(Ctrl+X)" in menu.common_actions[0].toolTip()
    assert "no clip" in menu.common_actions[2].toolTip().lower()


@pytest.mark.parametrize("selected", [True, False])
def test_the_menu_key_opens_the_menu_of_the_selection(view, selected):
    block = _enter(view)
    block.setSelected(selected)
    got = []
    view._exec_menu = lambda menu, _event: got.append(menu)
    QApplication.sendEvent(view, QContextMenuEvent(
        QContextMenuEvent.Reason.Keyboard, QPoint(5, 5),
        view.mapToGlobal(QPoint(5, 5))))
    assert len(got) == 1
    assert ("Properties" in _top(got[0])) == selected


def test_a_disabled_entry_looks_disabled_in_every_menu():
    from raptor.gui.resources.design_tokens import ThemeManager
    app = QApplication.instance() or QApplication([])
    ThemeManager.instance().set_dark(False)
    menu = QMenu()
    menu.addAction("WWWW")
    menu.addAction("WWWW").setEnabled(False)
    menu.popup(QPoint(0, 0))
    app.processEvents()
    image = menu.grab().toImage()

    def darkest(action) -> int:
        box = menu.actionGeometry(action)
        return min(image.pixelColor(x, y).lightness()
                   for x in range(box.left() + 2, box.right() - 2)
                   for y in range(box.top() + 2, box.bottom() - 2))
    on, off = menu.actions()
    menu.close()
    assert darkest(off) > darkest(on) + 30


def test_an_icon_can_be_drawn_for_every_name_used():
    for name in ("copy_icon:text", context_menu.GO_ICON):
        assert not context_menu.icon(name).isNull()
    assert context_menu.icon("").isNull()
