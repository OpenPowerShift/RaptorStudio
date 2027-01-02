"""The `.rbds` JSON Schema, generated from the format's own field maps, and
the check every load runs against it.

`build_schema()` is a standard JSON Schema (draft 2020-12), shipped as
`docs/rbds.schema.json` for editors and other validators. `check_document`
validates with `jsonschema` and turns its errors into findings that name the
element and the field.

A finding is an **error** when the file cannot be read as written (a field
of the wrong type, an element without an id, an unknown distribution or
analysis name): the load stops with a message naming the element and the
field. It is a **warning** when a key is unknown: the reader keeps it and
writes it back, but nothing uses it, so a misspelt field would otherwise be
silently ignored. Keys starting with ``x_`` are an extension namespace and
never warned about.

An unknown analysis name is an error because the reader cannot keep it --
``run_experiment.normalise`` drops it and the system's analysis flag goes
off, which used to happen without a word and ran the model without the
analysis the file asked for (issue #73). Case and the friendly spellings
(``Capacity``, ``CapacityAnalysis``, ``weak_link``) are accepted.
"""
from __future__ import annotations

import difflib
import math
from dataclasses import dataclass
from typing import Any

from raptor.core.annotations import ANNO_LOCATIONS
from raptor.core.fileio import rbds
from raptor.core.run_experiment import analyses_problem

SCHEMA_ID = "urn:raptor-studio:rbds"
_EXTENSION = "^x_"


@dataclass(frozen=True)
class Finding:
    severity: str        # "error" | "warning"
    path: str            # e.g. 'elements.blocks[3] "Fan_A".pm_freq'
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"


class RbdsFormatError(ValueError):
    """A `.rbds` file that does not match the schema."""

    def __init__(self, findings: list[Finding]) -> None:
        self.findings = findings
        shown = "\n".join(f"  {f}" for f in findings[:12])
        more = f"\n  ... and {len(findings) - 12} more" if len(findings) > 12 else ""
        super().__init__(f"not a valid .rbds file ({len(findings)} problem(s)):\n{shown}{more}")


# ---------------------------------------------------------------------------
# schema
# ---------------------------------------------------------------------------

_BOOL = {"enum": [False, True, 0, 1]}     # 0/1 as Raptor 7 writes them
_LEGACY = {"type": "object", "description": "Raptor 7 columns with no friendly name, verbatim",
           "additionalProperties": {"type": ["string", "number"]}}


#: Fields with a fixed set of values. Raptor 7 reads any other sparing type
#: as none, so a misspelt one would otherwise switch sparing off silently.
_ENUMS: dict[str, list[Any]] = {
    "sparing_type": ["Infinite", "Custom", "Pooled", "None", "Resource", "ColdPool"],
    "dep_type": ["None", "RBDBlock", "RBDNode", "RBDEvent", "RBDHier"],
}
_RANGES: dict[str, tuple[int, int]] = {"type": (1, 5)}


def _field(key: str, column: str | tuple[str, ...]) -> dict[str, Any]:
    if key in _ENUMS:
        return {"enum": list(_ENUMS[key])}
    if key in _RANGES:
        low, high = _RANGES[key]
        return {"type": "integer", "minimum": low, "maximum": high}
    if isinstance(column, tuple):
        return {"type": "array", "items": {"type": "number"}, "maxItems": len(column)}
    if key in rbds._DIST_KEYS:
        return {"type": ["integer", "string"],
                "description": "distribution code, or its name"}
    if key in rbds._BOOL_KEYS:
        return dict(_BOOL)
    if key in rbds._STR_KEYS:
        return {"type": "string"}
    if key in rbds._INT_KEYS:
        return {"type": "integer"}
    return {"type": "number"}


def _object(fields: dict[str, Any], *, required: tuple[str, ...] = (),
            extra: dict[str, Any] | None = None) -> dict[str, Any]:
    props = {**fields, **(extra or {})}
    out: dict[str, Any] = {"type": "object", "properties": props,
                           "patternProperties": {_EXTENSION: {}},
                           "additionalProperties": False}
    if required:
        out["required"] = list(required)
    return out


def _element(section: str, *, with_id: bool) -> dict[str, Any]:
    fields = {k: _field(k, c) for k, c in rbds._MAPS[section].items()}
    extra: dict[str, Any] = {"legacy": _LEGACY}
    required: tuple[str, ...] = ()
    if section == "LINK_DATA":
        end = {"type": "array", "prefixItems": [
            {"enum": ["Block", "Node", "Event", "Hier",
                      "RBDBlock", "RBDNode", "RBDEvent", "RBDHier"]},
            {"type": "integer"}], "minItems": 2, "maxItems": 2}
        extra.update({"from": end, "to": end})
        required = ("id", "from", "to")
    elif with_id:
        required = ("id",)
    else:
        extra["at"] = {"type": "integer", "minimum": 0}
    return _object(fields, required=required, extra=extra)


def _aux(section: str) -> dict[str, Any]:
    fields = {k: _field(k, c) for k, c in rbds._MAPS[section].items()}
    # `key` and `id` are how files written before 0.9 named these rows.
    return _object(fields, extra={"legacy": _LEGACY, "key": {"type": "string"},
                                  "id": {"type": "integer"}})


def build_schema() -> dict[str, Any]:
    """The JSON Schema of the current `.rbds` format."""
    from raptor.core.run_experiment import from_system_row, normalise
    exp = normalise(from_system_row({}))

    def kind(v: Any) -> dict[str, Any]:
        if isinstance(v, bool):
            return {"type": "boolean"}
        if isinstance(v, int):
            return {"type": "integer"}
        if isinstance(v, float):
            return {"type": "number"}
        if isinstance(v, list):
            return {"type": "array"}
        if isinstance(v, dict):
            return {"type": "object"}
        return {"type": "string"}

    elements = {jkey: {"type": "array", "items": _element(rbds._SECTION_KEY[jkey], with_id=True)}
                for jkey in rbds._ELEMENT_KEYS}
    defaults = _object({jkey: _element(rbds._SECTION_KEY[jkey], with_id=False)
                        for jkey in rbds._ELEMENT_KEYS})
    system = _object({k: _field(k, c) for k, c in rbds._SYSTEM_FILE_MAP.items()},
                     extra={"legacy": _LEGACY,
                            "sys_streams": {"type": "array", "items": {"type": "integer"}}})
    annotation = {"type": "object", "additionalProperties": True, "properties": {
        "kind": {"enum": ["text", "rect", "ellipse", "arrow", "image"]}, "id": {"type": "integer"},
        "parent": {"type": "integer"}, "text": {"type": "string"},
        **{k: {"type": "number"} for k in ("x", "y", "w", "h", "x1", "y1", "x2", "y2", "z",
                                           "border_width", "font_size")},
        "border_colour": {"type": ["string", "null"]},
        "text_colour": {"type": ["string", "null"]},
        "fill_colour": {"type": ["string", "null"]},
        "font_family": {"type": "string"},
        # An image: `image` (and `raster`, the PNG of an SVG that has a
        # colour effect) are keys in the top-level `images`.
        "image": {"type": "string"},
        "raster": {"type": ["string", "null"]},
        "crop": {"type": "array", "minItems": 4, "maxItems": 4,
                 "items": {"type": "number", "minimum": 0, "maximum": 1}},
        **{k: {"type": "boolean"} for k in ("lock_aspect", "flip_h", "flip_v",
                                            "greyscale")},
        **{k: {"type": "number"} for k in ("rotation", "opacity", "brightness",
                                           "contrast", "transparent_tolerance")},
        "transparent_colour": {"type": ["string", "null"]},
        "font_bold": {"type": "boolean"},
        "font_italic": {"type": "boolean"},
        "line_style": {"enum": ["solid", "dash", "dot", "dash-dot",
                                "dash-dot-dot"]},
        # What keeps an annotation with its target. `location` replaced the
        # old `side`; `center` places it over the target and ignores `gap`.
        # A target can be an element or another annotation (`Annotation:7`).
        # Two-way link to the element COMMENT this note represents. `anchor`
        # is placement; `comment_of` is ownership/text sync.
        "comment_of": {
            "type": "object",
            "additionalProperties": False,
            "required": ["type", "id"],
            "properties": {
                "type": {"enum": ["block", "node", "event", "hier"]},
                "id": {"type": "integer"},
            },
        },
        "anchor": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "target": {"type": "string"},
                "ref": {"type": "string"},
                "location": {"enum": list(ANNO_LOCATIONS)},
                "gap": {"type": "number"},
                # Where the user dragged the note, as an offset from the
                # place its anchor computes (absent = never dragged).
                "dx": {"type": "number"},
                "dy": {"type": "number"},
                "from": {"type": "string"},
                "to": {"type": "string"},
                "from_ref": {"type": "string"},
                "to_ref": {"type": "string"},
            },
        },
    }}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SCHEMA_ID,
        "title": "RAPTOR Studio model (.rbds)",
        "description": "Generated from raptor/core/fileio/rbds.py; see docs/RBDS_FORMAT.md.",
        "type": "object",
        "required": ["format", "version"],
        "properties": {
            "format": {"const": rbds.FORMAT_ID},
            "version": {"type": "integer", "minimum": 1},
            "meta": {"type": "object", "additionalProperties": True,
                     "properties": {"generator": {"type": "string"},
                                    "file_name": {"type": "string"}}},
            "system": system,
            "experiment": _object({k: kind(v) for k, v in exp.items()}),
            "elements": _object(elements),
            **elements,                          # an early layout's top-level lists
            "links": {"type": "array", "items": _element("LINK_DATA", with_id=True)},
            "defaults": defaults,
            **{jkey: {"type": "array", "items": _aux(rbds._SECTION_KEY[jkey])}
               for jkey in ("spare_pools", "resources", "triggers", "phases")},
            "annotations": {"type": "array", "items": annotation},
            "images": {"type": "object",
                       "description": "Pictures the image annotations show, "
                                      "keyed by the SHA-256 of their bytes",
                       "additionalProperties": {
                           "type": "object", "additionalProperties": True,
                           "required": ["type", "data"],
                           "properties": {
                               "type": {"type": "string"},
                               "width": {"type": "number"},
                               "height": {"type": "number"},
                               "data": {"type": "string"}}}},
            "flow_directions": {"type": "object",
                                "additionalProperties": {"type": "string"}},
            "advisor": {"type": "object", "additionalProperties": False,
                        "description": "Advisor findings the model's owner "
                                       "dismissed, each with its reason",
                        "properties": {"ignored": {"type": "array", "items": {
                            "type": "object", "additionalProperties": False,
                            "required": ["rule"],
                            "properties": {
                                "rule": {"type": "string"},
                                "target": {"type": "string"},
                                "reason": {"type": "string"}}}}}},
            "debug": {
                "type": "object",
                "description": "Debugger breakpoints, logpoints, watch "
                               "expressions, groups, stop scope and the "
                               "global active switch (version 2).",
                "additionalProperties": False,
                "properties": {
                    "version": {"type": "integer", "minimum": 1},
                    "active": {"type": "boolean"},
                    "scope": {
                        "type": "object", "additionalProperties": False,
                        "properties": {
                            "mode": {"enum": ["all", "current",
                                              "subtree", "depth"]},
                            "depth": {"type": "integer", "minimum": 1},
                            "hier": {"type": "object",
                                     "additionalProperties": True}}},
                    "watch": {"type": "array", "items": {
                        "type": "string"}},
                    "groups": {"type": "array", "items": {
                        "type": "object", "additionalProperties": True,
                        "required": ["id"],
                        "properties": {
                            "id": {"type": "string", "minLength": 1},
                            "name": {"type": "string"},
                            "enabled": {"type": "boolean"},
                            "match": {"enum": ["all", "any"]},
                            "fire_on": {"enum": ["rising_edge", "level"]},
                            "timing": {"enum": ["entry", "instant"]},
                            "ignore_first": {"type": "integer",
                                             "minimum": 0},
                            "every_n": {"type": "integer", "minimum": 1},
                            "run_from": {"type": ["integer", "null"]},
                            "run_to": {"type": ["integer", "null"]}}}},
                    "breakpoints": {"type": "array", "items": {
                        "type": "object", "additionalProperties": False,
                        "properties": {
                            "id": {"type": "string", "minLength": 1},
                            "name": {"type": "string"},
                            "enabled": {"type": "boolean"},
                            "mode": {"enum": ["enters", "any_changes",
                                              "any_enters", "any_state",
                                              "all_state"]},
                            "state": {"type": "string"},
                            "states": {"type": "array", "items": {
                                "type": "string"}},
                            "ignore_first": {"type": "integer",
                                             "minimum": 0},
                            "source_mode": {"enum": ["simple", "advanced"]},
                            "action": {"enum": ["pause", "log", "log_pause"]},
                            "message": {"type": "string"},
                            "fire_on": {"enum": ["rising_edge", "level"]},
                            "timing": {"enum": ["entry", "instant"]},
                            "every_n": {"type": "integer", "minimum": 1},
                            "run_from": {"type": ["integer", "null"]},
                            "run_to": {"type": ["integer", "null"]},
                            "group": {"type": "string"},
                            "expression": {"type": "string"},
                            "log_parts": {"type": "array", "items": {
                                "type": "object",
                                "additionalProperties": True}},
                            "ast": {"type": "object",
                                    "additionalProperties": True},
                            "simple_state": {"type": "object",
                                             "additionalProperties": True},
                            "refs": {"type": "array", "items": {
                                "type": "object",
                                "additionalProperties": True}},
                            "targets": {"type": "array", "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "properties": {
                                    "kind": {"enum": ["block", "node",
                                                      "event", "hier",
                                                      "link", "resource",
                                                      "spare_pool", "phase"]},
                                    "id": {"type": "integer",
                                           "minimum": 0},
                                    "path": {"type": "string"},
                                    "name": {"type": "string"},
                                    "from": {"type": "object",
                                             "additionalProperties": True},
                                    "to": {"type": "object",
                                           "additionalProperties": True},
                                    "ordinal": {"type": "integer"},
                                    "fingerprint": {"type": "string"},
                                    "group_size": {"type": "integer"}}}}}}}}},
            "targets": {
                "type": "object",
                "description": "Result targets the owner set in the Charts "
                               "tab, as fractions 0..1. A visual cue and a "
                               "Story verdict; the model and run do not change.",
                "additionalProperties": False,
                "properties": {
                    "availability": {"type": "number", "exclusiveMinimum": 0,
                                     "maximum": 1},
                    "capacity": {"type": "number", "exclusiveMinimum": 0,
                                 "maximum": 1}}},
            "fixed_costs": {
                "type": "object",
                "description": "Costs paid each year whatever fails, as "
                               "amounts a year by name. For reporting: the "
                               "simulation and the Grand total leave them "
                               "out.",
                "additionalProperties": {"type": "number"}},
            "out_of_service": {
                "type": "object",
                "description": "Elements taken out of service for a what-if, "
                               "without changing their data: 'cut' (down for "
                               "the whole run) or 'linked' (never fails). Keys "
                               "are block:ID, event:ID or hier:ID",
                "propertyNames": {"pattern": "^(block|event|hier):[0-9]+$"},
                "additionalProperties": {"enum": ["cut", "linked"]}},
            "view": {"type": "object", "additionalProperties": False,
                     "properties": {
                         "link_routing": {"enum": ["straight", "angled",
                                                   "orthogonal"]},
                         "block_labels": {"enum": ["mean", "spread", "rate",
                                                   "off"]}}},
            "link_grips": {"type": "array", "items": {
                "type": "object",
                "required": ["link", "x", "y"],
                "additionalProperties": False,
                "properties": {
                    "id": {"type": "integer"},
                    "kind": {"type": "string"},
                    "parent": {"type": "integer"},
                    "link": {"type": "integer"},
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                    "active": {"type": "boolean"},
                    "handover": {"type": "boolean"},
                }}},
            "rates": {"type": "array", "items": {"type": "object", "required": ["name"],
                      "properties": {"name": {"type": "string"}, "expr": {"type": "string"},
                                     "value": {"type": "number"},
                                     "description": {"type": "string"}}}},
            "formulas": {"type": "object", "additionalProperties": {"type": "object"}},
            "patterns": {
                "type": "object",
                "description": "What each placed pattern was built from, keyed "
                               "by its hierarchy or block ('hier:38'). Only "
                               "Edit Pattern reads it, and a record it cannot "
                               "read is dropped, so its fields are not checked "
                               "here. docs/RBDS_FORMAT.md describes them.",
                "additionalProperties": {"type": "object"}},
            "tags": {
                "type": "object",
                "description": "Free-form labels for navigation, keyed by "
                               "element reference ('block:3', 'hier:7').",
                "additionalProperties": {
                    "type": "array", "items": {"type": "string"}}},
            "tag_info": {
                "type": "object",
                "description": "Optional colour and description per tag. A "
                               "tag without a colour takes one from its "
                               "name; an entry with no elements is an "
                               "empty tag kept on purpose.",
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "colour": {"type": "string"},
                        "description": {"type": "string"}}}},
            "display_unit": {"type": ["string", "null"]},
            "currency": {
                "type": "string", "minLength": 1, "maxLength": 8,
                "description": "Shown in front of money in the cost charts, "
                               "the Story and the report ($, €, AUD). "
                               "Absent means $; it never changes a cost."},
            "project_meta": {"type": ["object", "null"],
                             "additionalProperties": {"type": "string"}},
            "view_transform": {"type": ["object", "null"],
                               "additionalProperties": {"type": "number"}},
            "save_results": {
                "type": "boolean",
                "description": "Save the results on screen in this file. "
                               "Written only as true, and only when the "
                               "file holds no results yet."},
            "results": {
                "type": "object",
                "description": "Saved results: the same entries as an "
                               ".rbdz's results/ folder. A .json entry is "
                               "its JSON value, any other entry its text.",
                "additionalProperties": {
                    "type": ["string", "object", "array", "number",
                             "boolean", "null"]}},
            "versions": {
                "type": "object",
                "description": "Model versions kept inside this document "
                               "(raptor.core.fileio.rbds_versions). They "
                               "are history metadata, never part of the "
                               "model; the version reader validates them.",
                "additionalProperties": True},
            "comments": {"type": "array", "items": {"type": "object", "properties": {
                "type": {"type": "string"}, "id": {"type": ["string", "integer"]},
                "name": {"type": "string"}, "text": {"type": "string"}}}},
            "part_links": {
                "type": "object",
                "description": "The Part Library entries kept in this model "
                               "(assemblies and part types, under 'parts') "
                               "and which elements follow a part type "
                               "(raptor.api.library.links). Every model with "
                               "a saved assembly has it; it was reported as "
                               "an unknown key.",
                "additionalProperties": True},
            "part_libraries": {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
                "description": "The .rbdlib files this model has attached "
                               "(raptor.api.library.attachments), by absolute "
                               "path. The parts stay in the library files; "
                               "the model remembers which ones it uses so "
                               "reopening it restores them. A moved library "
                               "is shown as missing and can be located."},
        },
        "patternProperties": {_EXTENSION: {}},
        "additionalProperties": False,
    }


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

_VALIDATOR: Any = None


def _validator() -> Any:
    global _VALIDATOR
    if _VALIDATOR is None:
        from jsonschema import Draft202012Validator
        _VALIDATOR = Draft202012Validator(build_schema())
    return _VALIDATOR


def _show(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 40 else text[:37] + "..."


def _label(item: Any) -> str:
    if isinstance(item, dict):
        name = item.get("name") or item.get("key")
        if isinstance(name, str) and name:
            return f' "{name}"'
    return ""


def _path(doc: Any, parts: Any) -> str:
    """`elements.blocks[1] "Fuel_Day_Tank".pm_freq` for a jsonschema path."""
    out, node = "", doc
    for part in parts:
        if isinstance(part, int):
            node = node[part] if isinstance(node, list) and part < len(node) else None
            out += f"[{part}]{_label(node)}"
        else:
            node = node.get(part) if isinstance(node, dict) else None
            out += f".{part}" if out else str(part)
    return out


def _message(error: Any) -> str:
    kind, value, sub = error.validator, error.instance, error.schema
    if kind == "type":
        kinds = sub["type"] if isinstance(sub["type"], list) else [sub["type"]]
        words = {"integer": "a whole number", "array": "a list", "object": "an object",
                 "string": "a text", "number": "a number", "boolean": "true or false"}
        want = " or ".join(words.get(k, "a " + k) for k in kinds)
        return f"must be {want}; got {_show(value)}"
    if kind == "enum":
        return f"must be one of {', '.join(repr(e) for e in sub['enum'])}; got {_show(value)}"
    if kind == "const":
        return f"must be {sub['const']!r}; got {_show(value)}"
    if kind == "required":
        missing = error.validator_value[0] if len(error.validator_value) == 1 else None
        for key in error.validator_value:
            if key not in value:
                missing = key
                break
        return f"is missing `{missing}`"
    if kind in ("minimum", "maximum"):
        word = "at least" if kind == "minimum" else "at most"
        return f"must be {word} {error.validator_value}; got {_show(value)}"
    if kind in ("maxItems", "minItems"):
        word = "at most" if kind == "maxItems" else "at least"
        return f"has {len(value)} items; {word} {error.validator_value}"
    return error.message


#: Top-level keys that are not the model: saved results may hold a NaN (an
#: undefined statistic), and each kept version is checked when it is opened.
_NOT_MODEL = ("results", "save_results", "versions")

#: Top-level keys whose numbers become cells of the model's tables.
_CELL_KEYS = frozenset({*rbds._SECTION_KEY, "elements", "defaults", "system"})


def _readable(value: int | float, cell: bool) -> bool:
    try:
        return math.isfinite(value) or cell
    except OverflowError:                  # an integer no float can hold
        return False


def _non_finite_findings(doc: Any) -> list[Finding]:
    """An error for every NaN or infinity that no later check would report.
    JSON has neither, but Python's reader accepts the tokens `NaN` and
    `Infinity` and reads `1e999` as an infinity, and the schema's `number`
    admits all three.

    One in an element, table or system field is NOT refused here: it is read
    into its cell, as a `.rbd`'s is, and `input_rules` reports it as an error
    that stops a run, so the file still opens and can be put right. The rest
    (run settings, annotations, the view) has no cell to report, and an
    integer beyond any float cannot be held at all."""
    if not isinstance(doc, dict):
        return []
    out: list[Finding] = []
    stack: list[tuple[tuple, Any]] = [
        ((), {k: v for k, v in doc.items()
              if k not in _NOT_MODEL and not k.startswith(_EXTENSION.lstrip("^"))})]
    while stack:
        parts, node = stack.pop()
        items = node.items() if isinstance(node, dict) else enumerate(node)
        nested = []
        for key, value in items:
            if isinstance(value, (dict, list)):
                nested.append(((*parts, key), value))
            elif isinstance(value, (int, float)) and not _readable(
                    value, cell=str((*parts, key)[0]) in _CELL_KEYS):
                out.append(Finding("error", _path(doc, (*parts, key)),
                                   f"must be a finite number; got {_show(value)}"))
        stack.extend(reversed(nested))
    return out


def check_document(doc: Any) -> list[Finding]:  # noqa: C901
    """Every schema finding for a parsed `.rbds` document, plus the checks a
    schema cannot express: a distribution name that does not exist, and an
    analysis name no spelling of which names a real analysis.

    An `additionalProperties` failure is a warning per unknown key (the
    reader keeps and rewrites it, but nothing uses it), naming the nearest
    real field; everything else is an error."""
    out = _non_finite_findings(doc)
    if out:                 # the checks below compare and round the numbers
        return out
    for error in sorted(_validator().iter_errors(doc), key=lambda e: list(map(str, e.absolute_path))):
        where = _path(doc, error.absolute_path)
        if error.validator == "additionalProperties":
            known = list(error.schema.get("properties") or {})
            for key in error.instance:
                if key in known or key.startswith(_EXTENSION.lstrip("^")):
                    continue
                near = difflib.get_close_matches(key, known, n=1, cutoff=0.75)
                hint = f"; did you mean `{near[0]}`?" if near else ""
                out.append(Finding("warning", f"{where}.{key}" if where else key,
                                   f"unknown key, kept but not used{hint}"))
        else:
            out.append(Finding("error", where or "file", _message(error)))
    if any(f.severity == "error" for f in out):
        return out
    for path, obj in _element_objects(doc):
        for key in rbds._DIST_KEYS:
            value = obj.get(key)
            if isinstance(value, str):
                try:
                    rbds.dist_code(value)
                except ValueError as exc:
                    out.append(Finding("error", f"{path}.{key}", str(exc)))
    # The analysis list is the same shape of check: the schema can only say
    # "an array", but a spelling that names no analysis turns the analysis
    # OFF when the file is read (`run_experiment.normalise`), so accepting
    # it here would let the model run without it.
    out.extend(_analysis_findings(doc))
    out.extend(_experiment_findings(doc))
    return out


def _experiment_findings(doc: Any) -> list[Finding]:
    """Values `run_experiment.normalise` would quietly clamp or drop: a file
    asking for -3 trials ran one, and a termination type of "Bogus" ran
    as a time-limited run, with nothing said."""
    experiment = doc.get("experiment")
    if not isinstance(experiment, dict):
        return []
    out: list[Finding] = []
    trials = experiment.get("trials")
    if isinstance(trials, (int, float)) and not isinstance(trials, bool) \
            and not (math.isfinite(trials) and 1 <= trials <= 1_000_000):
        out.append(Finding("error", "experiment.trials",
                           f"must be a whole number from 1 to 1,000,000; "
                           f"got {trials!r}"))
    term = experiment.get("termination_type")
    if term is not None and str(term).strip() not in (
            "TimeSim", "FailSim", "CycleSim"):
        out.append(Finding("error", "experiment.termination_type",
                           "must be TimeSim, FailSim or CycleSim; "
                           f"got {term!r}"))
    for key in ("term_condition", "start_stats"):
        value = experiment.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) \
                and not (math.isfinite(value) and value >= 0):
            out.append(Finding("error", f"experiment.{key}",
                               f"must be 0 or more; got {value!r}"))
    return out


def _analysis_findings(doc: Any) -> list[Finding]:
    """An error for every analysis name no spelling of which is real."""
    experiment = doc.get("experiment")
    if not isinstance(experiment, dict):
        return []
    problem = analyses_problem(experiment.get("analyses"))
    if not problem:
        return []
    return [Finding("error", "experiment.analyses", problem)]


def _element_objects(doc: dict):
    elements = doc.get("elements") or {}
    for jkey in rbds._ELEMENT_KEYS:
        for i, obj in enumerate(elements.get(jkey) or doc.get(jkey) or []):
            if isinstance(obj, dict):
                yield f"elements.{jkey}[{i}]{_label(obj)}", obj
    for jkey in ("triggers", "phases"):
        for i, obj in enumerate(doc.get(jkey) or []):
            if isinstance(obj, dict):
                yield f"{jkey}[{i}]{_label(obj)}", obj
