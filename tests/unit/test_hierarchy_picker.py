"""The whole-model-or-one-hierarchy picker: home first with a divider, a
short list, and search by typing."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    yield QApplication.instance() or QApplication([])


ROWS = [(i, f"Unit_{i:03d}") for i in range(1, 301)]


def _picker(**kwargs):
    from raptor.gui.widgets.hierarchy_picker import HierarchyPicker
    picker = HierarchyPicker(**kwargs)
    picker.set_hierarchies(ROWS)
    return picker


def test_home_is_first_with_an_icon_and_a_divider_under_it(qapp):
    picker = _picker()
    assert picker.itemText(0) == "Whole model" and picker.itemData(0) == 0
    assert not picker.itemIcon(0).isNull()
    assert picker.itemText(1) == ""                   # the divider
    assert picker.itemText(2) == "Unit_001"
    assert picker.count() == len(ROWS) + 2
    assert picker.is_home()


def test_the_list_is_short_whatever_the_style(qapp):
    from raptor.gui.widgets.hierarchy_picker import MAX_VISIBLE, picker_style
    picker = _picker()
    assert picker.maxVisibleItems() == MAX_VISIBLE <= 15
    assert "combobox-popup: 0" in picker.styleSheet()
    assert "combobox-popup: 0" in picker_style("border: 1px solid red;")


def test_typing_narrows_to_names_containing_the_text(qapp):
    from PySide6.QtCore import Qt
    picker = _picker()
    completer = picker.completer()
    assert completer.filterMode() == Qt.MatchFlag.MatchContains
    completer.setCompletionPrefix("_27")
    found = {completer.completionModel().index(r, 0).data()
             for r in range(completer.completionCount())}
    assert found == {f"Unit_27{d}" for d in range(10)}


def test_a_typed_name_selects_it_and_nonsense_is_put_back(qapp):
    picker = _picker()
    picker.setCurrentIndex(picker.findData(7))
    picker.setEditText("unit_123")
    picker._restore_text()
    assert picker.currentData() == 123
    picker.setEditText("no such hierarchy")
    picker._restore_text()
    assert picker.currentData() == 123 and picker.currentText() == "Unit_123"


def test_refilling_keeps_the_choice_and_home_goes_back(qapp):
    picker = _picker()
    picker.setCurrentIndex(picker.findData(42))
    picker.set_hierarchies(ROWS[:100])
    assert picker.currentData() == 42
    picker.set_hierarchies(ROWS[:10])                 # 42 is gone
    assert picker.is_home()
    picker.setCurrentIndex(picker.findData(3))
    picker.go_home()
    assert picker.is_home() and picker.currentData() == 0


def test_no_hierarchies_means_no_divider(qapp):
    from raptor.gui.widgets.hierarchy_picker import HierarchyPicker
    picker = HierarchyPicker(home_data=None)
    assert picker.count() == 1 and picker.currentData() is None


def test_the_run_panel_scope_has_a_home_button(qapp):
    from raptor.gui.ui.run_panel import RunPanel
    panel = RunPanel()
    panel.set_hierarchies([(5, "Pumps"), (6, "  Pump_A")])
    seen = []
    panel.scope_changed.connect(seen.append)
    assert not panel._scope_home.isEnabled()
    panel._scope.setCurrentIndex(panel._scope.findData(6))
    assert panel.hierarchy_scope() == 6 and panel._scope_home.isEnabled()
    panel._scope_home.click()
    assert panel.hierarchy_scope() == 0 and seen == [6, 0]
    assert not panel._scope_home.isEnabled()


def test_the_home_button_keeps_its_place_when_options_appears(qapp):
    from raptor.gui.ui.run_panel import RunPanel
    panel = RunPanel()
    panel.resize(1400, 300)
    panel.show()
    panel.set_hierarchies([(5, "Pumps")])
    # Model scope sits under More options (#286): open it, as choosing a
    # hierarchy would, so there is a laid-out row to measure.
    panel._more_button.setChecked(True)
    qapp.processEvents()
    at_home = panel._scope_home.geometry()
    panel._scope.setCurrentIndex(panel._scope.findData(5))
    qapp.processEvents()
    assert panel._scope_button.isVisible() and panel._scope_home.isVisible()
    assert panel._scope_home.geometry() == at_home
    # Left of Options, right of the picker.
    assert (panel._scope.geometry().right() < at_home.left()
            < panel._scope_button.geometry().left())


def test_the_home_button_follows_the_picker(qapp):
    from raptor.gui.widgets.hierarchy_picker import home_button
    picker = _picker(home_data=None)
    button = home_button(picker)
    assert not button.isEnabled()
    picker.setCurrentIndex(picker.findData(9))
    assert button.isEnabled()
    button.click()
    assert picker.is_home() and not button.isEnabled()


def test_the_tree_picker_keeps_paths_and_details(qapp):
    from raptor.gui.widgets.hierarchy_picker import HierarchyTreePicker
    picker = HierarchyTreePicker(home_data=None)
    picker.set_hierarchies([
        {"id": 1, "name": "Outer", "path": ["Outer"], "parent": 0,
         "detail": "2 elements"},
        {"id": 2, "name": "Inner", "path": ["Outer", "Inner"], "parent": 1,
         "detail": "3 elements"},
    ])
    assert picker.itemText(0) == "Whole model"
    assert picker.itemText(1) == "Outer"
    assert picker.itemText(2) == "Outer / Inner"
    assert picker.count() == 3
    picker.setCurrentIndex(picker.findData(2))
    assert picker.currentData() == 2 and picker.currentText() == "Outer / Inner"
    picker.go_home()
    assert picker.currentData() is None and picker.is_home()


def test_reopening_the_tree_picker_shows_the_current_nested_hierarchy(qapp):
    from raptor.gui.widgets.hierarchy_picker import HierarchyTreePicker
    picker = HierarchyTreePicker(home_data=None)
    picker.set_hierarchies([
        {"id": 1, "name": "Outer", "path": ["Outer"], "parent": 0},
        {"id": 2, "name": "Inner", "path": ["Outer", "Inner"], "parent": 1},
    ])
    picker.setCurrentIndex(picker.findData(2))
    picker._open()
    assert picker._popup._current == [2]
    current = picker._popup.tree.currentItem()
    assert current is not None and current.text(0) == "Inner"
    assert picker._button.text().endswith("▾")
    assert picker._button.toolTip() == "Outer / Inner"
    assert picker._button.accessibleName() == "Hierarchy: Outer / Inner"
    picker._popup.hide()


def test_the_tree_picker_expands_the_first_level_and_finds_whole_model(qapp):
    from raptor.gui.widgets.hierarchy_picker import HierarchyTreePicker
    picker = HierarchyTreePicker(home_data=None)
    picker.set_hierarchies([
        {"id": 1, "name": "Outer", "path": ["Outer"], "parent": 0},
        {"id": 2, "name": "Inner", "path": ["Outer", "Inner"], "parent": 1},
    ])
    picker._open()
    outer = next(item for item in
                 (picker._popup.tree.topLevelItem(i)
                  for i in range(picker._popup.tree.topLevelItemCount()))
                 if item.text(0) == "Outer")
    assert outer.childCount() and outer.isExpanded()
    assert picker._popup.apply_filter("whole") == 0
    assert not picker._popup._system_item.isHidden()
    picker._popup.hide()


def test_the_home_icon_is_redrawn_when_the_theme_changes(qapp):
    """Drawn once in the light theme's text colour, it was dark on dark
    after switching to the dark theme."""
    from raptor.gui.resources.design_tokens import ThemeManager
    from raptor.gui.widgets.hierarchy_picker import home_button
    theme = ThemeManager.instance()
    was_dark = theme.is_dark
    picker = _picker()
    button = home_button(picker)

    def ink(icon):
        image = icon.pixmap(16, 16).toImage()
        colours = [image.pixelColor(x, y) for x in range(16) for y in range(16)]
        opaque = [c for c in colours if c.alpha() > 128]
        return sum(c.lightness() for c in opaque) / max(1, len(opaque))

    try:
        theme.set_dark(False)
        light = (ink(button.icon()), ink(picker.itemIcon(0)))
        theme.set_dark(True)
        dark = (ink(button.icon()), ink(picker.itemIcon(0)))
    finally:
        theme.set_dark(was_dark)
    # Dark ink on the light theme, light ink on the dark one.
    assert light[0] < 128 < dark[0]
    assert light[1] < 128 < dark[1]
