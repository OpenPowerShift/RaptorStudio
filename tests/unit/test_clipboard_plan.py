"""Copy and paste as file-row plans -- no Qt."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from raptor.core.fileio.rbd import load_rbd
from raptor.core.fileio.typed import hier_from_row
from raptor.core.edit.clipboard_plan import count_elements, plan_copy, plan_paste

GOLD = Path(__file__).resolve().parents[1] / "golden"


def _model(name):
    rbd = load_rbd(str(GOLD / name / "input.rbd"))
    hiers = {}
    for r in rbd.sections.get("HIERARCHY_DATA", type("S", (), {"rows": []})).rows:
        try:
            h = hier_from_row(r)
        except (ValueError, KeyError):
            continue
        if h.id:
            hiers[h.id] = h
    return rbd, hiers


def _ids(rbd, section):
    return {int(float(r["ID"])) for r in rbd.sections[section].rows}


def _live(rbd, hiers):
    return {"block": _ids(rbd, "BLOCK_DATA"), "node": _ids(rbd, "NODE_DATA"),
            "event": _ids(rbd, "EVENT_DATA"), "hier": set(hiers)}


def test_modules_need_no_qt():
    code = ("import sys, raptor.core.edit.clipboard_plan;"
            "sys.exit(any(m.startswith('PySide') for m in sys.modules))")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def test_only_links_wholly_inside_the_copy_travel():
    rbd, hiers = _model("TwoBlockRedundancy")
    blocks = sorted(_ids(rbd, "BLOCK_DATA") - {0})
    one = plan_copy(rbd, hiers, blocks=blocks[:1], nodes=[], events=[],
                    sel_hiers=[], parent=0)
    assert not [k for k, _ in one if k == "link"]     # boundary links stay
    assert count_elements(one) == 1
    both = plan_copy(rbd, hiers, blocks=blocks, nodes=[], events=[],
                     sel_hiers=[], parent=0)
    assert count_elements(both) == len(blocks)


def test_a_hierarchy_copy_takes_its_markers_and_its_contents():
    rbd, hiers = _model("NestedHierarchyCost")
    outer = next(i for i, h in hiers.items() if not h.parent_id)
    buf = plan_copy(rbd, hiers, blocks=[], nodes=[], events=[],
                    sel_hiers=[outer], parent=0)
    kinds = [k for k, _ in buf]
    assert "hier" in kinds and "node" in kinds and "block" in kinds
    node_ids = {int(float(r["ID"])) for k, r in buf if k == "node"}
    assert {hiers[outer].in_id, hiers[outer].out_id} <= node_ids


def test_planning_a_copy_or_paste_leaves_the_file_alone():
    rbd, hiers = _model("ComplexModel")
    before = {n: [dict(r) for r in s.rows] for n, s in rbd.sections.items()}
    buf = plan_copy(rbd, hiers, blocks=sorted(_ids(rbd, "BLOCK_DATA") - {0}),
                    nodes=[], events=[], sel_hiers=list(hiers), parent=0)
    plan_paste(rbd, buf, _live(rbd, hiers), dx=1.0, dy=2.0, parent=0)
    assert before == {n: [dict(r) for r in s.rows]
                      for n, s in rbd.sections.items()}


def test_pasted_ids_are_fresh_and_positions_move_by_the_delta():
    rbd, hiers = _model("TwoBlockRedundancy")
    blocks = sorted(_ids(rbd, "BLOCK_DATA") - {0})
    buf = plan_copy(rbd, hiers, blocks=blocks, nodes=[], events=[],
                    sel_hiers=[], parent=0)
    plan = plan_paste(rbd, buf, _live(rbd, hiers), dx=10.0, dy=-5.0, parent=0)
    new = [int(r["ID"]) for r in plan.new_rows["block"]]
    assert len(new) == len(blocks) and not set(new) & _ids(rbd, "BLOCK_DATA")
    src = {int(float(r["ID"])): r for r in rbd.sections["BLOCK_DATA"].rows}
    for (_k, old), nr in zip([b for b in buf if b[0] == "block"],
                             plan.new_rows["block"]):
        assert float(nr["xPos"]) == float(old["xPos"]) + 10.0
        assert float(nr["yPos"]) == float(old["yPos"]) - 5.0
    assert src


def test_pasted_links_join_the_pasted_elements_at_the_pasted_level():
    rbd, hiers = _model("TwoBlockRedundancy")
    ids = sorted(_ids(rbd, "BLOCK_DATA") - {0})
    nodes = [n for n in _ids(rbd, "NODE_DATA") if n]
    buf = plan_copy(rbd, hiers, blocks=ids, nodes=nodes, events=[],
                    sel_hiers=[], parent=0)
    plan = plan_paste(rbd, buf, _live(rbd, hiers), dx=0.0, dy=0.0, parent=7)
    new_blocks = {int(r["ID"]) for r in plan.new_rows["block"]}
    new_nodes = {int(r["ID"]) for r in plan.new_rows["node"]}
    assert plan.link_rows
    for r in plan.link_rows:
        assert r["pID"] == "7"
        for side in ("From", "To"):
            pool = {"Block": new_blocks, "Node": new_nodes}[r[side + "Type"]]
            assert int(r[side + "ID"]) in pool
    lids = [int(r["ID"]) for r in plan.link_rows]
    assert len(lids) == len(set(lids))
    assert not set(lids) & _ids(rbd, "LINK_DATA")


def test_a_copy_includes_hierarchies_nested_in_it_and_their_links():
    from raptor.core.edit.clipboard_plan import subtree_hiers
    rbd, hiers = _model("NestedHierarchyCost")
    outer = next(i for i, h in hiers.items() if not h.parent_id)
    inner = {i for i, h in hiers.items() if h.parent_id == outer}
    assert inner
    assert subtree_hiers(rbd, [outer]) == {outer} | inner
    buf = plan_copy(rbd, hiers, blocks=[], nodes=[], events=[],
                    sel_hiers=[outer], parent=0)
    assert {int(float(r["ID"])) for k, r in buf if k == "hier"} == \
        {outer} | inner


def _nested_model():
    """Start -> Outer -> End; inside Outer: In -> Inner -> B -> Out;
    inside Inner: In -> A -> Out. Links to Inner are "Hier" links."""
    from raptor.api.build import build_from_spec
    part = {"fail_dist": 4, "fail_params": [1000], "repair_dist": "None",
            "repair_params": [1.0]}
    rbd = build_from_spec({
        "name": "Nested",
        "blocks": [{"name": "A", "parent": 11, **part},
                   {"name": "B", "parent": 10, **part}],
        "nodes": [{"id": 1, "name": "start", "type": "start"},
                  {"id": 2, "name": "end", "type": "end"},
                  {"id": 3, "name": "O_In", "type": "in", "parent": 10},
                  {"id": 4, "name": "O_Out", "type": "out", "parent": 10},
                  {"id": 5, "name": "I_In", "type": "in", "parent": 11},
                  {"id": 6, "name": "I_Out", "type": "out", "parent": 11}],
        "hierarchies": [{"id": 10, "name": "Outer", "in_id": 3, "out_id": 4},
                        {"id": 11, "name": "Inner", "in_id": 5, "out_id": 6,
                         "parent": 10}],
        "links": [{"from": "start", "to": "Outer"},
                  {"from": "Outer", "to": "end"},
                  {"from": "O_In", "to": "Inner"},
                  {"from": "Inner", "to": "B"},
                  {"from": "B", "to": "O_Out"},
                  {"from": "I_In", "to": "A"},
                  {"from": "A", "to": "I_Out"}]})
    hiers = {int(r["ID"]): hier_from_row(r)
             for r in rbd.sections["HIERARCHY_DATA"].rows}
    return rbd, hiers


def test_links_to_nested_hierarchy_ovals_are_copied_and_follow_the_copy():
    """The links into and out of a hierarchy nested in the copied one
    (FromType/ToType "Hier") are internal to the copy. They were dropped,
    so a pasted copy, or an inserted assembly, had an inner oval with
    nothing connected to it and an Out marker with no input."""
    rbd, hiers = _nested_model()
    hier_links = {r["ID"] for r in rbd.sections["LINK_DATA"].rows
                  if (r.get("FromType") == "Hier" and r["FromID"] == "11")
                  or (r.get("ToType") == "Hier" and r["ToID"] == "11")}
    assert len(hier_links) == 2
    buf = plan_copy(rbd, hiers, blocks=[], nodes=[], events=[],
                    sel_hiers=[10], parent=0)
    copied = [r for k, r in buf if k == "link"]
    assert hier_links <= {r["ID"] for r in copied}
    # links to Outer itself are outside the copy
    assert not [r for r in copied if "10" in (r["FromID"], r["ToID"])
                and "Hier" in (r["FromType"], r["ToType"])]
    plan = plan_paste(rbd, buf, _live(rbd, hiers), dx=0, dy=0, parent=0)
    new_inner = plan.id_maps["hier"][11]
    ends = [(r["FromType"], r["FromID"], r["ToType"], r["ToID"])
            for r in plan.link_rows]
    assert sum(1 for e in ends if ("Hier", str(new_inner)) in
               ((e[0], e[1]), (e[2], e[3]))) == 2


def test_a_pasted_hierarchy_is_reparented_and_points_at_its_new_markers():
    rbd, hiers = _model("NestedHierarchyCost")
    outer = next(i for i, h in hiers.items() if not h.parent_id)
    buf = plan_copy(rbd, hiers, blocks=[], nodes=[], events=[],
                    sel_hiers=[outer], parent=0)
    plan = plan_paste(rbd, buf, _live(rbd, hiers), dx=0, dy=0, parent=5,
                      parent_level=3)
    new_h = {int(r["ID"]): r for r in plan.new_rows["hier"]}
    assert not set(new_h) & set(hiers)
    new_nodes = {int(r["ID"]) for r in plan.new_rows["node"]}
    top = next(r for r in new_h.values() if r["Parent"] == "5")
    assert top["level"] == "4"
    assert int(top["in"]) in new_nodes and int(top["out"]) in new_nodes
    nested = [r for r in new_h.values() if r is not top]
    assert nested and all(int(r["Parent"]) in new_h for r in nested)
    assert all(int(r["level"]) > 4 for r in nested)
    # nothing still hangs under an ORIGINAL hierarchy
    for r in plan.new_rows["block"]:
        assert int(r["ParentId"]) in new_h
    for r in plan.new_rows["node"]:
        assert int(r["parent"]) in new_h


def test_loose_elements_belong_to_the_level_pasted_into():
    rbd, hiers = _model("NestedHierarchyCost")
    blocks = sorted(_ids(rbd, "BLOCK_DATA") - {0})[:1]
    buf = plan_copy(rbd, hiers, blocks=blocks, nodes=[], events=[],
                    sel_hiers=[], parent=0)
    plan = plan_paste(rbd, buf, _live(rbd, hiers), dx=0, dy=0, parent=26)
    assert {r["ParentId"] for r in plan.new_rows["block"]} == {"26"}


def test_a_link_from_a_selected_oval_to_a_selected_block_is_copied():
    """Inner and B selected together inside Outer: the link Inner -> B is
    internal to the selection (the cone holds every selected hierarchy)."""
    rbd, hiers = _nested_model()
    # the GUI files a link on its level (pID); the spec builder leaves 0
    for r in rbd.sections["LINK_DATA"].rows:
        if r["FromType"] == "Hier" and r["FromID"] == "11":
            r["pID"] = "10"
    b = next(int(r["ID"]) for r in rbd.sections["BLOCK_DATA"].rows
             if r.get("blockName") == "B")
    buf = plan_copy(rbd, hiers, blocks=[b], nodes=[], events=[],
                    sel_hiers=[11], parent=10)
    assert any(r["FromType"] == "Hier" and r["FromID"] == "11"
               and r["ToType"] == "Block" and r["ToID"] == str(b)
               for k, r in buf if k == "link")
