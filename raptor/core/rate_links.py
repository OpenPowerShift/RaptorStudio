"""Links between a stored number and the rate (or expression) behind it.

`RbdFile.formulas` maps ``"block:3:FParam2"`` to ``{"rate": name, "value":
v}`` or ``{"expr": text, "value": v}``. Every rate change, and every load of
a .rbds file, writes the rate's value into the linked cell again. So an edit
that puts another number in the cell must drop the link, or the edit is lost
the next time the rates are applied (#630).
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

from raptor.core.fileio.rbds import formula_column

#: A formula key's kind -> the section its element lives in.
KIND_SECTION = {"block": "BLOCK_DATA", "node": "NODE_DATA",
                "event": "EVENT_DATA", "link": "LINK_DATA",
                "system": "SYSTEM_DATA"}

#: A distribution's code column -> the parameter columns it gives meaning to.
_DIST_PARAMS = {
    "FDist": ("FParam1", "FParam2", "FParam3"),
    "RDist": ("RParam1", "RParam2", "RParam3"),
    "Pre-LDTDist": ("Param1#1", "Param2#1", "Param3#1"),
    "Post-LDTDist": ("Param1#2", "Param2#2", "Param3#2"),
    "Dist": ("Param1#3", "Param2#3", "Param3#3"),
}


def link_cells(rbd: Any, keys: Iterable[str] | None = None
               ) -> dict[str, tuple[dict, str]]:
    """``{key: (row, column)}`` for the formula `keys` (default: all) whose
    cell exists."""
    wanted: dict[str, dict[str, list[tuple[str, str]]]] = {}
    for key in (getattr(rbd, "formulas", None) or {}) if keys is None else keys:
        parts = str(key).split(":", 2)
        if len(parts) == 3 and parts[0] in KIND_SECTION:
            wanted.setdefault(parts[0], {}).setdefault(parts[1], []).append(
                (key, formula_column(parts[2])))
    out: dict[str, tuple[dict, str]] = {}
    for kind, by_id in wanted.items():
        section = rbd.sections.get(KIND_SECTION[kind])
        for row in section.rows if section is not None else ():
            ident = next(iter(by_id)) if kind == "system" else str(row.get("ID"))
            for key, column in by_id.pop(ident, ()):
                if column in row:
                    out[key] = (row, column)
            if not by_id:
                break
    return out


def keys_of(rbd: Any, oid: Any) -> list[str]:
    """The formula keys of the elements (of any kind) with this id."""
    ident = str(oid)
    return [key for key in (getattr(rbd, "formulas", None) or {})
            if str(key).split(":", 2)[1:2] == [ident]]


def _same_number(a: Any, b: Any) -> bool:
    """Equal to the six decimals a cell keeps."""
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-6)
    except (TypeError, ValueError):
        return str(a) == str(b)


def is_stale(record: Any, before: Any, after: Any) -> bool:
    """Whether a cell edited from `before` to `after` no longer holds what
    its link `record` gives. A link just recorded with its own value stays."""
    if before == after or _same_number(before, after):
        return False
    return not (isinstance(record, dict) and "value" in record
                and _same_number(record["value"], after))


def keys_broken_by_cells(rbd: Any, cells: Iterable[dict]) -> list[str]:
    """The links that a list of cell changes (``{row, column, old, new}``)
    breaks: the cell's own number changes, or its distribution does, which
    gives the parameter another meaning."""
    changed = {(id(c["row"]), c["column"]): c for c in cells}
    if not changed:
        return []
    redefined = {(row_id, param) for row_id, column in changed
                 for param in _DIST_PARAMS.get(column, ())}
    formulas = getattr(rbd, "formulas", None) or {}
    out = []
    for key, (row, column) in link_cells(rbd).items():
        cell = (id(row), column)
        change = changed.get(cell)
        if cell in redefined or (change is not None and is_stale(
                formulas[key], change["old"], change["new"])):
            out.append(key)
    return out


def drop_links(rbd: Any, keys: Iterable[str]) -> None:
    formulas = getattr(rbd, "formulas", None)
    for key in list(keys):
        if formulas:
            formulas.pop(key, None)


def prune_missing(rbd: Any) -> None:
    """Drop the links of elements that are gone: the next new element takes
    the lowest free id, and would take over the deleted one's rates."""
    formulas = getattr(rbd, "formulas", None)
    if not formulas:
        return
    alive = {kind: {str(row.get("ID")) for row in rbd.sections[section].rows}
             for kind, section in KIND_SECTION.items()
             if kind != "system" and section in rbd.sections}
    drop_links(rbd, [key for key in formulas
                     if (parts := str(key).split(":", 2))[0] in alive
                     and len(parts) == 3 and parts[1] not in alive[parts[0]]])
