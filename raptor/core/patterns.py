"""What the model remembers about the patterns placed in it (#759).

A pattern (*Fault isolation*, *Common cause*) is built from ordinary blocks,
nodes, hierarchies and links; the engine, the reports and a `.rbd` export know
nothing about it. This record only lets *Edit pattern…* show the answers again:

```json
"patterns": {
  "hier:12": {"kind": "fault_isolation", "answers": {"isolate": "4", ...},
              "members": [1, 2, 3], ...}
}
```

The key is the pattern's *anchor*: the hierarchy that holds it, or the one
block or hierarchy it added when it has no hierarchy of its own. When the
anchor is dissolved or deleted, the record goes with it (`prune`): the blocks
stay, and the pattern is forgotten.

`RbdFile.patterns` is `.rbds`-only; legacy `.rbd` has no place for it.
"""
from __future__ import annotations

import copy
import re
from typing import Any

FAULT_ISOLATION = "fault_isolation"
COMMON_CAUSE = "common_cause"
KINDS = (FAULT_ISOLATION, COMMON_CAUSE)

_ANCHOR = re.compile(r"^(block|hier):([1-9]\d*)$")
_SECTIONS = {"block": "BLOCK_DATA", "hier": "HIERARCHY_DATA"}


def parse_anchor(anchor: Any) -> tuple[str, int] | None:
    """`"hier:12"` -> `("hier", 12)`; None when it is not an anchor."""
    match = _ANCHOR.match(str(anchor or ""))
    return (match.group(1), int(match.group(2))) if match else None


def _id_list(value: Any) -> bool:
    return isinstance(value, list) and all(
        isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in value)


def clean(raw: Any) -> dict[str, dict]:
    """The records of a file, without the ones that cannot be read. A bad
    record costs *Edit pattern…*, never the model."""
    out: dict[str, dict] = {}
    for anchor, record in (raw.items() if isinstance(raw, dict) else ()):
        if (parse_anchor(anchor) and isinstance(record, dict)
                and record.get("kind") in KINDS
                and isinstance(record.get("answers"), dict)
                and _id_list(record.get("members"))):
            out[str(anchor)] = copy.deepcopy(record)
    return out


def _ids(rbd: Any, kind: str) -> set[int]:
    from raptor.core.fileio.typed import row_int
    section = rbd.sections.get(_SECTIONS[kind])
    return {row_int(r.get("ID"), 0) for r in (section.rows if section else ())}


def prune(rbd: Any) -> None:
    """Drop the records whose anchor is gone. Ids are used again, so a record
    left behind would attach itself to the next new hierarchy."""
    records = getattr(rbd, "patterns", None)
    if not records:
        return
    alive = {kind: _ids(rbd, kind) for kind in _SECTIONS}
    rbd.patterns = {
        anchor: record for anchor, record in records.items()
        if (ref := parse_anchor(anchor)) and ref[1] in alive[ref[0]]}


def bus_links(rbd: Any) -> dict[tuple[int, int], int]:
    """The links from the loads of each fault-isolation line to the one node
    they all feed, as `(load, that node)`, each with the line's last load.
    The drawing runs them along one row (`routing.bus_route`)."""
    from raptor.core.fileio.typed import row_int
    lines = [set(r["members"]) for r in (getattr(rbd, "patterns", None) or {}).values()
             if r["kind"] == FAULT_ISOLATION]
    section = rbd.sections.get("LINK_DATA") if lines else None
    links = [(str(r.get("FromType")).replace("RBD", ""), row_int(r.get("FromID"), 0),
              str(r.get("ToType")).replace("RBD", ""), row_int(r.get("ToID"), 0))
             for r in (section.rows if section else ())]
    out: dict[tuple[int, int], int] = {}
    for members in lines:
        loads = {t for a, s, b, t in links if a == "Block" and s in members and b == "Node"}
        feeds: dict[int, list[int]] = {}
        onward: dict[int, int] = {}
        for a, s, b, t in links:
            if a == "Node" and s in loads:
                onward[s] = onward.get(s, 0) + 1
                if b == "Node":
                    feeds.setdefault(t, []).append(s)
        hub = max(feeds, key=lambda k: len(feeds[k]), default=0)
        last = [s for s in feeds.get(hub, ()) if onward[s] == 1]
        if len(last) == 1 and len(feeds[hub]) > 1:
            out.update(((s, hub), last[0]) for s in feeds[hub])
    return out


def hubs(rbd: Any) -> set[int]:
    """The nodes that the loads of a fault-isolation line feed, for a layout."""
    return {hub for _load, hub in bus_links(rbd)} if rbd is not None else set()


def of_element(rbd: Any, kind: str, oid: int) -> str | None:
    """The anchor of the pattern that the element is, or is part of."""
    records = getattr(rbd, "patterns", None) or {}
    if f"{kind}:{oid}" in records:
        return f"{kind}:{oid}"
    for anchor, record in records.items():
        if kind == "block" and (oid in record["members"]
                                or oid in record.get("added", ())):
            return anchor
        if kind == "hier" and oid == record.get("isolation"):
            return anchor
    return None
