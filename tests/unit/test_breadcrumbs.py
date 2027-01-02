"""The path at the top left of the canvas (#897)."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QUndoStack
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QToolButton

from raptor.api.build import build_from_spec
from raptor.gui.ui import settings
from raptor.gui.ui.breadcrumbs import SETTING
from raptor.gui.ui.diagram import DiagramView


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _default_setting():
    before = settings.get_bool(SETTING, True)
    settings.set_value(SETTING, True)
    yield
    settings.set_value(SETTING, before)


def _model(depth: int, long: str = ""):
    """Hierarchy 100 in the top level, 101 in it, and so on."""
    nodes = [{"id": 1, "name": "Start", "type": "start"},
             {"id": 2, "name": "End", "type": "end"}]
    hiers, links, before, after = [], [], "Start", "End"
    for n in range(depth):
        hid = 100 + n
        parent = {"parent": hid - 1} if n else {}
        nodes += [{"id": 10 + 2 * n, "name": f"In{n}", "type": "in", "parent": hid},
                  {"id": 11 + 2 * n, "name": f"Out{n}", "type": "out", "parent": hid}]
        hiers.append({"id": hid, "name": f"Level{n}{long}", "in_id": 10 + 2 * n,
                      "out_id": 11 + 2 * n, **parent})
        links += [{"from": before, "to": f"In{n}"},
                  {"from": f"Out{n}", "to": after}]
        before, after = f"In{n}", f"Out{n}"
    links += [{"from": before, "to": "Deep"}, {"from": "Deep", "to": after}]
    return build_from_spec({
        "name": "Nested", "nodes": nodes, "links": links, "hierarchies": hiers,
        "blocks": [{"name": "Deep", "id": 50, "parent": 99 + depth}],
        "system": {"term_condition": 10, "num_runs": 1}}, auto_layout=False)


@pytest.fixture
def view(qapp):
    made = []

    def make(depth=3, long="", width=900):
        v = DiagramView()
        v.set_undo_stack(QUndoStack(v))
        v.load_rbd(_model(depth, long))
        v.resize(width, 600)
        v.show()
        qapp.processEvents()
        made.append(v)
        return v
    yield make
    for v in made:
        v.close()
        v.deleteLater()


def _names(v) -> list[str]:
    bar = getattr(v, "_breadcrumbs", None)
    return [] if bar is None or bar.isHidden() else [n for _i, n in bar.path]


def _buttons(v) -> dict[str, QToolButton]:
    return {b.text(): b for b in v._breadcrumbs.findChildren(QToolButton)
            if not b.isHidden()}


def test_the_path_follows_every_move(view):
    v = view()
    assert _names(v) == []
    v.enter_level(100)
    assert _names(v) == ["Home", "Level0"]
    v.locate_id("block", 50)
    assert _names(v) == ["Home", "Level0", "Level1", "Level2"]
    v.go_up()
    assert _names(v) == ["Home", "Level0", "Level1"]
    v.go_home()
    assert _names(v) == []


def test_a_level_goes_there_as_up_does(view):
    v = view()
    v.enter_level(100)
    want = v.transform()
    v._set_level(102)
    QTest.mouseClick(_buttons(v)["Level0"], Qt.MouseButton.LeftButton)
    assert v._current_parent == 100
    assert v.transform() == want
    assert _names(v) == ["Home", "Level0"]
    QTest.mouseClick(_buttons(v)["Home"], Qt.MouseButton.LeftButton)
    assert v._current_parent == 0


def test_the_keyboard_and_a_screen_reader(view):
    v = view()
    v._set_level(101)
    button = _buttons(v)["Level0"]
    assert button.focusPolicy() & Qt.FocusPolicy.TabFocus
    assert button.accessibleName() == "Go to Level0"
    assert v._breadcrumbs.accessibleName() == \
        "Hierarchy path: Home ▸ Level0 ▸ Level1"
    QTest.keyClick(button, Qt.Key.Key_Space)
    assert v._current_parent == 100


def test_a_rename_and_its_undo(view):
    v = view()
    v._set_level(101)
    v.rename_hier(100, "Pumps & valves")
    assert _names(v) == ["Home", "Pumps & valves", "Level1"]
    v._stack.undo()
    assert _names(v) == ["Home", "Level0", "Level1"]


def test_a_long_path_keeps_home_and_the_last_two(view):
    v = view(depth=7, long="_with_a_long_name", width=700)
    v._set_level(106)
    bar = v._breadcrumbs
    assert [i for i, _n in bar.hidden_levels] == [100, 101, 102, 103, 104]
    assert bar.geometry().right() <= v.viewport().width()
    last = [w.text() for w in bar.findChildren(QLabel, "CrumbHere")
            if not w.isHidden()]
    assert len(last) == 1 and last[0].startswith("Level6")
    menu = _buttons(v)["…"].menu()
    menu.actions()[1].trigger()
    assert v._current_parent == 101


def test_a_wider_canvas_shows_more_of_it(view, qapp):
    v = view(depth=5, long="_abc", width=420)
    v._set_level(104)
    assert v._breadcrumbs.hidden_levels
    v.resize(1600, 600)
    qapp.processEvents()
    assert not v._breadcrumbs.hidden_levels


def test_the_preference_acts_at_once(view):
    v = view()
    v._set_level(101)
    v.set_breadcrumbs_enabled(False)
    assert _names(v) == []
    v.go_up()
    assert _names(v) == []
    v.set_breadcrumbs_enabled(True)
    assert _names(v) == ["Home", "Level0"]


@pytest.mark.parametrize("height", [200, 300, 600])
def test_a_fitted_level_is_clear_of_it(view, qapp, height):
    v = view(width=420)
    v.resize(420, height)
    v._set_level(102)
    qapp.processEvents()
    bar = v._breadcrumbs.geometry()
    items = [*v._block_items.values(), *v._node_items.values()]
    assert items
    for item in items:
        box = v.mapFromScene(item.sceneBoundingRect()).boundingRect()
        assert not bar.intersects(box)


def test_it_is_no_part_of_the_scene(view):
    v = view()
    v.enter_level(100)
    assert v._breadcrumbs.parent() is v
    assert all(item.widget() is not v._breadcrumbs
               for item in v.scene().items() if hasattr(item, "widget"))
