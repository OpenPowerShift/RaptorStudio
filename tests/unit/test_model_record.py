"""The model's tables hold the whole model: it is built again from them."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from raptor.api.model_record import (
    _PARAM_WORDS, CHOICES, DISTRIBUTIONS, HOME, KINDS, NODE_TYPES,
    PHASE_STATES, label_of, model_record)
from raptor.core.distributions import PARAM_INFO, dist_name
from raptor.core.fileio import rbds
from raptor.core.fileio.model_file import load_model_file

ROOT = Path(__file__).resolve().parents[2]
MODELS = sorted([*(ROOT / "new_docs" / "models").glob("*.rbd*"),
                 *(ROOT / "tests" / "golden").glob("*/*.rbd"),
                 *(ROOT / "tests" / "data").rglob("*.rbd*")])

_CODES = {dist_name(c): c for c in PARAM_INFO}
_FILE_KIND = {"B": "Block", "N": "Node", "E": "Event", "H": "Hier"}
_FILE_LIST = {"Block": "blocks", "Node": "nodes", "Event": "events",
              "Hierarchy": "hierarchies"}


def decode(field: str, value):
    """A table's value as the file's: the inverse of what the tables show."""
    if field in rbds._DIST_KEYS or field == "duration_dist":
        return _CODES.get(value, value)
    if field in rbds._BOOL_KEYS and value in ("Yes", "No"):
        return value == "Yes"
    if field in CHOICES:
        return {v: k for k, v in CHOICES[field].items()}.get(value, value)
    if field == "dep_num":
        return int(re.sub(r"^[BNEH]", "", str(value)))
    return value


def put(obj: dict, field: str, value) -> None:
    listed = re.fullmatch(r"(\w+)\[(\d)\]", field)
    if listed:
        values = obj.setdefault(listed[1], [0, 0, 0])
        values[int(listed[2])] = value
    elif re.fullmatch(r"legacy\.P ?\d+", field):
        words, _, factor = str(value).partition(" (stress ")
        state = {v: k for k, v in PHASE_STATES.items()}.get(words, words)
        obj.setdefault("legacy", {})[field[7:]] = (
            f"{state}: {float(factor[:-1].replace(',', '')):.3f}" if factor
            else state)
    elif field.startswith("legacy."):
        obj.setdefault("legacy", {})[field[7:]] = str(value)
    elif field.startswith("extra."):
        obj[field[6:]] = json.loads(value)
    elif isinstance(value, float) and field in rbds._BLOCK_MAP:
        # as text: the short field is rounded to the column's decimals
        obj.setdefault("legacy", {})[rbds._BLOCK_MAP[field]] = repr(value)
    else:
        obj[field] = decode(field, value)
        for dist, params, _words in DISTRIBUTIONS:
            if field == dist:       # a parameter that is not listed is 0
                obj.setdefault(params, [0, 0, 0])


def rows_of(record, key):
    table = record.table(f"model.{key}")
    return [dict(zip(table.headers, r)) for r in table.rows] if table else []


def rebuild(record) -> dict:
    """A model file made from the tables and nothing else."""
    doc: dict = {"format": "raptor-studio", "version": 5, "formulas": {},
                 "elements": {v: [] for v in _FILE_LIST.values()},
                 "defaults": {}, "tags": {}, "out_of_service": {},
                 "comments": []}
    for row in rows_of(record, "settings"):
        path, value = row["Field"], row["Value"]
        head, _, rest = path.partition(".")
        if head == "formulas":
            doc["formulas"][rest] = json.loads(value)
            continue
        value = {"Yes": True, "No": False}.get(value, value)
        if isinstance(value, str) and value[:1] in "[{":
            value = json.loads(value)
        if head == "system":
            put(doc.setdefault("system", {}), rest, value)
            continue
        at = doc
        *parents, last = path.split(".")
        for name in parents:
            at = at.setdefault(name, {})
        at[last] = value
    for row in rows_of(record, "defaults"):
        put(doc["defaults"].setdefault(_FILE_LIST[row["Kind"]], {"id": 0}),
            row["Field"], row["Value"])
    doc["defaults"].get("events", {}).pop("fail_params", None)
    sets: dict[str, list[dict]] = {}
    for row in rows_of(record, "inputs"):
        sets.setdefault(row["Input set"], []).append(row)
    levels = [{**r, "Level ref": r["Inside ref"], "Kind": "Hierarchy"}
              for r in rows_of(record, "levels")]
    for row in [*rows_of(record, "elements"), *levels]:
        kind = next(k for k, (c, _s) in KINDS.items() if c == row["Ref"][0])
        number = int(row["Ref"][1:])
        obj = {"id": number, "name": row["Name"], "x": row["x"], "y": row["y"],
               "parent": 0 if row["Level ref"] == HOME
               else int(row["Level ref"][1:])}
        if kind == "Node":
            obj["type"] = next(c for c, n in NODE_TYPES.items()
                               if n == row["Kind"])
        if kind == "Hierarchy":
            obj["in_id"], obj["out_id"] = (int(row["In node"][1:]),
                                           int(row["Out node"][1:]))
        for field in ("fail_stream", "repair_stream"):
            value = row.get(field.split("_")[0].replace("fail", "Failure")
                            .replace("repair", "Repair") + " stream", "")
            if value != "":
                obj[field] = value
        file_kind = "hier" if kind == "Hierarchy" else kind.lower()
        for item in sets.get(row["Input set"], []):
            if item["Field"] == "tags":
                doc["tags"][f"{file_kind}:{number}"] = item["Value"].split(", ")
                continue
            if item["Field"] == "out_of_service":
                doc["out_of_service"][f"{file_kind}:{number}"] = item["Value"]
                continue
            put(obj, item["Field"], item["Value"])
            source = item["Calculated from"]
            if source:
                column = column_of(KINDS[kind][1], item["Field"])
                doc["formulas"][f"{file_kind}:{number}:{column}"] = (
                    {"expr": source[2:]} if source.startswith("= ")
                    else {"rate": source[1:]})
        if kind == "Event":
            obj.pop("fail_params", None)        # an event has none
        doc["elements"][_FILE_LIST[kind]].append(obj)
    doc["links"] = []
    table = record.table("model.links")
    fields = {v: k for k, v in link_labels().items()}
    for row in rows_of(record, "links"):
        obj = {"id": int(row["Ref"][1:]),
               "parent": 0 if row["Level ref"] == HOME
               else int(row["Level ref"][1:])}
        for side in ("From", "To"):
            ref = row[f"{side} ref"]
            obj[side.lower()] = [_FILE_KIND[ref[0]], int(ref[1:])]
        for header in table.headers[7:]:
            if row[header] != "":
                put(obj, fields.get(header, f"legacy.{header}"), row[header])
        doc["links"].append(obj)
    for key, section in KEYED.items():
        doc[key] = [keyed(r, section) for r in rows_of(record, key)]
    for key in ("rates",):
        doc[key] = [{"name": r["Expression"][1:], "expr": r["Formula"],
                     "description": r["Description and source"],
                     **json.loads(r.get("Other") or "{}")}
                    for r in rows_of(record, key)]
    for row in rows_of(record, "notes"):
        if row["Where"] == "Comment":
            kind, number, name = json.loads(row["Field"])
            doc["comments"].append({"type": kind, "id": number, "name": name,
                                    "text": row["Text"]})
    drawn: dict[str, dict] = {}
    for row in rows_of(record, "drawing"):
        head, _, rest = row["Field"].partition(".")
        if head == "images":
            continue
        if re.fullmatch(r"[BNEH]\d+", head):
            drawn.setdefault(head, {})[rest] = str(row["Value"])
            continue
        value = json.loads(row["Value"])
        if not rest:
            doc[head] = value
        elif rest.isdigit() and head in ("annotations", "link_grips"):
            doc.setdefault(head, []).append(value)
        else:
            doc.setdefault(head, {})[rest] = value
    for (letter, _s), name in zip(KINDS.values(), _FILE_LIST.values()):
        for obj in doc["elements"][name]:
            cells = drawn.get(f"{letter}{obj['id']}")
            if cells:
                obj.setdefault("legacy", {}).update(cells)
    return doc


KEYED = {"spare_pools": "SPARE_POOL_DATA", "resources": "RESOURCE_DATA",
         "triggers": "TRIGGERS", "phases": "PHASES"}


def keyed(row: dict, section: str) -> dict:
    """A pool, resource, trigger or phase from its row."""
    obj = {"name": row["Name"]}
    if "Number" in row:
        obj["num"] = row["Number"]
    heads = {part: value for head, value in row.items()
             for part in re.sub(r" \([^()]*\)", "", head).split(" / ")
             if value != ""}
    fields = {k: c for k, c in rbds._MAPS[section].items()
              if k not in ("name", "num")}
    for field, column in fields.items():
        if isinstance(column, tuple):
            dist = "duration_dist" if section == "PHASES" else "dist"
            words = "Duration " if section == "PHASES" else ""
            names = PARAM_INFO[obj[dist]]["params"]
            for i, _c in enumerate(column):
                name = (f"parameter {i + 1}, not used" if i >= len(names) else
                        f"value {i + 1}" if obj[dist] == 16 else
                        _PARAM_WORDS.get(names[i], names[i].replace("_", " ")))
                label = f"{words}{name}"
                put(obj, f"{field}[{i}]",
                    heads.get(label[:1].upper() + label[1:], 0))
        elif label_of(field) in heads:
            put(obj, field, heads[label_of(field)])
    return obj


def column_of(section: str, field: str) -> str:
    name, _, index = field.partition("[")
    column = rbds._MAPS[section][name]
    return rbds.inspector_formula_field(
        column[int(index[:-1])] if index else column)


def link_labels() -> dict[str, str]:
    return {k: label_of(k) for k in rbds._LINK_MAP}


def plain(rbd) -> dict:
    """A model with its numbers as numbers, to compare two of them."""
    def number(value):
        try:
            return round(float(value), 9)
        except (TypeError, ValueError):
            return {"T": 1.0, "F": 0.0, "TRUE": 1.0, "FALSE": 0.0}.get(
                str(value).upper(), value)
    sections = {}
    for name, section in rbd.sections.items():
        if name == "COMMENTS":
            continue                # compared as a table below
        sections[name] = [{k: number(v) for k, v in r.items()
                           if k not in ("imageString", "NotUsed")}
                          for r in section.rows
                          if name in ("SYSTEM_DATA", *KEYED.values()) or rbds._row_id(r)]
    formulas = {k: {a: b for a, b in v.items() if a != "value"}
                for k, v in (rbd.formulas or {}).items()}
    return {"sections": sections, "formulas": formulas,
            "rates": [{k: v for k, v in r.items() if k != "value" and v != ""}
                      for r in rbd.rates],
            "tags": rbd.tags, "targets": rbd.targets,
            "currency": rbd.currency, "out_of_service": rbd.out_of_service,
            "experiment": rbds._emit_system(rbd)[1]}


def differences(got: list[dict], want: list[dict]) -> list[tuple]:
    """The first cells that differ, rather than two whole models."""
    if len(got) != len(want):
        return [("rows", len(got), len(want))]
    return [(w.get("ID"), k, g.get(k), w.get(k))
            for g, w in zip(got, want) for k in {**g, **w}
            if g.get(k) != w.get(k)][:5]


@pytest.mark.parametrize("path", MODELS, ids=lambda p: f"{p.parent.name}-{p.stem}")
def test_a_model_is_built_again_from_its_tables(path):
    # as the program saves it: an old .rbd file holds counts that loading works
    # out again
    rbd = rbds.parse_rbds(rbds.render_rbds(load_model_file(str(path))))
    record = model_record(rbd)
    made = rbds.parse_rbds(json.dumps(rebuild(record)))
    want, got = plain(rbd), plain(made)
    for name, rows in want["sections"].items():
        assert differences(got["sections"][name], rows) == [], name
    for name in want:
        assert got[name] == want[name], name
    again = model_record(made)
    assert {t.key: t.rows for t in again.tables} == {
        t.key: t.rows for t in record.tables}


def test_every_table_title_is_known_to_the_translations():
    from raptor.api.model_record import TABLE_TITLES
    seen = set()
    for path in MODELS[:60]:
        seen |= {t.title for t in model_record(load_model_file(str(path))).tables}
    assert len(seen) > 8 and seen <= set(TABLE_TITLES)
