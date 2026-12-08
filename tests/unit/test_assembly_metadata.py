"""Assemblies keep the metadata that lives outside the element rows."""
from __future__ import annotations

import json

from raptor.api import build
from raptor.api.library.assembly import assembly_from_buffer, insert_assembly
from raptor.core import tags as tag_model


def _model(name: str = "A"):
    return build.build_from_spec({
        "name": "M",
        "blocks": [{"name": name}],
        "nodes": [{"id": 1, "name": "s", "type": "start"},
                  {"id": 2, "name": "e", "type": "end"}],
        "links": [{"from": "s", "to": name}, {"from": name, "to": "e"}],
        "system": {"term_condition": 10, "num_runs": 1},
    }, auto_layout=False)


def test_an_assembly_carries_comment_tags_and_annotations():
    source = _model("Pump")
    row = next(r for r in source.sections["BLOCK_DATA"].rows
               if r.get("ID") != "0")
    buffer = [
        ("block", dict(row)),
        ("comment", {"ref": "block:1", "text": "first line~second line"}),
        ("tags", {"ref": "block:1", "tags": json.dumps(["rotating"])}),
        ("annotation", {"kind": "text", "id": 1, "parent": 0,
                        "x": 100.0, "y": 100.0, "w": 120.0, "h": 40.0,
                        "text": "note",
                        "anchor": {"target": "Pump", "ref": "Block:1",
                                   "location": "above", "gap": 12.0}}),
        ("annotation", {"kind": "text", "id": 2, "parent": 0,
                        "x": 120.0, "y": 120.0, "w": 120.0, "h": 40.0,
                        "text": "chain",
                        "anchor": {"target": "note", "ref": "Annotation:1",
                                   "location": "above", "gap": 12.0}}),
    ]
    part = assembly_from_buffer(buffer, name="Pump assembly")

    target = _model("Spare")
    # A target element with the same id must not lend its tags to the copy.
    tag_model.add_tag(target, "block:1", "unrelated-target-tag")
    result = insert_assembly(target, part)
    assert result["count"] == 1
    new_id = int(result["elements"]["block"][0])
    assert tag_model.tags_for(target, f"block:{new_id}") == ["rotating"]
    comments = target.sections["COMMENTS"].rows
    assert any(int(float(r["ID"])) == new_id
               and r["Comment"] == "first line~second line"
               for r in comments)
    note = next(a for a in target.annotations if a.get("text") == "note")
    assert note["anchor"]["ref"] == f"Block:{new_id}"
    chain = next(a for a in target.annotations if a.get("text") == "chain")
    assert chain["anchor"]["ref"] == f"Annotation:{note['id']}"
