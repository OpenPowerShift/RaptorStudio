"""Planning the row changes for hierarchy operations, with no Qt.

`DiagramView` used to work these out inline while also pushing undo
commands and redrawing. Here they are plain functions of the file rows and
a hierarchy's ids, returning a description of WHAT must change; the view
turns that into an undoable command.
"""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any
from raptor.core.fileio.typed import row_int

def _int(value: Any) -> int:
    """Row cells are text; anything unreadable is -1 (no element has it).

    DELEGATED to `core.fileio.typed.row_int` (review E-12), which
    consolidates five copies of this coercion. The -1 sentinel is kept
    deliberately: these become lookup keys, so a garbage id must not
    collide with a real one.
    """
    return row_int(value, -1)


@dataclass
class DissolvePlan:
    """What deleting one hierarchy oval changes in the file.

    Children are promoted to the enclosing level, the oval and its In/Out
    markers go, links inside the subtree are re-parented, links that
    touched the markers are cut, and links that entered or left the oval
    are rewired to whatever the markers fed / were fed by."""
    hier_row: dict | None
    marker_rows: list[dict]
    #: (link row, its index in LINK_DATA) -- the actual row objects
    removed_links: list[tuple[dict, int]] = field(default_factory=list)
    #: (section, element id, old parent cell, new parent id)
    parent_rewrites: list[tuple[str, int, str, int]] = field(
        default_factory=list)
    #: (link id, old pID, new pID)
    link_pid_rewrites: list[tuple[int, int, int]] = field(
        default_factory=list)
    #: (link id, old field values, new field values)
    rewired_links: list[tuple[int, dict, dict]] = field(default_factory=list)
    n_outside_in: int = 0
    n_outside_out: int = 0


def _parent_rewrites(rbd: Any, hid: int, marker_ids: tuple[int, int],
                     target: int) -> list:
    """Every DIRECT child of the oval moves to `target`.

    A nested hierarchy stays where it is, with its own markers and
    contents: deleting the outer oval must not flatten it. The marker-id
    skip is section-aware: blocks, nodes and hierarchies carry independent
    id namespaces, so a marker id may only skip NODE_DATA rows."""
    out = []
    for sec_name, pcol in (("BLOCK_DATA", "ParentId"),
                           ("EVENT_DATA", "ParentId"),
                           ("NODE_DATA", "parent"),
                           ("HIERARCHY_DATA", "Parent")):
        sec = rbd.sections.get(sec_name)
        for row in (sec.rows if sec else []):
            oid = _int(row.get("ID"))
            if oid in (0, hid):
                continue
            if sec_name == "NODE_DATA" and oid in marker_ids:
                continue
            pid = _int(row.get(pcol, 0))
            if pid == hid:
                out.append((sec_name, oid, row.get(pcol, "0"), target))
    return out


def _touches_marker(row: dict, marker_ids: tuple[int, int]) -> bool:
    return any(_int(row.get(s + "ID")) in marker_ids
               and row.get(s + "Type") == "Node" for s in ("From", "To"))


def _boundary_feeds(link_section: Any, hier: Any):
    """What the In marker fed, and what fed the Out marker: the reconnect
    targets for rewiring boundary links. Each is (type, id) or None."""
    in_feed = out_source = None
    for row in link_section.rows:
        if _int(row.get("FromID")) == hier.in_id and \
                row.get("FromType") == "Node":
            in_feed = (row.get("ToType", ""), _int(row.get("ToID")))
        if _int(row.get("ToID")) == hier.out_id and \
                row.get("ToType") == "Node":
            out_source = (row.get("FromType", ""), _int(row.get("FromID")))
    return in_feed, out_source


def _rewire_boundary(plan: DissolvePlan, r: dict, hid: int, in_feed,
                     out_source, target: int) -> bool:
    """Rewire a link that enters or leaves the oval to what the markers
    fed / were fed by. True when it did (the link then needs nothing else)."""
    lid = _int(r.get("ID"))
    if r.get("ToType") == "Hier" and _int(r.get("ToID")) == hid \
            and in_feed is not None and in_feed[0]:
        # X -> Hier becomes X -> (whatever the In marker fed)
        plan.rewired_links.append((lid, {
            "ToType": r.get("ToType", ""), "ToID": r.get("ToID", "")}, {
            "ToType": in_feed[0], "ToID": str(in_feed[1]),
            "pID": str(target)}))
        plan.n_outside_in += 1
        return True
    if r.get("FromType") == "Hier" and _int(r.get("FromID")) == hid \
            and out_source is not None and out_source[0]:
        plan.rewired_links.append((lid, {
            "FromType": r.get("FromType", ""),
            "FromID": r.get("FromID", "")}, {
            "FromType": out_source[0], "FromID": str(out_source[1]),
            "pID": str(target)}))
        plan.n_outside_out += 1
        return True
    return False


def _references_oval(r: dict, hid: int) -> bool:
    return ((r.get("ToType") == "Hier" and _int(r.get("ToID")) == hid)
            or (r.get("FromType") == "Hier" and _int(r.get("FromID")) == hid))


def _drop_redundant_halves(plan: DissolvePlan, link_section: Any,
                           marker_ids: tuple[int, int]) -> None:
    """A rewired boundary link makes the marker's own half redundant."""
    rewired = {rl[0] for rl in plan.rewired_links}
    for idx, row in enumerate(list(link_section.rows)):
        if _int(row.get("ID")) in rewired and _touches_marker(row,
                                                              marker_ids):
            plan.removed_links.append((row, idx))


def _plan_links(plan: DissolvePlan, link_section: Any, hid: int,
                marker_ids: tuple[int, int], in_feed, out_source,
                target: int) -> None:
    for idx, r in enumerate(list(link_section.rows)):
        if _rewire_boundary(plan, r, hid, in_feed, out_source, target):
            continue
        if _touches_marker(r, marker_ids) or _references_oval(r, hid):
            # the marker's own halves, and oval references whose inside
            # half no longer exists
            plan.removed_links.append((r, idx))
        elif _int(r.get("pID", 0)) == hid:
            # Links drawn on the oval's level move up with its direct
            # children. A link inside a nested hierarchy keeps that
            # hierarchy's id, so it stays where it is.
            plan.link_pid_rewrites.append(
                (_int(r.get("ID")), hid, target))
    _drop_redundant_halves(plan, link_section, marker_ids)


def plan_dissolve(rbd: Any, hier: Any, hid: int) -> DissolvePlan:
    """The row changes for dissolving hierarchy `hid` (object `hier`).

    Only its DIRECT children move up: a nested hierarchy keeps its own
    contents and markers. Links drawn on this hierarchy's level move up too;
    links inside a nested hierarchy keep their parent.
    """
    target = hier.parent_id or 0
    hier_section = rbd.sections["HIERARCHY_DATA"]
    hier_row = next((r for r in hier_section.rows if _int(r.get("ID")) == hid), None)
    marker_ids = (hier.in_id, hier.out_id)
    plan = DissolvePlan(
        hier_row=hier_row,
        marker_rows=[dict(r) for r in rbd.sections["NODE_DATA"].rows
                     if _int(r.get("ID")) in marker_ids])
    plan.parent_rewrites = _parent_rewrites(rbd, hid, marker_ids, target)
    link_section = rbd.sections["LINK_DATA"]
    in_feed, out_source = _boundary_feeds(link_section, hier)
    _plan_links(plan, link_section, hid, marker_ids, in_feed, out_source,
                target)
    return plan


@dataclass
class DeleteHierarchyPlan:
    """Rows removed when a hierarchy is deleted *with everything inside it*.

    The selected hierarchy, every nested hierarchy, all their blocks, events,
    nodes (including every In/Out marker), and every link touching or drawn
    on one of those levels.
    """
    hier_ids: set[int] = field(default_factory=set)
    hier_rows: list[dict] = field(default_factory=list)
    block_rows: list[dict] = field(default_factory=list)
    node_rows: list[dict] = field(default_factory=list)
    event_rows: list[dict] = field(default_factory=list)
    link_rows: list[dict] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.hier_rows or self.block_rows or self.node_rows
                    or self.event_rows or self.link_rows)


def plan_delete_hierarchy(rbd: Any, hid: int) -> DeleteHierarchyPlan:
    """Every row removed by deleting hierarchy `hid` and its contents."""
    hier_rows = list(rbd.sections["HIERARCHY_DATA"].rows)
    parent = {_int(r.get("ID")): _int(r.get("Parent")) for r in hier_rows}
    hier_ids = {hid}
    changed = True
    while changed:
        changed = False
        for oid, pid in parent.items():
            if oid not in hier_ids and pid in hier_ids:
                hier_ids.add(oid)
                changed = True

    def under_hierarchy(rows: list[dict], column: str) -> list[dict]:
        return [dict(r) for r in rows
                if _int(r.get("ID")) != 0
                and _int(r.get(column)) in hier_ids]

    block_rows = under_hierarchy(
        rbd.sections["BLOCK_DATA"].rows, "ParentId")
    event_rows = under_hierarchy(
        rbd.sections["EVENT_DATA"].rows, "ParentId")
    node_rows = under_hierarchy(rbd.sections["NODE_DATA"].rows, "parent")

    dead = {
        "Block": {_int(r.get("ID")) for r in block_rows},
        "Event": {_int(r.get("ID")) for r in event_rows},
        "Node": {_int(r.get("ID")) for r in node_rows},
        "Hier": hier_ids,
    }

    def touches(row: dict) -> bool:
        for side in ("From", "To"):
            kind = str(row.get(side + "Type", "")).replace("RBD", "", 1)
            if _int(row.get(side + "ID")) in dead.get(kind, ()):
                return True
        return _int(row.get("pID")) in hier_ids

    link_rows = [dict(r) for r in rbd.sections["LINK_DATA"].rows
                 if touches(r)]
    return DeleteHierarchyPlan(
        hier_ids=hier_ids,
        hier_rows=[dict(r) for r in hier_rows if _int(r.get("ID")) in hier_ids],
        block_rows=block_rows, node_rows=node_rows,
        event_rows=event_rows, link_rows=link_rows)


# -- collapse ----------------------------------------------------------

#: Which column of each section names an element's parent level.
PARENT_COLS = {"BLOCK_DATA": "ParentId", "NODE_DATA": "parent",
               "EVENT_DATA": "ParentId", "HIERARCHY_DATA": "Parent"}


@dataclass
class CollapsePlan:
    """What collapsing a selection into a new hierarchy changes."""
    #: (section, element id, old parent cell): re-parent into the oval
    parent_moves: list[tuple[str, int, str]] = field(default_factory=list)
    #: ("del", row, index) / ("add", new row, -1), in application order
    link_ops: list[tuple[str, dict, int]] = field(default_factory=list)
    #: links touching the selection that belong to another level, so the
    #: rewire cannot reach them. Any entry makes the collapse refuse.
    unrebuildable: list[dict] = field(default_factory=list)
    #: (hierarchy id, old `level` cell) for every hierarchy that moves one
    #: level down: a selected hierarchy and everything nested in it.
    level_moves: list[tuple[int, str]] = field(default_factory=list)


def _parent_moves(rbd: Any, selected: dict[str, list[int]]) -> list:
    moves = []
    for section in ("BLOCK_DATA", "NODE_DATA", "EVENT_DATA",
                    "HIERARCHY_DATA"):
        sec = rbd.sections.get(section)
        if sec is None:
            continue
        by_id: dict[int, dict] = {}
        for r in sec.rows:
            by_id.setdefault(_int(r.get("ID")), r)
        for oid in selected.get(section, ()):
            row = by_id.get(oid)
            old = row.get(PARENT_COLS[section], "0") if row else "0"
            moves.append((section, oid, old))
    return moves


def _collapse_link(row: dict, idx: int, f_in: bool, t_in: bool, hid: int,
                   in_id: int, out_id: int, fresh_id) -> list:
    """Link ops for one link with at least one end in the selection."""
    if f_in and t_in:
        # Fully internal: travels with the selection.
        internal = dict(row)
        internal["pID"] = str(hid)
        return [("del", row, idx), ("add", internal, -1)]
    outside, inside = dict(row), dict(row)
    if t_in:
        # Incoming boundary: X -> S becomes X -> Hier (outside, keeps the
        # original ID) + In-marker -> S (inside).
        outside["ToType"], outside["ToID"] = "Hier", str(hid)
        inside["FromType"], inside["FromID"] = "Node", str(in_id)
    else:
        # Outgoing boundary: S -> X becomes S -> Out-marker (inside) +
        # Hier -> X (outside, keeps the ID).
        outside["FromType"], outside["FromID"] = "Hier", str(hid)
        inside["ToType"], inside["ToID"] = "Node", str(out_id)
    inside["pID"] = str(hid)
    inside["ID"] = fresh_id()
    return [("del", row, idx), ("add", outside, -1), ("add", inside, -1)]


def _subtree_levels(rbd: Any, roots: Collection[int]) -> list[tuple[int, str]]:
    """(id, `level` cell) of each hierarchy in `roots` and every hierarchy
    nested inside them, in file order."""
    sec = rbd.sections.get("HIERARCHY_DATA")
    rows = [r for r in (sec.rows if sec else []) if _int(r.get("ID")) > 0]
    parent_of = {_int(r.get("ID")): _int(r.get("Parent")) for r in rows}
    inside: set[int] = set()
    for hid in parent_of:
        at, seen = hid, set()
        while at and at not in seen:
            if at in roots:
                inside.add(hid)
                break
            seen.add(at)
            at = parent_of.get(at, 0)
    return [(_int(r.get("ID")), str(r.get("level", "1")))
            for r in rows if _int(r.get("ID")) in inside]


def plan_collapse(rbd: Any, *, hid: int, in_id: int, out_id: int,
                  parent: int, blocks: list[int], nodes: list[int],
                  events: list[int], hiers: Collection[int] = ()
                  ) -> CollapsePlan:
    """The row changes for collapsing the given elements of level `parent`
    into the new hierarchy `hid` (whose In/Out markers are `in_id` and
    `out_id`). Internal links move into it; boundary links are split into
    an outside half referencing the oval (the file convention: `Node ->
    Hier` / `Hier -> Node` rows on the parent level) and an inside half on
    the marker. A selected hierarchy moves in whole: its oval is re-parented
    and it, and every hierarchy inside it, goes one level deeper."""
    selected = {"BLOCK_DATA": blocks, "NODE_DATA": nodes,
                "EVENT_DATA": events, "HIERARCHY_DATA": list(hiers)}
    by_ref = {"Block": set(blocks), "Node": set(nodes), "Event": set(events),
              "Hier": set(hiers)}
    plan = CollapsePlan(parent_moves=_parent_moves(rbd, selected),
                        level_moves=_subtree_levels(rbd, set(hiers)))
    link_section = rbd.sections.get("LINK_DATA")
    if link_section is None:
        return plan
    used_link = {_int(r.get("ID")) for r in link_section.rows}
    counter = [max(used_link) + 1 if used_link else 1]

    def fresh_id() -> str:
        while counter[0] in used_link:
            counter[0] += 1
        used_link.add(counter[0])
        return str(counter[0])

    for idx, row in enumerate(list(link_section.rows)):
        f_in = _int(row.get("FromID")) in by_ref.get(row.get("FromType"),
                                                     ())
        t_in = _int(row.get("ToID")) in by_ref.get(row.get("ToType"), ())
        if not (f_in or t_in):
            continue
        if _int(row.get("pID")) != parent:
            # A link that touches the selection but is filed on another
            # level cannot be split here: leaving it alone would strand
            # half the edge inside the new hierarchy. Refuse instead.
            plan.unrebuildable.append(row)
            continue
        plan.link_ops.extend(_collapse_link(row, idx, f_in, t_in, hid,
                                            in_id, out_id, fresh_id))
    return plan


#: (selected section, Raptor 7's kind title) -- the names violations use.
_SELECTED_KINDS = (("BLOCK_DATA", "block", "Block"),
                   ("NODE_DATA", "node", "Node"),
                   ("EVENT_DATA", "event", "Event"),
                   ("HIERARCHY_DATA", "hier", "Hier"))


def _row_by_id(section: Any, oid: int) -> dict | None:
    for r in section.rows:
        if _int(r.get("ID")) == oid:
            return r
    return None


def apply_collapse_plan(rbd: Any, *, hrows: list[dict],
                        parent_moves: list[tuple[str, int, str]],
                        link_ops: list[tuple[str, dict, int]],
                        moved_annotations: Collection[tuple[int, Any, Any]] = (),
                        level_moves: Collection[tuple[int, str]] = (),
                        ) -> None:
    """Write a collapse plan into *rbd*, in place.

    The one owner of the forward edit: the undo command and the pre-flight
    validation both go through here, so what was checked and what is
    applied cannot drift apart.  `hrows` is `[hier_row, in_row, out_row]`;
    `moved_annotations` is `(id, old_parent, new_parent)` triples (the
    new parent is the hierarchy id either way; the old one is only needed
    by `revert_collapse_plan`).
    """
    hier_section = rbd.sections["HIERARCHY_DATA"]
    node_section = rbd.sections["NODE_DATA"]
    link_section = rbd.sections["LINK_DATA"]
    hid = _int(hrows[0].get("ID"))
    hier_section.rows.append(dict(hrows[0]))
    node_section.rows.extend(dict(r) for r in hrows[1:])
    for section, oid, _old in parent_moves:
        row = _row_by_id(rbd.sections[section], oid)
        if row is not None:
            row[PARENT_COLS[section]] = str(hid)
    for moved, old_level in level_moves:
        row = _row_by_id(hier_section, moved)
        if row is not None:
            row["level"] = str(_int(old_level) + 1)
    dead = {_int(r.get("ID")) for op, r, _idx in link_ops if op == "del"}
    adds = [dict(r) for op, r, _idx in link_ops if op == "add"]
    rows = link_section.rows
    rows[:] = [r for r in rows if _int(r.get("ID")) not in dead]
    rows.extend(adds)
    for aid, _old_parent, _new_parent in moved_annotations:
        for a in getattr(rbd, "annotations", None) or []:
            if int(a.get("id", 0)) == aid:
                a["parent"] = hid
                break


def revert_collapse_plan(rbd: Any, *, hrows: list[dict],
                         parent_moves: list[tuple[str, int, str]],
                         link_ops: list[tuple[str, dict, int]],
                         moved_annotations: Collection[tuple[int, Any, Any]] = (),
                         level_moves: Collection[tuple[int, str]] = (),
                         ) -> None:
    """Undo `apply_collapse_plan`: the exact inverse, including the byte
    order of the link rows that were split."""
    hier_section = rbd.sections["HIERARCHY_DATA"]
    node_section = rbd.sections["NODE_DATA"]
    link_section = rbd.sections["LINK_DATA"]
    dead_h = {_int(r.get("ID")) for r in hrows[:1]}
    dead_n = {_int(r.get("ID")) for r in hrows[1:]}
    hier_section.rows[:] = [r for r in hier_section.rows
                            if _int(r.get("ID")) not in dead_h]
    node_section.rows[:] = [r for r in node_section.rows
                            if _int(r.get("ID")) not in dead_n]
    for section, oid, old_parent in parent_moves:
        row = _row_by_id(rbd.sections[section], oid)
        if row is not None:
            row[PARENT_COLS[section]] = str(old_parent)
    for moved, old_level in level_moves:
        row = _row_by_id(hier_section, moved)
        if row is not None:
            row["level"] = old_level
    for aid, old_parent, _new_parent in moved_annotations:
        for a in getattr(rbd, "annotations", None) or []:
            if int(a.get("id", 0)) == aid:
                a["parent"] = old_parent
                break
    added_ids = {_int(r.get("ID")) for op, r, _idx in link_ops if op == "add"}
    keep = [r for r in link_section.rows
            if _int(r.get("ID")) not in added_ids]
    # Splice replaced rows back at their original positions so the undone
    # file matches the pre-collapse byte order.
    for _op, row, idx in sorted(
            (o for o in link_ops if o[0] == "del"), key=lambda o: o[2]):
        keep.insert(min(idx, len(keep)), dict(row))
    link_section.rows[:] = keep


def collapse_new_violations(before: Any, after: Any, *, hid: int,
                            selected: dict[str, list[int]],
                            in_id: int | None = None,
                            out_id: int | None = None) -> list:
    """Rule violations the collapse would introduce, or `[]` when it is safe.

    Unlike `input_rules.new_violations` this INCLUDES the run-time
    connectivity rules (`run.block_from` / `run.block_to` / ...): an edit
    gate that skips them let a collapse orphan the block after the new
    hierarchy (issue #72).  The collapse is applied to a copy and compared
    with the live model, so a problem the model already had does not block
    an unrelated collapse.

    A selection with only one boundary side is still collapsible: the new
    hierarchy then inherits the selection's own missing side, so the
    hierarchy's and its markers' matching "connects from/to nothing"
    violations are excused.  A hierarchy that loses a side the selection
    HAD is not excused -- that is the damage this guard exists to catch.
    """
    from raptor.core.input_rules import check

    old = {v.key for v in check(before)}

    def had(direction: str) -> bool:
        return any((f"run.{kind}_{direction}", f"{title} {oid}") in old
                   for sec, kind, title in _SELECTED_KINDS
                   for oid in selected.get(sec, ()))

    # Which side the collapsing selection was already missing: the new
    # hierarchy may inherit exactly that defect, no more.
    missing_in = had("from")
    missing_out = had("to")
    excused: set[tuple[str, str]] = set()
    if missing_in:
        # No incoming boundary: the oval and its In marker have no input.
        excused |= {("run.hier_from", f"Hier {hid}"),
                    ("run.node_to", f"Node {in_id}")}
    if missing_out:
        # No outgoing boundary: the oval and its Out marker have no output.
        excused |= {("run.hier_to", f"Hier {hid}"),
                    ("run.node_from", f"Node {out_id}")}

    return [v for v in check(after)
            if v.key not in old and v.key not in excused]


# -- import an .rbd as a hierarchy --------------------------------------

@dataclass
class ImportPlan:
    """Rows to add for an imported model, ids remapped into fresh ranges
    and its home level hung directly under the new hierarchy."""
    hier_rows: list[dict]
    node_rows: list[dict]
    block_rows: list[dict]
    event_rows: list[dict]
    link_rows: list[dict]
    #: the imported Start / End, which become the wrapper's In / Out markers
    in_id: int
    out_id: int
    #: old id -> new id per element kind (block/node/event/hier), so the
    #: imported model's tags can follow their elements
    id_maps: dict[str, dict[int, int]] = field(default_factory=dict)


def _fresh_map(host: Any, imported: Any, section_name: str) -> dict[int, int]:
    """old id -> new id for one section, avoiding host and imported ids."""
    host_sec = host.sections.get(section_name)
    used = {_int(r.get("ID")) for r in host_sec.rows} if host_sec else set()
    imp = imported.sections.get(section_name)
    mapping: dict[int, int] = {}
    if imp:
        nxt = (max(used) + 1) if used else 1
        for r in imp.rows:
            old = _int(r.get("ID"))
            while nxt in used:
                nxt += 1
            mapping[old] = nxt
            used.add(nxt)
            nxt += 1
    return mapping


def _real_rows(sec: Any) -> list[dict]:
    """Every section's ID=0 row is the defaults template, not an element:
    importing it would create a phantom element with no links, which the
    engine's graph walk dies on."""
    return [r for r in sec.rows if _int(r.get("ID")) != 0] if sec else []


def _start_end(imported: Any, path: str) -> tuple[dict, dict]:
    """Raptor's own Import RBD expects a top-level model: exactly one Start
    and one End. Extra ones would each become an extra in/out marker."""
    node_section = imported.sections.get("NODE_DATA")
    rows = node_section.rows if node_section else []
    starts = [r for r in rows if _int(r.get("Type")) == 1]
    ends = [r for r in rows if _int(r.get("Type")) == 3]
    if len(starts) != 1 or len(ends) != 1:
        raise ValueError(
            f"{path}: the imported model needs EXACTLY one Start "
            f"and one End node to import as a hierarchy "
            f"(found {len(starts)} Start, {len(ends)} End).")
    return starts[0], ends[0]


def _remapped(row: dict, mapping: dict, hiers: dict, parent_col: str,
              hid: int) -> dict:
    """`row` with its id from `mapping` and its parent from `hiers`: a parent
    is a hierarchy whatever kind the row is. Looking it up in the row's own
    map put the contents of nested hierarchies on the wrong level."""
    r = dict(row)
    r["ID"] = str(mapping[_int(row.get("ID"))])
    old_p = _int(row.get(parent_col, 0))
    r[parent_col] = str(hid) if old_p == 0 else str(hiers.get(old_p, hid))
    return r


def _remap_link(row: dict, maps: dict, hid: int) -> dict:
    r = dict(row)
    r["ID"] = str(maps["LINK"][_int(row.get("ID"))])
    for side in ("From", "To"):
        ref = row.get(side + "Type", "")
        m = {"Block": maps["BLOCK"], "Node": maps["NODE"],
             "Event": maps["EVENT"]}.get(ref)
        oid = _int(row.get(side + "ID"))
        if m and oid in m:
            r[side + "ID"] = str(m[oid])
        elif ref == "Hier" and oid == 0:
            r[side + "ID"] = str(hid)
        else:
            r[side + "ID"] = str(maps["HIER"].get(oid, oid))
    old_pid = _int(row.get("pID"))
    r["pID"] = str(hid) if old_pid == 0 else str(maps["HIER"].get(old_pid,
                                                                  hid))
    return r


def _node_rows(imported: Any, maps: dict, hid: int, start_id: int,
               end_id: int) -> list[dict]:
    """Home-level imported nodes hang under the new hierarchy; the Start
    and End twins turn into its In/Out markers."""
    out = []
    for r in _real_rows(imported.sections.get("NODE_DATA")):
        nr = _remapped(r, maps["NODE"], maps["HIER"], "parent", hid)
        old_id = _int(r.get("ID"))
        if old_id == start_id:
            nr.update({"Name": "in", "Type": "4", "k": "1", "n": "0",
                       "Out": "1"})
        elif old_id == end_id:
            nr.update({"Name": "out", "Type": "5", "k": "-1", "n": "1",
                       "Out": "0"})
        out.append(nr)
    return out


def plan_import(host: Any, imported: Any, path: str, *, hid: int,
                wrapper_ids: Collection[int]) -> ImportPlan:
    """Rows for importing `imported` into `host` under the new hierarchy
    `hid`. `wrapper_ids` are the ids reserved for the wrapper (its own and
    its markers'), which the remap must avoid. Raises ValueError unless the
    imported model has exactly one Start and one End."""
    wrapper = list(wrapper_ids)
    maps = {"BLOCK": _fresh_map(host, imported, "BLOCK_DATA"),
            "NODE": _fresh_map(host, imported, "NODE_DATA"),
            "EVENT": _fresh_map(host, imported, "EVENT_DATA"),
            "LINK": _fresh_map(host, imported, "LINK_DATA"),
            "HIER": _fresh_map(host, imported, "HIERARCHY_DATA")}
    for m in maps.values():
        for k in list(m):
            if m[k] in wrapper:
                # collision with the wrapper trio: shift beyond max
                m[k] = max(m.values()) + 1
    start_row, end_row = _start_end(imported, path)
    start_id, end_id = _int(start_row["ID"]), _int(end_row["ID"])

    hier_rows = []
    for r in _real_rows(imported.sections.get("HIERARCHY_DATA")):
        hr = _remapped(r, maps["HIER"], maps["HIER"], "Parent", hid)
        for col in ("in", "out"):
            old = _int(r.get(col))
            hr[col] = str(maps["NODE"].get(old, old))
        hier_rows.append(hr)
    rows = {
        "node": _node_rows(imported, maps, hid, start_id, end_id),
        "block": [_remapped(r, maps["BLOCK"], maps["HIER"], "ParentId", hid)
                  for r in _real_rows(imported.sections.get("BLOCK_DATA"))],
        "event": [_remapped(r, maps["EVENT"], maps["HIER"], "ParentId", hid)
                  for r in _real_rows(imported.sections.get("EVENT_DATA"))]}
    id_maps = {"block": dict(maps["BLOCK"]), "node": dict(maps["NODE"]),
               "event": dict(maps["EVENT"]), "hier": dict(maps["HIER"])}
    # Left alone, an imported dependency on element 1 followed the host's
    # element 1, with no message. (A whole model has nothing external.)
    from raptor.core.edit.clipboard_plan import remap_dependency_rows
    remap_dependency_rows(rows, id_maps, keep_external=False)
    return ImportPlan(
        hier_rows=hier_rows,
        node_rows=rows["node"], block_rows=rows["block"],
        event_rows=rows["event"],
        link_rows=[_remap_link(r, maps, hid)
                   for r in _real_rows(imported.sections.get("LINK_DATA"))],
        in_id=maps["NODE"][start_id], out_id=maps["NODE"][end_id],
        id_maps=id_maps)
