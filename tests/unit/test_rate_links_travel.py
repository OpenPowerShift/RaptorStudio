"""Rate links travel with their elements (#824): Copy/Paste, Duplicate,
Arrange > Array, a hierarchy copied with its contents, and a paste into
another model. Undo takes the copies' links away again."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from raptor.core import rate_links
from raptor.core.edit import clipboard_payload as cp
from raptor.core.fileio.rbd import load_rbd

GOLD = Path(__file__).resolve().parents[1] / "golden"
KEY = "PreLDTParam1"          # the Pre-LDT mean, as the Inspector names it

pytestmark = pytest.mark.gui


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def _view(rate: float = 48.0, *, linked: bool = True):
    """SingleHierarchy (one block, 3, inside hierarchy H, 10) with block 3's
    lognormal Pre-LDT mean linked to @Inverter_response."""
    from raptor.gui.ui.diagram import DiagramView
    rbd = load_rbd(str(GOLD / "SingleHierarchy" / "input.rbd"))
    row = next(r for r in rbd.sections["BLOCK_DATA"].rows if r["ID"] == "3")
    row["Pre-LDTDist"], row["Param1#1"], row["Param2#1"] = "7", "48", "4"
    rbd.rates = [{"name": "Inverter_response", "expr": str(rate),
                  "value": rate, "description": "hours"}]
    if linked:
        rbd.formulas = {f"block:3:{KEY}": {"rate": "Inverter_response",
                                            "value": rate}}
    v = DiagramView()
    v.load_rbd(rbd)
    return v


def _linked_blocks(rbd) -> set[int]:
    return {int(k.split(":")[1]) for k, rec in (rbd.formulas or {}).items()
            if k.endswith(f":{KEY}") and rec.get("rate") == "Inverter_response"}


def _pre_ldt_means(rbd) -> dict[int, float]:
    return {int(r["ID"]): float(r["Param1#1"])
            for r in rbd.sections["BLOCK_DATA"].rows if r["ID"] != "0"}


def _all_blocks(rbd) -> set[int]:
    return set(_pre_ldt_means(rbd))


def _set_rate(rbd, value: float) -> None:
    from raptor.api.rates import propagate_rates
    rbd.rates[0]["expr"] = str(value)
    propagate_rates(rbd)


def _select(v, *, hier=None, block=None):
    v._scene.clearSelection()
    if hier is not None:
        v._hier_items[hier].setSelected(True)
    if block is not None:
        v._block_items[block].setSelected(True)


def test_an_array_of_a_hierarchy_links_every_copy_and_undo_removes_them(qapp):
    v = _view()
    rbd = v._rbd_ref
    _select(v, hier=10)
    v.array_selection(9, "right")
    blocks = _all_blocks(rbd)
    assert len(blocks) == 10
    assert _linked_blocks(rbd) == blocks          # every copy is linked
    _set_rate(rbd, 72.0)
    assert set(_pre_ldt_means(rbd).values()) == {72.0}   # all ten follow
    _set_rate(rbd, 48.0)
    v._stack.undo()                               # the whole array
    assert _all_blocks(rbd) == {3}
    assert set(rbd.formulas) == {f"block:3:{KEY}"}
    v._stack.redo()
    assert _linked_blocks(rbd) == _all_blocks(rbd)
    assert len(_linked_blocks(rbd)) == 10


def test_the_copies_keep_their_links_through_save_and_load(qapp, tmp_path):
    from raptor.core.fileio.rbds import load_rbds, save_rbds
    v = _view()
    _select(v, hier=10)
    v.array_selection(3, "down")
    rbd = v.write_back_to_rbd(v._rbd_ref) or v._rbd_ref
    path = tmp_path / "copies.rbds"
    save_rbds(rbd, str(path))
    back = load_rbds(str(path))
    assert len(_linked_blocks(back)) == 4
    _set_rate(back, 12.5)
    assert set(_pre_ldt_means(back).values()) == {12.5}


def test_duplicate_and_copy_paste_link_the_copy(qapp):
    v = _view()
    rbd = v._rbd_ref
    v._set_level(10)
    _select(v, block=3)
    v.duplicate_selection()
    assert len(_linked_blocks(rbd)) == 2
    _select(v, block=3)
    v.copy_selection()
    v.paste(at_model=(400.0, 50.0))
    assert len(_linked_blocks(rbd)) == 3
    v._stack.undo()
    assert len(_linked_blocks(rbd)) == 2
    v._stack.undo()
    assert _linked_blocks(rbd) == {3}


def test_deleting_a_copy_drops_its_link_and_undo_restores_it(qapp):
    v = _view()
    rbd = v._rbd_ref
    v._set_level(10)
    _select(v, block=3)
    v.duplicate_selection()
    (copy,) = _linked_blocks(rbd) - {3}
    _select(v, block=copy)
    v.delete_selected()
    assert _linked_blocks(rbd) == {3}            # no orphan link
    v._stack.undo()
    assert _linked_blocks(rbd) == {3, copy}


def _clip_from(v) -> bytes:
    _select(v, hier=10)
    v.copy_selection()
    return cp.encode(v._paste_buffer, source_name="src",
                     model_token=v._model_token)


def _paste_clip(dst, data: bytes) -> int:
    """Paste `data` as a clip from another model (as the system clipboard
    would deliver it)."""
    payload = cp.decode(data)
    assert payload is not None
    adapted = cp.adapt_for_target(dst._rbd_ref, payload, same_model=False)
    return dst.paste(at_model=(400.0, 50.0), buffer=adapted.buffer)


def test_paste_into_a_model_without_the_rate_brings_the_rate(qapp):
    src = _view()
    data = _clip_from(src)
    dst = _view(linked=False)
    dst._rbd_ref.rates = []
    _paste_clip(dst, data)
    rbd = dst._rbd_ref
    assert [r["name"] for r in rbd.rates] == ["Inverter_response"]
    (copy,) = _linked_blocks(rbd)
    assert copy != 3
    _set_rate(rbd, 30.0)
    assert _pre_ldt_means(rbd)[copy] == 30.0
    assert _pre_ldt_means(rbd)[3] == 48.0         # never linked here
    dst._stack.undo()
    assert rbd.rates == [] and not rbd.formulas


def test_paste_into_a_model_with_the_rate_follows_the_targets_value(qapp):
    src = _view(48.0)
    data = _clip_from(src)
    dst = _view(60.0, linked=False)
    dst._rbd_ref.rates[0]["name"] = "inverter_RESPONSE"
    _paste_clip(dst, data)
    rbd = dst._rbd_ref
    assert len(rbd.rates) == 1                     # not added twice
    (key,) = rbd.formulas
    assert rbd.formulas[key]["rate"] == "inverter_RESPONSE"
    copy = int(key.split(":")[1])
    assert _pre_ldt_means(rbd)[copy] == 60.0


def test_the_clip_round_trips_links_and_rate_chains():
    rbd = load_rbd(str(GOLD / "SingleHierarchy" / "input.rbd"))
    rbd.rates = [{"name": "Base", "expr": "10", "value": 10.0},
                 {"name": "Derived", "expr": "@Base * 2", "value": 20.0},
                 {"name": "Unused", "expr": "1", "value": 1.0}]
    rbd.formulas = {"block:3:FParam1": {"expr": "@Derived + 1",
                                        "value": 21.0}}
    items = rate_links.buffer_items(rbd, [("block", {"ID": "3"})])
    kinds = sorted(k for k, _ in items)
    assert kinds == ["formula", "rate", "rate"]
    data = cp.encode([("block", {"ID": "3"}), *items])
    payload = cp.decode(data)
    assert payload is not None and len(payload.buffer) == 4
    target = load_rbd(str(GOLD / "SingleHierarchy" / "input.rbd"))
    new_row = {"ID": "20", "FParam1": "0"}
    out = rate_links.pasted(target, payload.buffer, {"block": {3: 20}},
                            {"block": [new_row]})
    assert out is not None
    assert sorted(r["name"] for r in out.rates) == ["Base", "Derived"]
    assert out.formulas == {"block:20:FParam1": {"expr": "@Derived + 1",
                                                 "value": 21.0}}
    assert float(new_row["FParam1"]) == 21.0
    assert any("added rate" in n for n in out.notes)
    assert json.loads(items[0][1]["record"])["value"] == 21.0


def test_api_duplicate_carries_the_links(tmp_path):
    from raptor.api.edit import duplicate_elements
    from raptor.api.workspace import Workspace
    rbd = load_rbd(str(GOLD / "SingleHierarchy" / "input.rbd"))
    rbd.rates = [{"name": "R", "expr": "5", "value": 5.0}]
    rbd.formulas = {"block:3:FParam1": {"rate": "R", "value": 5.0}}
    ws = Workspace(tmp_path)
    mid = ws.register_model(rbd, name="m")["model_id"]
    duplicate_elements(ws, mid, ["Hier:10"], copies=2)
    keys = sorted(ws.get(mid).rbd.formulas)
    assert len(keys) == 3


def test_a_link_to_a_rate_nobody_defines_is_named_not_carried():
    target = load_rbd(str(GOLD / "SingleHierarchy" / "input.rbd"))
    buffer = [("block", {"ID": "3"}),
              ("formula", {"key": "block:3:FParam1",
                           "record": json.dumps({"rate": "Gone",
                                                 "value": 2.0})})]
    out = rate_links.pasted(target, buffer, {"block": {3: 20}})
    assert out is not None and out.missing == ["Gone"]
    assert not out.formulas and not out.added
    assert "Gone" in out.notes[0]
