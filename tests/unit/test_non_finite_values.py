"""NaN and the infinities are reported, never read as an empty cell (#729).

Every numeric field of every section, in both file formats: the file either
is refused at open or opens with a validation error, and either message names
the field (and, for an element, the element).
"""
from __future__ import annotations

import copy
import json

import pytest

from raptor.api.validate import issues
from raptor.core.fileio import rbds
from raptor.core.fileio.model_file import load_model_file
from raptor.core.fileio.rbd import render_rbd
from raptor.core.fileio.rbds_schema import RbdsFormatError
from raptor.core.input_rules import (
    _TEXT_COLUMNS, check_new_rows, new_violations, non_finite_violations)

DOC = {
    "format": rbds.FORMAT_ID, "version": rbds.VERSION,
    "elements": {
        "blocks": [{"id": 1, "name": "Nan", "x": 10.0, "y": 50.0}],
        "nodes": [{"id": 2, "name": "start", "type": 1, "x": 0.0, "y": 50.0},
                  {"id": 3, "name": "end", "type": 3, "x": 40.0, "y": 50.0}],
        "events": [{"id": 4, "name": "Inf", "x": 20.0, "y": 50.0}],
        "hierarchies": []},     # `_with_hierarchy` adds one
    "links": [{"id": 1, "from": ["Node", 2], "to": ["Block", 1]},
              {"id": 2, "from": ["Block", 1], "to": ["Event", 4]},
              {"id": 3, "from": ["Event", 4], "to": ["Node", 3]}],
    "spare_pools": [{"name": "Infinity"}], "resources": [{"name": "Crew"}],
    "triggers": [{"name": "Trig"}], "phases": [{"name": "Nan"}],
}
#: Raw JSON tokens Python's reader accepts, and the cell text of a `.rbd`.
TOKENS = ["NaN", "Infinity", "-Infinity", "1e999"]
WHERE = {"BLOCK_DATA": ("elements", "blocks"), "NODE_DATA": ("elements", "nodes"),
         "EVENT_DATA": ("elements", "events"), "LINK_DATA": ("links",),
         "SPARE_POOL_DATA": ("spare_pools",), "RESOURCE_DATA": ("resources",),
         "HIERARCHY_DATA": ("elements", "hierarchies"),
         "TRIGGERS": ("triggers",), "PHASES": ("phases",), "SYSTEM_DATA": ("system",)}
RBDS_FIELDS = [(section, key) for section in WHERE
               for key in rbds._MAPS[section] if key not in rbds._STR_KEYS]


def _with_hierarchy() -> dict:
    """`DOC` plus an unlinked hierarchy: not runnable, but a non-finite
    number is reported before any other rule is applied."""
    doc = copy.deepcopy(DOC)
    doc["elements"]["hierarchies"].append(
        {"id": 5, "name": "Inf", "x": 60.0, "y": 50.0})
    return doc


def _load(tmp_path, text: str, suffix: str):
    path = tmp_path / f"m{suffix}"
    path.write_text(text, encoding="utf-8")
    return load_model_file(path)


def _errors(rbd) -> list[str]:
    return [str(i) for i in issues(rbd) if i.severity == "error"]


def _base(tmp_path):
    return _load(tmp_path, json.dumps(DOC), ".rbds")


def test_names_that_read_as_numbers_are_not_flagged(tmp_path):
    """The base model is clean although its names are Nan, Inf and Infinity."""
    rbd = _base(tmp_path)
    assert _errors(rbd) == []
    assert non_finite_violations(rbd) == []


@pytest.mark.parametrize("token", TOKENS)
@pytest.mark.parametrize("section, key", RBDS_FIELDS,
                         ids=[f"{s}-{k}" for s, k in RBDS_FIELDS])
def test_every_rbds_field(tmp_path, section, key, token):
    doc = _with_hierarchy()
    doc["system"] = {}
    target = doc
    for step in WHERE[section]:
        target = target[step]
    row = target if section == "SYSTEM_DATA" else target[0]
    column = rbds._MAPS[section][key]
    many = isinstance(column, tuple)
    row[key] = ["@", 1.0, 1.0] if many else "@"
    text = json.dumps(doc).replace('"@"', token)
    try:
        rbd = _load(tmp_path, text, ".rbds")
    except RbdsFormatError as exc:
        assert f".{key}" in str(exc)
        return
    found = _errors(rbd)
    assert found and all("must be a finite number" in f for f in found)
    assert (column[0] if many else column) in found[0]
    if section == "BLOCK_DATA":
        assert "Block 1 'Nan'" in found[0]


def _rbd_cells():
    rbd = rbds.parse_rbds(json.dumps(_with_hierarchy()))
    return [(section, col) for section, sec in rbd.sections.items()
            if section != "COMMENTS" and any(r.get("ID") != "0" for r in sec.rows)
            for col in sec.columns if col not in _TEXT_COLUMNS]


@pytest.mark.parametrize("token", ["nan", "inf", "-inf", "1e999"])
@pytest.mark.parametrize("section, col", _rbd_cells(),
                         ids=[f"{s}-{c}" for s, c in _rbd_cells()])
def test_every_rbd_cell(tmp_path, section, col, token):
    rbd = rbds.parse_rbds(json.dumps(_with_hierarchy()))
    row = next(r for r in rbd.sections[section].rows if r.get("ID") != "0")
    row[col] = token
    if col in ("P 001", "P001"):          # written only on a phased row
        row["Phases" if section == "NODE_DATA" else "Phasing"] = "1"
        row[col] = token if section == "NODE_DATA" else f"A: {token}"
    found = _errors(_load(tmp_path, render_rbd(rbd), ".rbd"))
    assert any(f"{col} " in f and "must be a finite number" in f for f in found), found


@pytest.mark.parametrize("token", ["NaN", "1e999"])
@pytest.mark.parametrize("path", [
    ("experiment", "term_condition"), ("experiment", "recording", "ao_interval"),
    ("experiment", "stop_when", "within"), ("view_transform", "scale"),
    ("targets", "availability")])
def test_a_number_outside_the_tables_is_refused_at_open(tmp_path, path, token):
    doc = copy.deepcopy(DOC)
    node = doc
    for step in path[:-1]:
        node = node.setdefault(step, {})
    node[path[-1]] = "@"
    with pytest.raises(RbdsFormatError, match=path[-1] + ": must be a finite number"):
        _load(tmp_path, json.dumps(doc).replace('"@"', token), ".rbds")


def test_an_integer_beyond_any_float_is_refused_at_open(tmp_path):
    doc = copy.deepcopy(DOC)
    doc["elements"]["blocks"][0]["x"] = 10 ** 400
    with pytest.raises(RbdsFormatError, match=r'blocks\[0\] "Nan"\.x'):
        _load(tmp_path, json.dumps(doc), ".rbds")


def test_saved_results_and_extensions_may_hold_a_nan(tmp_path):
    doc = {**DOC, "results": {"a.json": [1.0]}, "x_mine": ["@"]}
    text = json.dumps(doc).replace("[1.0]", "[NaN]").replace('"@"', "NaN")
    assert _errors(_load(tmp_path, text, ".rbds")) == []


def test_points_and_phase_cells_are_checked_inside_the_text(tmp_path):
    rbd = _base(tmp_path)
    row = next(r for r in rbd.sections["BLOCK_DATA"].rows if r.get("ID") == "1")
    row.update({"FEmp": "1.0 nan 3.0", "P 001": "A: inf"})
    assert {v.rule for v in non_finite_violations(rbd)} == {
        "value.number.FEmp", "value.number.P 001"}


def test_an_unsaved_run_setting_is_reported(tmp_path):
    rbd = _base(tmp_path)
    rbd.experiment["recording"]["cost_interval"] = float("nan")
    assert any("recording.cost_interval" in e for e in _errors(rbd))


def test_the_edit_gates_refuse_a_new_non_finite_value(tmp_path):
    before = _base(tmp_path)
    after = copy.deepcopy(before)
    row = next(r for r in after.sections["LINK_DATA"].rows if r.get("ID") == "1")
    row["AProb"] = "nan"
    assert [v.rule for v in new_violations(before, after)] == ["value.number.AProb"]
    block = dict(before.sections["BLOCK_DATA"].rows[-1], ID="9", pmCost="inf")
    assert "value.number.pmCost" in {
        v.rule for v in check_new_rows(before, "BLOCK_DATA", [block])}
