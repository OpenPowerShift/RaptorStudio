"""Paste names the copy apart from its source and places it clear (#776)."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRectF
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication

from raptor.core.fileio.rbds import load_rbds

pytestmark = pytest.mark.gui
HOSPITAL = Path(__file__).resolve().parents[2] / "new_docs" / "models" / "Hospital4.rbds"
BLOCKS = {"Feeder", "UPS", "Bypass", "Theatre_DB"}
NODES = {"Ride_Through", "UPS_Split", "UPS_Out", "IPS_Split"}


@pytest.fixture
def view(monkeypatch):
    QApplication.instance() or QApplication([])
    from raptor.gui.ui.diagram import DiagramView
    v = DiagramView()
    v.resize(1000, 600)
    v.load_rbd(load_rbds(str(HOSPITAL)))
    # the pointer is off the canvas unless a test puts it there
    monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: QPoint(-5000, -5000)))
    QApplication.clipboard().clear()
    yield v
    v.deleteLater()


def _names(v):
    rbd = v._rbd_ref
    return ([r["blockName"] for r in rbd.section("BLOCK_DATA").rows if r["ID"] != "0"]
            + [r["Name"] for r in rbd.section("NODE_DATA").rows if r["ID"] != "0"])


def _select_supply(v):
    nodes = {int(r["ID"]) for r in v._rbd_ref.section("NODE_DATA").rows if r["Name"] in NODES}
    v._scene.clearSelection()
    for bid, item in v._block_items.items():
        item.setSelected(v.blocks[bid].name in BLOCKS)
    for nid, item in v._node_items.items():
        item.setSelected(nid in nodes)


def _boxes(v):
    return {(kind, i): it.sceneBoundingRect()
            for kind, items in (("b", v._block_items), ("n", v._node_items))
            for i, it in items.items()}


def _united(rects):
    out = QRectF()
    for rect in rects:
        out = out.united(rect)
    return out


def test_a_pasted_group_has_its_own_names_and_lies_clear_of_its_source(view):
    _select_supply(view)
    assert view.copy_selection() == 8
    before, names, steps = _boxes(view), _names(view), view._stack.count()
    assert view.paste() == 8
    assert view._stack.count() == steps + 1
    new = [n for n in _names(view) if n not in names]
    assert sorted(new) == sorted(f"{n}_2" for n in BLOCKS | NODES)
    # not threaded between the rows: nothing lies in the copy's rectangle
    area = _united(r for k, r in _boxes(view).items() if k not in before)
    assert not any(area.intersects(r) for r in before.values())
    view._stack.undo()
    assert _names(view) == names


def test_a_second_paste_takes_the_next_names_and_the_next_place(view):
    _select_supply(view)
    view.copy_selection()
    view.paste()
    first = _boxes(view)
    view.paste()
    assert {"UPS_2", "UPS_3", "UPS_Split_3"} <= set(_names(view))
    assert len(_names(view)) == len(set(_names(view)))
    area = _united(r for k, r in _boxes(view).items() if k not in first)
    assert not any(area.intersects(r) for r in first.values())


def test_a_cut_and_paste_keeps_the_names(view):
    names = sorted(_names(view))
    _select_supply(view)
    view.cut_selection()
    view.paste()
    assert sorted(_names(view)) == names


def test_paste_here_goes_exactly_where_it_was_asked_to(view):
    _select_supply(view)
    view.copy_selection()
    rows = view._rbd_ref.section("BLOCK_DATA").rows
    feeder = next(r for r in rows if r["blockName"] == "Feeder")
    at = (float(feeder["xPos"]), 90.0)         # across the source, on request
    view.paste(at_model=at)
    copy = next(r for r in rows if r["blockName"] == "Feeder_2")
    assert float(copy["xPos"]) == pytest.approx(at[0], abs=0.01)
    top = max(float(r["yPos"]) for r in rows if r["blockName"] in ("UPS_2", "Bypass_2"))
    assert top == pytest.approx(at[1], abs=0.01)


# ---- a copied hierarchy: its contents have another level's coordinates --------

@pytest.fixture
def hier_view(view):
    from raptor.core.fileio.rbd import load_rbd
    view.load_rbd(load_rbd(str(
        Path(__file__).resolve().parents[1] / "golden" / "HierarchyExample" / "input.rbd")))
    view._scene.clearSelection()
    view._hier_items[26].setSelected(True)
    view.copy_selection()
    return view


def _last_hierarchy(v):
    row = v._rbd_ref.section("HIERARCHY_DATA").rows[-1]
    assert row["Parent"] == "0" and row["ID"] != "26"
    return float(row["xPos"]), float(row["yPos"])


def test_paste_here_puts_a_hierarchy_at_the_pointer(hier_view):
    hier_view.paste(at_model=(1500.0, 600.0))
    assert _last_hierarchy(hier_view) == (1500.0, 600.0)


def test_a_hierarchy_is_pasted_near_its_original(hier_view):
    row = next(r for r in hier_view._rbd_ref.section("HIERARCHY_DATA").rows if r["ID"] == "26")
    x, y = float(row["xPos"]), float(row["yPos"])
    hier_view.paste()
    px, py = _last_hierarchy(hier_view)
    assert abs(px - x) < 5 and abs(py - y) < 5
