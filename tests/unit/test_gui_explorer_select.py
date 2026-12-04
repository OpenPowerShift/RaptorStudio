"""#391: the Model Explorer selects by kind, tag and wildcard name."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

from raptor.core import tags as tag_model
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.main_window import MainWindow
from raptor.gui.ui.select_elements import SelectElementsDialog, wildcard_match

REPO = Path(__file__).resolve().parents[2]
GOLD = REPO / "tests" / "golden"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    w = MainWindow()
    w._load_into_app(load_rbd(str(GOLD / "HierarchyExample" / "input.rbd")),
                     "hier.rbd")
    yield w
    w._dirty = False
    w.close()


def test_wildcard_matching_is_case_insensitive():
    assert wildcard_match("SolarP_500W", "solarp*")
    assert wildcard_match("Bus_UR", "Bus_??")
    assert not wildcard_match("Bus_UR", "Bus_???")
    assert wildcard_match("anything", "")


def test_dialog_filters_by_kind_tag_and_pattern(qapp, win):
    tags = ["solar"]
    tag_model.add_tag(win._rbd, "block:1", "solar")
    tag_model.add_tag(win._rbd, "block:8", "solar")
    elements = win._explorer._selectable_elements()
    dlg = SelectElementsDialog(win, elements, tags)
    dlg.kind.setCurrentIndex(dlg.kind.findData("block"))
    dlg.tag.setCurrentIndex(dlg.tag.findData("solar"))
    dlg.pattern.setText("SolarP_*")
    refs = {f"{m['kind']}:{m['id']}" for m in dlg.matches()}
    assert refs == {"block:1", "block:8"}


def test_explorer_selects_matches_and_main_window_uses_them(win, monkeypatch):
    tag_model.add_tag(win._rbd, "block:1", "solar")
    tag_model.add_tag(win._rbd, "block:8", "solar")
    import raptor.gui.ui.modality as modality

    def fake_exec(dlg):
        dlg.kind.setCurrentIndex(dlg.kind.findData("block"))
        dlg.tag.setCurrentIndex(dlg.tag.findData("solar"))
        dlg.pattern.setText("SolarP_*")
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(modality, "exec_dialog", fake_exec)
    seen = []
    win._explorer.elements_selected.connect(seen.append)
    win._explorer.select_elements()
    assert seen and set(seen[0]) == {"block:1", "block:8"}
    # Cross-level matches stay as refs for Data ▸ Tags.
    assert set(win._explorer_selection) == {"block:1", "block:8"}
    assert win._selected_refs() == ["block:1", "block:8"]


def test_same_level_matches_select_on_the_canvas(win, monkeypatch):
    import raptor.gui.ui.modality as modality

    def fake_exec(dlg):
        dlg.kind.setCurrentIndex(dlg.kind.findData("block"))
        dlg.pattern.setText("")
        dlg.within.setChecked(True)
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(modality, "exec_dialog", fake_exec)
    win._explorer.select_elements()
    view = win._diagram_dock.view
    home = {bid for bid, block in view.blocks.items()
            if block.parent_id == 0}
    blocks, _nodes, _events, _hiers = view.selected_elements()
    assert set(blocks) == home and len(home) > 1
    assert set(win._explorer_selection) == {
        f"block:{bid}" for bid in home}


def test_clearing_the_canvas_clears_a_cross_level_tags_selection(win, monkeypatch):
    tag_model.add_tag(win._rbd, "block:1", "solar")
    tag_model.add_tag(win._rbd, "block:8", "solar")
    win.show()
    QApplication.processEvents()
    win._show_tags_dock()
    QApplication.processEvents()
    import raptor.gui.ui.modality as modality

    def fake_exec(dlg):
        dlg.kind.setCurrentIndex(dlg.kind.findData("block"))
        dlg.tag.setCurrentIndex(dlg.tag.findData("solar"))
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(modality, "exec_dialog", fake_exec)
    win._explorer.select_elements()
    assert set(win._tags_panel._selected) == {"block:1", "block:8"}
    win._diagram_dock.view._scene.clearSelection()
    QApplication.processEvents()
    assert win._explorer_selection == []
    assert win._tags_panel._selected == []
