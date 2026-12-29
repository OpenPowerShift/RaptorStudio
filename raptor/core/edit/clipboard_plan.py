"""Copy and paste of model elements as file rows, with no Qt.

A copy is a snapshot of rows -- the selected elements, everything inside a
selected hierarchy's subtree, and the links wholly inside the copied
cluster. A paste re-inserts them with fresh ids, remapping ParentId, marker
and link references so the copy is self-contained. `DiagramView` supplies
the selection and the anchor, and pushes the result as undoable commands.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Any
from raptor.core.fileio.typed import row_int

#: buffer entries are (kind, row): kind is block/node/event/hier/link
#: (annotations are added by the view: they are canvas state, not rows)
Buffer = list[tuple[str, dict]]

_KIND_SECTIONS = (("Block", "BLOCK_DATA", "ParentId"),
                  ("Event", "EVENT_DATA", "ParentId"),
                  ("Node", "NODE_DATA", "parent"))


def _int(value: Any) -> int:
    """DELEGATED to `core.fileio.typed.row_int` (review E-12).

    -1 for unreadable: these become lookup keys, so a garbage id must not
    collide with a real one.
    """
    return row_int(value, -1)


def _rows(rbd: Any, section: str) -> list[dict]:
    sec = rbd.sections.get(section)
    return sec.rows if sec else []


def _chain_test(rbd: Any, targets: set[int]):
    """`pid -> does the hierarchy chain starting at pid reach a target`."""
    hier_parent = {_int(r.get("ID", 0)): _int(r.get("Parent", 0))
                   for r in _rows(rbd, "HIERARCHY_DATA")}

    def chain_contains(pid: int) -> bool:
        seen: set[int] = set()
        while pid and pid not in seen:
            if pid in targets:
                return True
            seen.add(pid)
            pid = hier_parent.get(pid, 0)
        return False
    return chain_contains


def subtree_hiers(rbd: Any, sel_h: list[int]) -> set[int]:
    """The selected hierarchies and every hierarchy nested in them, at any
    depth."""
    cone = set(sel_h)
    hier_parent = {_int(r.get("ID", 0)): _int(r.get("Parent", 0))
                   for r in _rows(rbd, "HIERARCHY_DATA")}
    changed = True
    while changed:
        changed = False
        for hid, par in hier_parent.items():
            if hid and hid not in cone and par in cone:
                cone.add(hid)
                changed = True
    return cone


def _subtree_members(rbd: Any, hiers: Mapping[int, Any],
                     sel_h: list[int]) -> dict[str, set[int]]:
    """Every block, node and event whose ancestor chain lands inside a
    selected hierarchy, plus the selected hierarchies' own In/Out markers."""
    members: dict[str, set[int]] = {"Block": set(), "Node": set(),
                                    "Event": set()}
    for hid in sel_h:
        h = hiers.get(hid)
        if h is not None:
            members["Node"].update((h.in_id, h.out_id))
    chain_contains = _chain_test(rbd, set(sel_h))
    changed = True
    while changed:
        changed = False
        for kind, sec_name, pcol in _KIND_SECTIONS:
            for r in _rows(rbd, sec_name):
                oid = _int(r.get("ID"))
                if oid == 0 or oid in members[kind]:
                    continue
                if chain_contains(_int(r.get(pcol, 0))):
                    members[kind].add(oid)
                    changed = True
    return members


def _rows_of(rbd: Any, section: str, ids: Collection[int]) -> list[dict]:
    return [dict(r) for r in _rows(rbd, section) if _int(r.get("ID")) in ids]


def _internal_links(rbd: Any, moved: dict[str, set[int]],
                    allowed_pids: set[str]) -> list[dict]:
    out = []
    for row in _rows(rbd, "LINK_DATA"):
        if str(_int(row.get("pID"))) not in allowed_pids:
            continue
        f_in = (row.get("FromType") in moved
                and _int(row.get("FromID")) in moved[row["FromType"]])
        t_in = (row.get("ToType") in moved
                and _int(row.get("ToID")) in moved[row["ToType"]])
        if f_in and t_in:
            out.append(dict(row))
    return out


def plan_copy(rbd: Any, hiers: Mapping[int, Any], *, blocks: list[int],
              nodes: list[int], events: list[int], sel_hiers: list[int],
              parent: int) -> Buffer:
    """The paste buffer for the selection made at level `parent`.

    A selected hierarchy drags its markers, everything in its subtree and
    all links internal to that cone; for a hierarchy copy "internal" means
    both endpoints inside the subtree at ANY level, not just the visible
    one."""
    sub = _subtree_members(rbd, hiers, sel_hiers)
    all_b = set(blocks) | sub["Block"]
    all_n = set(nodes) | sub["Node"]
    all_e = set(events) | sub["Event"]
    buffer: Buffer = (
        [("block", r) for r in _rows_of(rbd, "BLOCK_DATA", all_b)]
        + [("node", r) for r in _rows_of(rbd, "NODE_DATA", all_n)]
        + [("event", r) for r in _rows_of(rbd, "EVENT_DATA", all_e)])
    cone = subtree_hiers(rbd, sel_hiers)
    if sel_hiers:
        buffer += [("hier", dict(r)) for r in _rows(rbd, "HIERARCHY_DATA")
                   if _int(r.get("ID")) in cone]
    allowed = {str(parent)} | {str(h) for h in cone}
    # A link may end on a hierarchy oval (the "Hier" form Raptor 7 uses
    # for a link into or out of a hierarchy): one inside the copied cone,
    # including a selected oval beside the copied blocks (the cone holds
    # every selected hierarchy), is internal too. Without
    # "Hier" here a gauge copied with Power and Comms inside it lost every
    # link to those two ovals, and its Out marker was left with no input.
    moved = {"Block": all_b, "Node": all_n, "Event": all_e,
             "Hier": set(cone)}
    buffer += [("link", r) for r in _internal_links(rbd, moved, allowed)]
    return buffer


#: Buffer kinds that are not elements: links, annotations and the tags
#: that travel with a copy (`raptor.core.tags.BUFFER_KINDS`).
_NOT_ELEMENTS = frozenset({"link", "annotation", "tags", "taginfo",
                           "comment", "formula", "rate"})


def count_elements(buffer: Buffer) -> int:
    """What copy reports: everything but links (and annotations)."""
    return sum(1 for k, _ in buffer if k not in _NOT_ELEMENTS)


def placed_elements(buffer: Buffer) -> list[tuple[str, dict]]:
    """The elements that a paste puts on the level it is made at. What a
    copied hierarchy holds is left out: it goes to that hierarchy's own
    level, where its coordinates belong."""
    inside = {_int(r.get("ID")) for k, r in buffer if k == "hier"}
    parent = {"block": "ParentId", "node": "parent", "event": "ParentId",
              "hier": "Parent"}
    return [(k, r) for k, r in buffer if k not in _NOT_ELEMENTS
            and _int(r.get(parent[k])) not in inside]


@dataclass
class PastePlan:
    new_rows: dict[str, list[dict]] = field(default_factory=lambda: {
        "block": [], "node": [], "event": [], "hier": []})
    link_rows: list[dict] = field(default_factory=list)
    #: old id -> new id of everything copied, per kind (block/node/event/hier)
    id_maps: dict[str, dict[int, int]] = field(default_factory=dict)


def _used_ids(rbd: Any, live: Mapping[str, Collection[int]]
              ) -> tuple[dict[str, set[int]], set[int]]:
    """Per-kind ids in use (live elements and file rows), and link ids.
    The sets grow as ids are allocated: two pasted copies must not receive
    the same fresh id."""
    used: dict[str, set[int]] = {}
    for kind, section in (("block", "BLOCK_DATA"), ("node", "NODE_DATA"),
                          ("event", "EVENT_DATA"), ("hier", "HIERARCHY_DATA")):
        used[kind] = set(live[kind]) | {_int(r.get("ID"))
                                        for r in _rows(rbd, section)}
    return used, {_int(r.get("ID")) for r in _rows(rbd, "LINK_DATA")}


def _fresh(used: set[int]) -> int:
    nid = 1
    while nid in used:
        nid += 1
    used.add(nid)
    return nid


def _shifted(row: dict, new_id: int, dx: float, dy: float) -> dict:
    nr = dict(row)
    nr["ID"] = str(new_id)
    nr["xPos"] = f"{float(row.get('xPos', 0)) + dx:.6f}"
    nr["yPos"] = f"{float(row.get('yPos', 0)) + dy:.6f}"
    return nr


def _remap_parent(nr: dict, hier_id_map: dict[int, int],
                  level: int) -> None:
    """A copied element's ParentId/parent follows its hierarchy's new id if
    that hierarchy was copied too; otherwise it was a loose selection from
    the source level and now belongs to the level pasted into."""
    for parent_column in ("ParentId", "parent"):
        if parent_column in nr:
            p_old = _int(nr.get(parent_column, 0))
            nr[parent_column] = str(hier_id_map.get(p_old, level))
            break


def _remap_links(buffer: Buffer, id_maps: dict[str, dict[int, int]],
                 link_ids: set[int], parent: int,
                 hier_id_map: dict[int, int]) -> list[dict]:
    ref_kind = {"Block": "block", "Node": "node", "Event": "event"}
    used = set(link_ids)
    next_num = max(used) + 1 if used else 1
    out = []
    for kind, row in buffer:
        if kind != "link":
            continue
        nr = dict(row)
        while next_num in used:
            next_num += 1
        nr["ID"] = str(next_num)
        used.add(next_num)
        next_num += 1
        for side in ("From", "To"):
            old = _int(row.get(side + "ID"))
            if row.get(side + "Type", "") == "Hier":
                # a link that ends on a copied hierarchy oval follows it
                nr[side + "ID"] = str(id_maps.get("hier", {}).get(old, old))
                continue
            k = ref_kind.get(row.get(side + "Type", ""))
            if k:
                nr[side + "ID"] = str(id_maps.get(k, {}).get(old, old))
        # a link inside a copied hierarchy stays inside its copy
        nr["pID"] = str(hier_id_map.get(_int(row.get("pID")), parent))
        out.append(nr)
    return out


def _hier_levels(elements: list[tuple[str, dict]],
                 parent_level: int | None) -> dict[int, int]:
    """New `level` of each copied hierarchy: pasted under a level of depth
    d, the copy's top hierarchy is d+1 and its nested ones keep their depth
    relative to it."""
    rows = {_int(r.get("ID")): r for k, r in elements if k == "hier"}
    base = (parent_level + 1) if parent_level is not None else 1
    out = {}
    for hid, row in rows.items():
        root = row
        while _int(root.get("Parent")) in rows:
            root = rows[_int(root.get("Parent"))]
        out[hid] = base + _int(row.get("level")) - _int(root.get("level"))
    return out


def plan_paste(rbd: Any, buffer: Buffer, live: Mapping[str, Collection[int]],
               *, dx: float, dy: float, parent: int,
               parent_level: int | None = None) -> PastePlan:
    """Fresh-id rows for pasting `buffer` at level `parent` (whose own depth
    is `parent_level`, None at the top), moved by the model-space delta
    (dx, dy). `live` maps block/node/event/hier to the ids of the live
    elements."""
    used, link_ids = _used_ids(rbd, live)
    elements = [(k, r) for k, r in buffer if k not in _NOT_ELEMENTS]
    plan = PastePlan()
    # Fresh ids for copied hierarchies first: children's ParentId and the
    # markers' parent must map to the new hierarchy id.
    hier_id_map: dict[int, int] = {}
    used_all = (set(live["block"]) | set(live["node"]) | set(live["event"])
                | set(live["hier"]))
    for kind, row in elements:
        if kind == "hier":
            nh = max(used_all | set(hier_id_map.values())) + 1
            hier_id_map[_int(row.get("ID"))] = nh
            hier_id_map[nh] = nh        # reserve
    id_maps: dict[str, dict[int, int]] = {}
    for kind, row in elements:
        if kind == "hier":
            plan.new_rows["hier"].append(
                _shifted(row, hier_id_map[_int(row.get("ID"))], dx, dy))
            continue
        new_id = _fresh(used[kind])
        nr = _shifted(row, new_id, dx, dy)
        _remap_parent(nr, hier_id_map, parent)
        id_maps.setdefault(kind, {})[_int(row.get("ID"))] = new_id
        plan.new_rows[kind].append(nr)
    plan.id_maps = {**id_maps, "hier": {
        _int(r.get("ID")): hier_id_map[_int(r.get("ID"))]
        for k, r in elements if k == "hier"}}
    plan.link_rows = _remap_links(buffer, plan.id_maps, link_ids, parent,
                                  hier_id_map)
    # Hierarchy rows point at their markers via in/out: remap to the fresh
    # marker ids. The copy's top hierarchy goes under the level pasted into;
    # a nested one stays under its own copied parent.
    node_map = id_maps.get("node", {})
    levels = _hier_levels(elements, parent_level)
    for old_row, nr in zip((r for k, r in elements if k == "hier"),
                           plan.new_rows["hier"]):
        for col in ("in", "out"):
            try:
                old_mk = int(float(nr.get(col, 0)))
                nr[col] = str(node_map.get(old_mk, old_mk))
            except (TypeError, ValueError):
                pass
        nr["Parent"] = str(hier_id_map.get(_int(old_row.get("Parent")),
                                           parent))
        nr["level"] = str(levels[_int(old_row.get("ID"))])
    return plan


#: A dependency's `DepType` -> the kind of element whose id DepNum holds.
#: DepNum 0 is independent, -1 follows the element's own node and -2 the whole
#: system; only a positive DepNum names another element. A dependency on a
#: hierarchy holds its Out *node's* id, as Raptor 7 stores it.
_DEP_KIND = {"RBDBlock": "block", "RBDNode": "node", "RBDEvent": "event",
             "RBDHier": "node"}
_DEP_COLUMNS = {"block": ("DepNum", "DepType"), "node": ("depNum", "depType"),
                "event": ("depNum", "depType")}


def remap_dependencies(plan: PastePlan, *, keep_external: bool) -> int:
    """`remap_dependency_rows` for a paste."""
    return remap_dependency_rows(plan.new_rows, plan.id_maps,
                                 keep_external=keep_external)


def remap_dependency_rows(rows: dict[str, list[dict]],
                          id_maps: dict[str, dict[int, int]],
                          *, keep_external: bool) -> int:
    """Point each copied element's dependency at the copy of what it
    depended on, when that was copied too. A dependency on something that
    was not copied is kept when `keep_external` (a paste into the model it
    came from: the original is still there) and otherwise dropped to
    independent. Own-node (-1) and whole-system (-2) need no remapping.
    Returns how many dependencies were dropped."""
    dropped = 0
    for kind, (num_col, type_col) in _DEP_COLUMNS.items():
        for row in rows.get(kind, []):
            num = _int(row.get(num_col, 0))
            if num <= 0:
                continue
            target = _DEP_KIND.get(str(row.get(type_col, "")))
            new = id_maps.get(target or "", {}).get(num)
            if new is not None:
                row[num_col] = str(new)
            elif not keep_external:
                row[num_col], row[type_col] = "0", "None"
                dropped += 1
    return dropped


# -- duplicate and data-only paste (WP-1.5) --------------------------------

#: BLOCK_DATA columns each data group owns (the column names are the file's:
#: a name that is not a column of the model silently copies nothing, so
#: `tests/unit/test_paste_special.py` checks every one against a real model).  Failure and repair are the two
#: applied by default; the others let a user copy a whole sparing or PM
#: policy without touching the block's identity or placement.
DATA_GROUPS: dict[str, tuple[str, ...]] = {
    "Failure": ("FDist", "#FParam", "FStream",
                "FParam1", "FParam2", "FParam3"),
    "Repair": ("RDist", "#RParam", "RStream",
               "RParam1", "RParam2", "RParam3"),
    "Logistics delays": ("Pre-LDTDist", "Param1#1", "Param2#1", "Param3#1",
                         "Post-LDTDist", "Param1#2", "Param2#2", "Param3#2"),
    "Spares": ("SparePoolName", "SpType", "RSO", "Stock", "NewSp",
               "ArriveEvery", "ESO", "EmerTime", "SLO", "Level", "Quan",
               "SLOTime"),
    "Repair crews": ("NumRes", "#Res1Rep", "#Res1pmRep", "Resource1Name"),
    "PM": ("usesPM", "PMFreq", "PMSpare", "PMRefresh", "PMMisDefer",
           "PMFailReset", "PMReqDefer", "PMStaggerTime", "pmTriggered",
           "pmTrig", "Dist", "Param1#3", "Param2#3", "Param3#3"),
    "Costs": ("initial", "Running", "standby", "idle", "repHold",
              "repPerTime", "repFixed", "donePerTime", "doneFixed",
              "pmHoldCost", "pmCost", "pmFixedCost", "perSpare",
              "emerShipping", "addDone"),
}

_NAME_LIMIT = 20


def _name_series(base: str) -> tuple[str, Any] | None:
    """(stem, iterator of suffixes) for a name ending in digits or in a
    letter set apart from the rest (`Pump_A`, `Pump-A`, `Pump A`). Any other
    last letter is part of the name: an abbreviation (`UPS`, `NaS`) or a
    unit (`SolarP_500W`)."""
    import re
    match = re.match(r"^(.*?)(\d+)$", base)
    if match:
        stem, digits = match.group(1), match.group(2)
        width = len(digits)
        return stem, (f"{n:0{width}d}" for n in range(
            int(digits) + 1, int(digits) + 10000))
    match = re.match(r"^(.*[_\- ])([A-Z])$", base)
    if match:
        stem, letter = match.group(1), match.group(2)
        return stem, (chr(code) for code in
                      range(ord(letter) + 1, ord("Z") + 1))
    return None


def next_free_name(existing: Collection[str], base: str,
                   limit: int = _NAME_LIMIT) -> str:
    """`Pump_A` -> the next unused `Pump_B`; `Pump_9` -> `Pump_10`; a base
    with no suffix gets `_2`, `_3`, ...  The result is at most `limit`
    characters, trimming the stem rather than the suffix."""
    used = {str(name) for name in existing}
    base = str(base)[:limit]

    def candidate(stem: str, suffix: str) -> str:
        room = max(1, limit - len(suffix))
        return (stem[:room] + suffix)[:limit]

    series = _name_series(base)
    if series is not None:
        stem, suffixes = series
        for suffix in suffixes:
            name = candidate(stem, suffix)
            if name not in used:
                return name
    for n in range(2, 10000):
        name = candidate(base, f"_{n}")
        if name not in used:
            return name
    return candidate(base, "_2")


def plan_paste_data(src_row: dict, dst_rows: Collection[dict],
                    groups: Collection[str]) -> list[dict]:
    """The changes that copy one block's chosen data groups onto others.

    Returns `[{row, id, column, old, new}]`; the caller applies the same
    list as one undo step.  Name, position, id, parent, links and
    dependency are never in a group, so they cannot be overwritten.
    """
    columns = [column for group in groups
               for column in DATA_GROUPS.get(group, ())]
    changes: list[dict] = []
    for row in dst_rows:
        if row is src_row:
            continue
        for column in columns:
            if column not in src_row or column not in row:
                continue
            old, new = row.get(column), src_row.get(column)
            if old != new:
                changes.append({"row": row, "id": row.get("ID", ""),
                                "column": column, "old": old, "new": new})
    return changes


def remap_annotation_refs(entry: dict, id_maps: dict[str, dict[int, int]],  # noqa: C901
                          *, parent: int | None = None,
                          renamed: dict[str, str] | None = None,
                          annotation_ids: dict[int, int] | None = None,
                          drop_unmapped: bool = False) -> dict:
    """A copy of an annotation with its anchor refs pointed at new ids.

    Mediums: ``Block:3`` / ``Node:4`` / ``Event:5`` / ``Hier:6`` ids, the
    separate arrow ``from``/``to`` ends, and ``comment_of``. A bare name
    is not numbered; `renamed` maps a copied element's old name to the
    new name an assembly insert gave it.
    """
    out = dict(entry)
    maps = {str(kind).lower(): mapping
            for kind, mapping in (id_maps or {}).items()}
    names = renamed or {}

    def one(value: Any) -> Any:
        text = str(value or "")
        head, sep, ident = text.partition(":")
        if not sep:
            return names.get(text, text)
        if head.strip().lower() == "annotation":
            try:
                new = (annotation_ids or {}).get(int(ident))
            except (TypeError, ValueError):
                new = None
            if new is None:
                return None if drop_unmapped else text
            return f"{head}:{new}"
        mapping = maps.get(head.lower(), {})
        try:
            new = mapping.get(int(ident))
        except (TypeError, ValueError):
            new = None
        if new is None:
            return None if drop_unmapped else text
        return f"{head}:{new}"

    anchor = out.get("anchor")
    if isinstance(anchor, dict):
        anchor = dict(anchor)
        for key in ("ref", "target", "from", "to", "from_ref", "to_ref"):
            if anchor.get(key) is not None:
                mapped = one(anchor[key])
                if mapped is None:
                    anchor.pop(key, None)
                else:
                    anchor[key] = mapped
        if any(anchor.get(k) is not None
               for k in ("ref", "target", "from", "to")):
            out["anchor"] = anchor
        else:
            out.pop("anchor", None)
    link = out.get("comment_of")
    if isinstance(link, dict):
        link = dict(link)
        mapping = maps.get(str(link.get("type", "")).lower(), {})
        try:
            new = mapping.get(int(link.get("id", 0)))
        except (TypeError, ValueError):
            new = None
        if new is None and drop_unmapped:
            out.pop("comment_of", None)
        else:
            link["id"] = new if new is not None else link.get("id")
            out["comment_of"] = link
    if parent is not None:
        old = int(out.get("parent", 0) or 0)
        out["parent"] = (id_maps or {}).get("hier", {}).get(old, parent)
    return out
