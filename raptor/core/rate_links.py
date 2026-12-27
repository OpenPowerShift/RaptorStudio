"""Links between a stored number and the rate (or expression) behind it.

`RbdFile.formulas` maps ``"block:3:FParam2"`` to ``{"rate": name, "value":
v}`` or ``{"expr": text, "value": v}``. Every rate change, and every load of
a .rbds file, writes the rate's value into the linked cell again. So an edit
that puts another number in the cell must drop the link, or the edit is lost
the next time the rates are applied (#630).
"""
from __future__ import annotations

import math
import re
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


# ----------------------------------------------------------- copy and paste
#: The copy-buffer kinds whose rows are elements a formula key can name.
_BUFFER_KINDS = ("block", "node", "event", "link")
_RATE_TOKEN = re.compile(r"@(\w+)")


def _record_rates(record: Any) -> set[str]:
    """The rate names a formula record (or a rate entry) refers to."""
    if not isinstance(record, dict):
        return set()
    names = set()
    if record.get("rate") is not None:
        names.add(str(record["rate"]))
    text = str(record.get("expr") or "").split("#", 1)[0]
    names.update(_RATE_TOKEN.findall(text))
    return names


def _find_rate(rates: Iterable[dict], name: str) -> dict | None:
    """The rate called `name`, ignoring case (as `api.rates.find_rate`)."""
    wanted = str(name).strip().lower()
    return next((r for r in rates
                 if str(r.get("name", "")).strip().lower() == wanted), None)


def buffer_items(rbd: Any, buffer: Iterable[tuple[str, dict]]
                 ) -> list[tuple[str, dict]]:
    """The rate links of the elements in a copy buffer, as buffer items.

    One ``("formula", {"key", "record"})`` item per link of a copied
    element, then one ``("rate", {"name", "rate"})`` item per rate those
    links use (and the rates those rates are defined from), so a paste into
    a model that lacks the rate can bring its definition. Values are JSON
    text: clipboard rows hold text only."""
    import json
    formulas = getattr(rbd, "formulas", None) or {}
    if not formulas:
        return []
    ids: dict[str, set[str]] = {kind: set() for kind in _BUFFER_KINDS}
    for kind, row in buffer:
        if kind in ids:
            ids[kind].add(str(row.get("ID")))
    out: list[tuple[str, dict]] = []
    wanted: set[str] = set()
    for key, record in formulas.items():
        parts = str(key).split(":", 2)
        if (len(parts) == 3 and parts[0] in ids and parts[1] in ids[parts[0]]
                and isinstance(record, dict)):
            out.append(("formula", {"key": str(key),
                                    "record": json.dumps(record)}))
            wanted |= _record_rates(record)
    rates = list(getattr(rbd, "rates", None) or [])
    done: set[str] = set()
    while wanted:
        name = wanted.pop()
        entry = _find_rate(rates, name)
        if entry is None or str(entry.get("name")).lower() in done:
            continue
        done.add(str(entry.get("name")).lower())
        out.append(("rate", {"name": str(entry.get("name")),
                             "rate": json.dumps(entry)}))
        wanted |= _record_rates(entry) - {str(entry.get("name"))}
    return out


def paste_id_maps(buffer: Iterable[tuple[str, dict]], plan: Any
                  ) -> dict[str, dict[int, int]]:
    """`plan.id_maps` with the copied links' old -> new ids added (the
    paste plan numbers them in buffer order but does not map them)."""
    from raptor.core.fileio.typed import row_int
    old = [row_int(row.get("ID"), 0) for kind, row in buffer
           if kind == "link"]
    new = [row_int(row.get("ID"), 0) for row in plan.link_rows]
    return {**plan.id_maps, "link": dict(zip(old, new))}


class PastedLinks:
    """What a paste does to the rate links: the model's `formulas` and
    `rates` once the copies are linked, the rates it `added` and the ones
    it could not find (`missing`)."""

    def __init__(self, formulas: dict, rates: list, added: list[str],
                 missing: list[str]) -> None:
        self.formulas = formulas
        self.rates = rates
        self.added = added
        self.missing = missing

    @property
    def notes(self) -> list[str]:
        out = []
        if self.added:
            out.append(f"added rate(s) {shown_names(self.added)} that the "
                       "copied fields use")
        if self.missing:
            out.append(f"rate(s) {shown_names(self.missing)} are not in this "
                       "model; the copied fields keep their numbers "
                       "without the link")
        return out


def shown_names(names: Iterable[str]) -> str:
    """Up to three names, sorted, for a message."""
    return ", ".join(sorted(names, key=str.casefold)[:3])


def _rename_tokens(text: str, names: dict[str, str]) -> str:
    code, sep, comment = text.partition("#")
    code = _RATE_TOKEN.sub(
        lambda m: "@" + names.get(m.group(1).lower(), m.group(1)), code)
    return code + sep + comment


class _TargetRates:
    """The target model's rates as a paste adds the ones it lacks."""

    def __init__(self, rates: list[dict], buffer: list[tuple[str, dict]]
                 ) -> None:
        import json
        self.rates = rates
        self.offered: dict[str, dict] = {}
        for kind, row in buffer:
            if kind != "rate":
                continue
            try:
                entry = json.loads(str(row.get("rate") or ""))
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("name"):
                self.offered.setdefault(str(entry["name"]).lower(), entry)
        #: the target's own spelling of each rate it has
        self.names = {str(r.get("name", "")).lower(): str(r.get("name", ""))
                      for r in rates}
        self.added: list[str] = []
        self.missing: set[str] = set()

    def have(self, name: str) -> bool:
        """Whether the target has rate `name`, adding it (and the rates it
        is defined from) from the buffer when it does not."""
        low = name.lower()
        if low in self.names:
            return True
        entry = self.offered.get(low)
        if entry is None:
            self.missing.add(name)
            return False
        self.names[low] = str(entry["name"])      # a cycle stops here
        if not all(self.have(n)
                   for n in _record_rates(entry) - {entry["name"]}):
            del self.names[low]
            return False
        self.rates.append(dict(entry))
        self.added.append(str(entry["name"]))
        return True

    def respelt(self, record: dict) -> dict:
        """`record` naming the rates as the target spells them."""
        record = dict(record)
        if record.get("rate") is not None:
            record["rate"] = self.names[str(record["rate"]).lower()]
        if record.get("expr") is not None:
            record["expr"] = _rename_tokens(str(record["expr"]), self.names)
        return record


def _copied_link(row: dict, id_maps: dict[str, dict[int, int]]
                 ) -> tuple[list[str], int, dict] | None:
    """`(key parts, new id, record)` of a buffer's formula item, or None
    when it is damaged or its element was not pasted."""
    import json
    parts = str(row.get("key") or "").split(":", 2)
    if len(parts) != 3:
        return None
    try:
        record = json.loads(str(row.get("record") or ""))
        new_id = id_maps.get(parts[0], {}).get(int(parts[1]))
    except (TypeError, ValueError):
        return None
    if new_id is None or not isinstance(record, dict):
        return None
    return parts, new_id, record


def pasted(rbd: Any, buffer: Iterable[tuple[str, dict]],
           id_maps: dict[str, dict[int, int]],
           new_rows: dict[str, list[dict]] | None = None
           ) -> PastedLinks | None:
    """The model's rate links once a buffer's links are on the copies.

    Each copied link is keyed to its copy's id (`id_maps`, old -> new per
    kind; see `paste_id_maps`). A rate the target does not have is added
    from the buffer's definition: the link is what makes the copy follow a
    rate sweep, and dropping it would turn the copy into a constant without
    a word, while adding a rate changes nothing else in the model. A rate
    the target already has (matched ignoring case) is the target's: the
    copy follows it, and its cell in `new_rows` (the copies' rows, not yet
    in the model) takes the target's value. A link whose rate is in neither
    is not carried (`missing`). None when the buffer has no links."""
    buffer = list(buffer)
    links = [row for kind, row in buffer if kind == "formula"]
    if not links:
        return None
    formulas = {k: dict(v) if isinstance(v, dict) else v
                for k, v in (getattr(rbd, "formulas", None) or {}).items()}
    target = _TargetRates(
        [dict(r) for r in (getattr(rbd, "rates", None) or [])], buffer)
    rows_by_id = {kind: {str(r.get("ID")): r for r in rows}
                  for kind, rows in (new_rows or {}).items()}
    carried = 0
    for row in links:
        found = _copied_link(row, id_maps)
        if found is None:
            continue
        parts, new_id, record = found
        if not all(target.have(n) for n in _record_rates(record)):
            continue
        record = target.respelt(record)
        formulas[f"{parts[0]}:{new_id}:{parts[2]}"] = record
        carried += 1
        copy_row = rows_by_id.get(parts[0], {}).get(str(new_id))
        column = formula_column(parts[2])
        if copy_row is not None and column in copy_row:
            _store_resolved(copy_row, column, record, target.rates)
    if not carried and not target.missing:
        return None
    return PastedLinks(formulas, target.rates, target.added,
                       sorted(target.missing))


def _store_resolved(row: dict, column: str, record: dict,
                    rates: list[dict]) -> None:
    """Write the value a link gives into a pasted copy's cell."""
    from raptor.core.expr_eval import ExpressionError, resolve
    text = (f"@{record['rate']}" if record.get("rate") is not None
            else record.get("expr"))
    if text is None:
        return
    try:
        value = resolve(str(text), rates)
    except (ExpressionError, TypeError, ValueError):
        return
    if _same_number(row.get(column), value):
        return
    from raptor.core.fileio.builder import store_numeric
    store_numeric(row, column, value)
    record["value"] = value
