"""How a pattern sits in the diagram: find it, build it, put it in a hierarchy.

A line of sections is ``first -> node -> second -> node -> ...`` where each
node also feeds a load, and the loads meet again at the *sink*. A group of
units runs from one place (the *split*) to one node (the sink).
"""
from __future__ import annotations

import copy
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from raptor.api.patterns.answers import Answers, Member, PatternError
from raptor.core.fileio.rbdlib import (D_FIXED, SYS_STREAM_C, make_block_row,
                                       make_link_row, make_node_row)
from raptor.core.fileio.typed import row_int
from raptor.core.patterns import FAULT_ISOLATION

#: (kind as links name it, id)
Key = tuple[str, int]
_SECTIONS = {"Block": ("BLOCK_DATA", "ParentId", "blockName"),
             "Node": ("NODE_DATA", "parent", "Name"),
             "Event": ("EVENT_DATA", "ParentId", "eventName"),
             "Hier": ("HIERARCHY_DATA", "Parent", "hierarchyName")}
#: Node types: 1 Start, 2 ordinary, 3 End, 4 In, 5 Out.
_ORDINARY = 2
#: One column of the drawing, in model units.
STEP = 2.5


def rows_of(rbd: Any, section: str) -> list[dict]:
    found = rbd.sections.get(section)
    return found.rows if found is not None else []


def row(rbd: Any, key: Key) -> dict:
    for r in rows_of(rbd, _SECTIONS[key[0]][0]):
        if row_int(r.get("ID"), 0) == key[1]:
            return r
    raise PatternError(f"{key[0]} {key[1]} is not in the model")


def name(rbd: Any, key: Key) -> str:
    return str(row(rbd, key).get(_SECTIONS[key[0]][2]))


def _level(rbd: Any, key: Key) -> int:
    return row_int(row(rbd, key).get(_SECTIONS[key[0]][1]), 0)


def _ends(link: dict) -> tuple[Key, Key]:
    return ((str(link.get("FromType")).replace("RBD", "", 1), row_int(link.get("FromID"), 0)),
            (str(link.get("ToType")).replace("RBD", "", 1), row_int(link.get("ToID"), 0)))


@dataclass
class Tap:
    """One link that carries a member's flow, and the limit on it."""
    link: dict
    limit: int | None


@dataclass
class Shape:
    level: int
    members: list[int]
    sink: Key
    taps: list[list[Tap]]
    #: everything from the first member (or the split) to the sink
    inside: set[Key]
    #: links that come in, and links that leave the sink
    entry: list[dict] = field(default_factory=list)
    leaving: list[dict] = field(default_factory=list)
    #: fault isolation: the node after each section, if it has one
    nodes: list[Key | None] = field(default_factory=list)
    split: Key | None = None


class _Graph:
    """The links of one level."""

    def __init__(self, rbd: Any, level: int) -> None:
        self.after: dict[Key, list[tuple[Key, dict]]] = {}
        self.to: dict[Key, list[tuple[Key, dict]]] = {}
        for link in rows_of(rbd, "LINK_DATA"):
            if row_int(link.get("pID"), 0) != level:
                continue
            a, b = _ends(link)
            self.after.setdefault(a, []).append((b, link))
            self.to.setdefault(b, []).append((a, link))

    def next(self, key: Key) -> list[tuple[Key, dict]]:
        return self.after.get(key, [])

    def order(self, start: Key) -> list[Key]:
        """Everything reachable from `start`, each after all that feeds it."""
        seen, todo = {start}, [start]
        while todo:
            for b, _link in self.next(todo.pop()):
                if b not in seen:
                    seen.add(b)
                    todo.append(b)
        waiting = {k: sum(a in seen for a, _l in self.to.get(k, [])) for k in seen}
        waiting[start] = 0
        ready, out = [start], []
        while ready:
            key = ready.pop()
            out.append(key)
            for b, _link in self.next(key):
                waiting[b] -= 1
                if waiting[b] == 0:
                    ready.append(b)
        if len(out) < len(seen):
            raise PatternError("The links between these blocks go round in a loop")
        return out


def find(rbd: Any, kind: str, ids: Iterable[int]) -> Shape:
    """The pattern's place in the diagram, or `PatternError` saying what about
    the selection does not fit."""
    keys: list[Key] = [("Block", i) for i in ids]
    if len(keys) < 2:
        raise PatternError("Select at least two blocks")
    levels = {_level(rbd, k) for k in keys}
    if len(levels) > 1:
        raise PatternError("The blocks must be on one level of the diagram")
    graph = _Graph(rbd, levels.pop())
    level = _level(rbd, keys[0])
    return (_find_line if kind == FAULT_ISOLATION else _find_group)(
        rbd, graph, level, keys)


def _find_line(rbd: Any, graph: _Graph, level: int, keys: list[Key]) -> Shape:  # noqa: C901 - one flat pass
    wanted = set(keys)
    order: list[Key] = []
    for key in keys:                     # the one that reaches all the others
        found = graph.order(key)
        if wanted <= set(found):
            order = found
            break
    if not order:
        raise PatternError("Fault isolation needs blocks in one line: each must "
                           "feed the next")
    at = {key: i for i, key in enumerate(order)}
    keys.sort(key=lambda k: at[k])
    sink = _meeting(graph, order, at, max(at[k] for k in keys))
    if sink is None:
        raise PatternError("The loads of these blocks do not meet at one node "
                           "or at the end of the level")
    inside = set(order[:at[sink] + 1])
    onward = _reaches(graph, order, keys)
    shape = Shape(level, [k[1] for k in keys], sink, [], inside)
    for i, key in enumerate(keys):
        out = graph.next(key)
        if len(out) != 1:
            raise PatternError(f"{name(rbd, key)} must have one link out")
        node, link = out[0]
        following = keys[i + 1] if i + 1 < len(keys) else None
        if following is not None and following not in onward[key]:
            raise PatternError("Fault isolation needs blocks in one line: "
                               f"{name(rbd, key)} does not feed "
                               f"{name(rbd, following)}")
        if node == sink or node[0] != "Node":
            shape.nodes.append(None)
            shape.taps.append([] if following else [_follow(graph, link, sink)])
            continue
        shape.nodes.append(node)
        shape.taps.append([_follow(graph, l2, sink) for b, l2 in graph.next(node)
                           if following is None or not (
                               b == following or following in onward.get(b, ()))])
    if not any(shape.taps[:-1]):
        raise PatternError("Fault isolation needs a load between the sections. "
                           "Put a node after each block, with a link from it to "
                           "the place where the flows meet")
    shape.entry = [link for _a, link in graph.to.get(keys[0], [])]
    if len(shape.entry) > 1:
        raise PatternError(f"{name(rbd, keys[0])} must have one link in")
    _only_ours(rbd, graph, shape, "sections")
    return shape


def _meeting(graph: _Graph, order: list[Key], at: dict[Key, int],
             last: int) -> Key | None:
    """The first element after the last member that every path goes through."""
    furthest = 0
    for i, key in enumerate(order):
        if i > last and furthest <= i:
            return key
        for b, _link in graph.next(key):
            furthest = max(furthest, at[b])
        if not graph.next(key):
            return None                 # a dead end before the paths met
    return None


def _reaches(graph: _Graph, order: list[Key], keys: list[Key]
             ) -> dict[Key, set[Key]]:
    """Which members each element reaches."""
    wanted = set(keys)
    out: dict[Key, set[Key]] = {}
    for key in reversed(order):
        found: set[Key] = set()
        for b, _link in graph.next(key):
            found |= out.get(b, set())
            if b in wanted:
                found.add(b)
        out[key] = found
    return out


def _limit(link: dict) -> int | None:
    limit = row_int(link.get("MaxFlow"), -1)
    return limit if limit >= 0 else None


def _follow(graph: _Graph, link: dict, sink: Key) -> Tap:
    """The smallest limit from `link` to the sink, and the link that sets it."""
    best, limit = link, _limit(link)
    at = _ends(link)[1]
    while at != sink:
        out = graph.next(at)
        if len(out) != 1:
            break
        at, step = out[0]
        if (own := _limit(step)) is not None and (limit is None or own < limit):
            best, limit = step, own
    return Tap(best, limit)


def _find_group(rbd: Any, graph: _Graph, level: int, keys: list[Key]) -> Shape:
    sinks: set[Any] = set()
    splits: set[Any] = set()
    taps: list[Any] = []
    for key in keys:
        out, feeds = graph.next(key), graph.to.get(key, [])
        if len(out) != 1 or len(feeds) > 1:
            raise PatternError(f"{name(rbd, key)} must have one link in and one out")
        sinks.add(out[0][0])
        splits.update(a for a, _link in feeds)
        taps.append([Tap(out[0][1], _limit(out[0][1]))])
    if len(sinks) != 1:
        raise PatternError("A common cause needs units side by side: all of them "
                           "must feed the same node")
    sink = sinks.pop()
    if sink[0] != "Node":
        raise PatternError("The units must feed a node")
    shape = Shape(level, [k[1] for k in keys], sink, taps, {*keys, sink},
                  nodes=[None] * len(keys))
    if len(splits) == 1:
        shape.split = splits.pop()
        if {b for b, _link in graph.next(shape.split)} == set(keys) \
                and _is_ordinary(rbd, shape.split):
            shape.inside.add(shape.split)
            shape.entry = [link for _a, link in graph.to.get(shape.split, [])]
        else:
            shape.entry = [graph.to[k][0][1] for k in keys]
    _only_ours(rbd, graph, shape, "units")
    return shape


def _only_ours(rbd: Any, graph: _Graph, shape: Shape, what: str) -> None:
    others = [a for a, _link in graph.to.get(shape.sink, []) if a not in shape.inside]
    if others:
        raise PatternError(
            f"{name(rbd, others[0])} also feeds {name(rbd, shape.sink)}. Select "
            f"all the {what} that meet there")
    shape.leaving = [link for _b, link in graph.next(shape.sink)]
    if len(shape.leaving) > 1:
        raise PatternError(f"{name(rbd, shape.sink)} must have one link out")


def _is_ordinary(rbd: Any, key: Key) -> bool:
    return key[0] == "Node" and row_int(row(rbd, key).get("Type"), 2) == _ORDINARY


# ---------------------------------------------------------------------------
# building
# ---------------------------------------------------------------------------

class Builder:
    """Adds rows to a model, with ids and names it does not use yet."""

    def __init__(self, rbd: Any) -> None:
        from raptor.core.edit.row_ops import ensure_section
        from raptor.core.fileio.builder import used_ids
        ensure_section(rbd, "HIERARCHY_DATA")
        self.rbd = rbd
        self._used = used_ids(rbd)

    def _id(self, section: str) -> int:
        from raptor.core.fileio.builder import next_id
        new = next_id(self.rbd, section, used=self._used)
        self._used.add(new)
        return new

    def free_name(self, kind: str, wanted: str) -> str:
        from raptor.core.edit.row_ops import sanitize_name
        section, _parent, column = _SECTIONS[kind]
        taken = {str(r.get(column)).lower() for r in rows_of(self.rbd, section)}
        wanted = sanitize_name(wanted)
        out, n = wanted, 2
        while out.lower() in taken:
            out, n = f"{wanted}_{n}", n + 1
        return out

    def _add(self, section: str, new: dict) -> dict:
        """Append a row with every column the section's other rows have."""
        rows = rows_of(self.rbd, section)
        for column in rows[0] if rows else ():
            if column[:1] != "_" and column not in ("FEmp", "REmp"):
                new.setdefault(column, rows[0][column])
        rows.append(new)
        return new

    def node(self, label: str, level: int, *, k: int = 1, sums: bool = False) -> Key:
        oid = self._id("NODE_DATA")
        self._add("NODE_DATA", make_node_row(
            oid, self.free_name("Node", label), 0.0, 0.0, parent=level, k=k,
            fullflow=0 if sums else 1))
        return ("Node", oid)

    def helper(self, label: str, level: int, **fields: Any) -> dict:
        """A block the pattern needs for itself: it has no costs of its own,
        and takes none of the model's block defaults (spares, crews)."""
        oid = self._id("BLOCK_DATA")
        new = make_block_row(oid, self.free_name("Block", label), parent=level,
                             costs=(0.0,) * 14, **fields)
        return self._add("BLOCK_DATA", new)

    def link(self, a: Key, b: Key, level: int, limit: int = -1) -> dict:
        new = make_link_row(self._id("LINK_DATA"), a[0], a[1], b[0], b[1],
                            pid=level, maxf=limit)
        return self._add("LINK_DATA", new)

    def _new_member(self, m: Member, level: int, like: dict | None) -> Key:
        from raptor.api.build import _append_new_row
        oid = self._id("BLOCK_DATA")
        label = self.free_name("Block", m.name)
        if like is not None:
            new = {k: copy.copy(v) for k, v in like.items()}
            new.update(ID=str(oid), blockName=label, FStream=str(SYS_STREAM_C),
                       RStream=str(SYS_STREAM_C))
            rows_of(self.rbd, "BLOCK_DATA").append(new)
        else:
            new = _append_new_row(self.rbd, "BLOCK_DATA",
                                  lambda: make_block_row(oid, label),
                                  ID=oid, blockName=label)
            new["ParentId"] = str(level)
        m.id, m.name = oid, label
        return ("Block", oid)

    # -- a pattern from nothing ------------------------------------------------
    def skeleton(self, a: Answers, level: int) -> str | None:
        """The line or the group, and its links to an empty level's ends.
        Returns the name of the new model's first block, if that made way."""
        fault = a.kind == FAULT_ISOLATION
        starter = _starter(self.rbd, level)
        if starter:
            removed = name(self.rbd, starter)
            self._remove({starter})
        ends = _empty_level(self.rbd, level)
        sink = self.node("Outlet" if fault else "Join", level, sums=True)
        first: Key | None = None if fault else self.node("Split", level)
        before = first
        for i, m in enumerate(a.members):
            key = self._new_member(m, level, None)
            if before is not None:
                self.link(before, key, level)
            if fault:
                before = self.node(f"{a.node_prefix}_{i + 1}", level)
                self.link(key, before, level)
                self.link(before, sink, level)
                first = first or key
            else:
                self.link(key, sink, level)
        if ends and first:
            self.link(ends[0], first, level)
            self.link(sink, ends[1], level)
        return removed if starter else None

    # -- what the pattern adds -------------------------------------------------
    def insert(self, a: Answers, shape: Shape, record: dict) -> None:
        self._plain_ends(shape, a)
        if a.kind == FAULT_ISOLATION:
            self._insert_isolation(a, shape, record)
            return
        cause = self.helper("Common_Cause", shape.level)
        key: Key = ("Block", row_int(cause["ID"], 0))
        record["added"] = [key[1]]
        for link in shape.leaving:
            link["FromType"], link["FromID"] = key[0], str(key[1])
        self.link(shape.sink, key, shape.level)
        _between(self.rbd, shape.level, shape.sink,
                 _ends(shape.leaving[0])[1] if shape.leaving else None, key)

    def _plain_ends(self, shape: Shape, a: Answers) -> None:
        """A node of their own for flows that meet at the End node or an Out
        marker, and for units fed from a Start node or an In marker: nothing
        can be put after the one, or in a hierarchy with the other."""
        rbd, level = self.rbd, shape.level
        if not _is_ordinary(rbd, shape.sink):
            end = row(rbd, shape.sink)
            fault = a.kind == FAULT_ISOLATION
            node = self.node("Outlet" if fault else "Join", level, sums=True,
                             k=max(1, row_int(end.get("k"), 1)))
            for link in rows_of(rbd, "LINK_DATA"):
                if _ends(link)[1] == shape.sink:
                    link["ToType"], link["ToID"] = node[0], str(node[1])
            if row_int(end.get("Type"), 3) == 3:
                end["k"] = "1"
            shape.leaving = [self.link(node, shape.sink, level)]
            _between(rbd, level, None, shape.sink, node)
            shape.inside = {node if k == shape.sink else k for k in shape.inside}
            shape.sink = node
        if a.kind != FAULT_ISOLATION and a.own_hierarchy and shape.split \
                and shape.split not in shape.inside:
            node = self.node("Split", level)
            for link in shape.entry:
                link["FromType"], link["FromID"] = node[0], str(node[1])
            shape.entry = [self.link(shape.split, node, level)]
            _between(rbd, level, shape.split, ("Block", shape.members[0]), node)

    def _insert_isolation(self, a: Answers, shape: Shape, record: dict) -> None:
        from raptor.core.edit.row_ops import build_hierarchy_rows
        rbd, level = self.rbd, shape.level
        hier, came_in, went_out = build_hierarchy_rows(
            rbd, name=self.free_name("Hier", "Isolation"), x=0.0, y=0.0,
            parent=level, parent_level=_depth(rbd, level),
            used_ids=self._used, node_ids=())
        for section, new in (("HIERARCHY_DATA", hier), ("NODE_DATA", came_in),
                             ("NODE_DATA", went_out)):
            rows_of(rbd, section).append(new)
            self._used.add(row_int(new["ID"], 0))
        hid = row_int(hier["ID"], 0)
        record["isolation"] = hid
        before: Key = ("Node", row_int(came_in["ID"], 0))
        for m in a.members:
            key = self._isolator(m, hid)
            record["added"].append(key[1])
            self.link(before, key, hid)
            before = key
        self.link(before, ("Node", row_int(went_out["ID"], 0)), hid)
        first: Key = ("Block", shape.members[0])
        for link in shape.entry:
            link["ToType"], link["ToID"] = "Hier", str(hid)
        self.link(("Hier", hid), first, level)
        _between(rbd, level, _ends(shape.entry[0])[0] if shape.entry else None,
                 first, ("Hier", hid))
        _lay_out(rbd, hid)

    def _isolator(self, m: Member, hid: int) -> Key:
        new = self.helper(f"Isolate_{m.name}", hid, fdist=D_FIXED,
                          fparams=(1_000_000.0,), depnum=m.id, deptype="RBDBlock",
                          depnothing=0.0, depidle=0.0, deppm=0.0, depfail=100.0)
        return ("Block", row_int(new["ID"], 0))

    # -- longer and shorter ----------------------------------------------------
    def extend(self, a: Answers, record: dict, extra: list[Member]) -> None:
        fault = a.kind == FAULT_ISOLATION
        old = find(self.rbd, a.kind, record["members"] if record.get("members")
                   else [m.id or 0 for m in a.members if m.id is not None])
        level, like = old.level, row(self.rbd, ("Block", old.members[-1]))
        if fault and (old.nodes[-1] is None or not _is_ordinary(self.rbd, old.nodes[-1])):
            raise PatternError("The last section needs a node after it before the "
                               "line can be made longer")
        if not fault and (old.split is None):
            raise PatternError("The units must start from one place before one "
                               "can be added")
        before = old.nodes[-1] if fault else old.split
        x, y = _xy(like)
        for i, m in enumerate(extra, 1):
            key = self._new_member(m, level, like)
            self.link(before, key, level)                     # type: ignore[arg-type]
            if fault:
                before = self.node(f"{a.node_prefix}_{len(old.members) + i}", level)
                self.link(key, before, level)
                self.link(before, old.sink, level)
                _place(row(self.rbd, key), x + 2 * STEP * i, y)
                _place(row(self.rbd, before), x + 2 * STEP * i + STEP, y)
            else:
                self.link(key, old.sink, level)
                _place(row(self.rbd, key), x, y + STEP * i)
            if fault and record.get("isolation"):
                self._append_isolator(m, record)
        if fault:
            _shift_right(self.rbd, level, x + STEP * 1.5, 2 * STEP * len(extra),
                         keep={("Block", m.id or 0) for m in extra}
                         | set(_new_nodes(self.rbd, extra)))

    def _append_isolator(self, m: Member, record: dict) -> None:
        hid = record["isolation"]
        last: Key = ("Block", record["added"][-1])
        key = self._isolator(m, hid)
        for link in rows_of(self.rbd, "LINK_DATA"):
            if _ends(link)[0] == last:
                link["FromType"], link["FromID"] = key[0], str(key[1])
        self.link(last, key, hid)
        record["added"].append(key[1])
        _lay_out(self.rbd, hid)

    def shorten(self, kind: str, record: dict, gone: list[int]) -> None:
        shape = find(self.rbd, kind, record["members"])
        cut = len(shape.members) - len(gone)
        if set(shape.members[cut:]) != set(gone):
            raise PatternError("Only the last blocks can be taken out")
        dead: set[Key] = {("Block", i) for i in gone}
        if kind == FAULT_ISOLATION:
            dead |= {n for n in shape.nodes[cut:] if n}
            isolators = record["added"]
            last: Key = ("Block", isolators[cut - 1])
            for link in rows_of(self.rbd, "LINK_DATA"):
                if _ends(link)[0] == ("Block", isolators[-1]):
                    link["FromType"], link["FromID"] = last[0], str(last[1])
            dead |= {("Block", i) for i in isolators[cut:]}
            record["added"] = isolators[:cut]
        self._remove(dead)
        record["created"] = [i for i in record["created"] if i not in gone]
        record["members"] = shape.members[:cut]

    def _remove(self, dead: set[Key]) -> None:
        from raptor.core import tags
        from raptor.core.rate_links import prune_missing
        rbd = self.rbd
        for kind, (section, _parent, _name) in _SECTIONS.items():
            found = rbd.sections.get(section)
            if found is not None:
                found.rows[:] = [r for r in found.rows
                                 if (kind, row_int(r.get("ID"), 0)) not in dead]
        links = rbd.sections["LINK_DATA"]
        links.rows[:] = [r for r in links.rows if not dead & set(_ends(r))]
        tags.prune(rbd, tags.valid_refs_from_model(rbd))
        prune_missing(rbd)


def _new_nodes(rbd: Any, extra: list[Member]) -> Iterable[Key]:
    ids = {m.id for m in extra}
    for link in rows_of(rbd, "LINK_DATA"):
        a, b = _ends(link)
        if a[0] == "Block" and a[1] in ids and b[0] == "Node":
            yield b


def _starter(rbd: Any, level: int) -> Key | None:
    """The one block a new model starts with, if it is alone between the ends
    and nobody has changed it."""
    found = [k for k, r in _on_level(rbd, level).items()
             if k[0] != "Node" or row_int(r.get("Type"), 2) == _ORDINARY]
    if level or len(found) != 1 or found[0][0] != "Block":
        return None
    block = row(rbd, found[0])
    default = next((r for r in rows_of(rbd, "BLOCK_DATA")
                    if row_int(r.get("ID"), -1) == 0), None)
    same = {"blockName", "ID", "xPos", "yPos", "In", "Out"}
    if default is None or block.get("blockName") != "Block_1" or any(
            str(block.get(c)) != str(v) for c, v in default.items() if c not in same):
        return None
    return found[0]


def _empty_level(rbd: Any, level: int) -> tuple[Key, Key] | None:
    """The two ends of a level that holds nothing else, still unlinked."""
    ends: dict[int, Key] = {}
    for kind, (section, parent, _name) in _SECTIONS.items():
        for r in rows_of(rbd, section):
            oid = row_int(r.get("ID"), 0)
            if oid == 0 or row_int(r.get(parent), 0) != level:
                continue
            if kind != "Node" or row_int(r.get("Type"), 2) == _ORDINARY:
                return None
            ends[row_int(r.get("Type"), 2)] = (kind, oid)
    if any(row_int(r.get("pID"), 0) == level for r in rows_of(rbd, "LINK_DATA")):
        return None
    start, end = ends.get(1) or ends.get(4), ends.get(3) or ends.get(5)
    return (start, end) if start and end else None


def _depth(rbd: Any, level: int) -> int | None:
    return row_int(row(rbd, ("Hier", level)).get("level"), 1) if level else None


def wrap(rbd: Any, shape: Shape, record: dict, kind: str) -> int:
    """Put the pattern in a hierarchy of its own; returns its id."""
    from raptor.core.edit.hierarchy_plan import (
        apply_collapse_plan, collapse_new_violations, plan_collapse)
    from raptor.core.edit.row_ops import build_hierarchy_rows
    from raptor.core.fileio.builder import used_ids
    from raptor.core.input_rules import collapse_boundary_problem, refusal_text
    build = Builder(rbd)
    inside = set(shape.inside)
    head: Key = (shape.split if shape.split in inside and shape.split
                 else ("Block", shape.members[0]))
    tail = shape.sink
    if kind == FAULT_ISOLATION:
        head = ("Hier", record["isolation"])
        inside.add(head)
    else:
        tail = ("Block", record["added"][0])
        inside.add(tail)
    crossing = [(_ends(link)[0] in inside, _ends(link)[1] in inside)
                for link in rows_of(rbd, "LINK_DATA")
                if row_int(link.get("pID"), 0) == shape.level]
    entering = sum(b and not a for a, b in crossing)
    leaving = sum(a and not b for a, b in crossing)
    problem = collapse_boundary_problem(entering, leaving)
    if problem:
        raise PatternError("The pattern cannot have a hierarchy of its own here: "
                           f"{problem} You can place it without one")
    selected: dict[str, list[int]] = {
        _SECTIONS[k][0]: [i for kk, i in inside if kk == k] for k in _SECTIONS}
    before = copy.deepcopy(rbd)
    xs, ys = zip(*(_xy(row(rbd, k)) for k in inside))
    rows = build_hierarchy_rows(
        rbd, name=build.free_name("Hier", "Fault_Isolation" if kind == FAULT_ISOLATION
                                  else "Common_Cause_Group"),
        x=sum(xs) / len(xs), y=sum(ys) / len(ys), parent=shape.level,
        parent_level=_depth(rbd, shape.level), used_ids=used_ids(rbd), node_ids=())
    hid, in_id, out_id = (row_int(r["ID"], 0) for r in rows)
    _place(rows[1], min(xs) - STEP, _xy(row(rbd, head))[1])
    _place(rows[2], max(xs) + STEP, _xy(row(rbd, tail))[1])
    found = plan_collapse(rbd, hid=hid, in_id=in_id, out_id=out_id,
                          parent=shape.level, blocks=selected["BLOCK_DATA"],
                          nodes=selected["NODE_DATA"],
                          events=selected["EVENT_DATA"],
                          hiers=selected["HIERARCHY_DATA"])
    apply_collapse_plan(rbd, hrows=list(rows), parent_moves=found.parent_moves,
                        link_ops=found.link_ops, level_moves=found.level_moves)
    build = Builder(rbd)
    if not entering:
        build.link(("Node", in_id), head, hid)
    if not leaving:
        build.link(tail, ("Node", out_id), hid)
    problems = collapse_new_violations(before, rbd, hid=hid, selected=selected,
                                       in_id=in_id, out_id=out_id)
    problems = [p for p in problems if p.kind != "run" or (entering and leaving)]
    if problems:
        raise PatternError("The pattern cannot have a hierarchy of its own here: "
                           + refusal_text(problems, limit=3))
    return hid


# ---------------------------------------------------------------------------
# drawing positions
# ---------------------------------------------------------------------------

def _xy(r: dict) -> tuple[float, float]:
    try:
        return float(r.get("xPos") or 0), float(r.get("yPos") or 0)
    except (TypeError, ValueError):
        return 0.0, 0.0


def _place(r: dict, x: float, y: float) -> None:
    r["xPos"], r["yPos"] = f"{x:.6f}", f"{y:.6f}"


def _on_level(rbd: Any, level: int) -> dict[Key, dict]:
    return {(kind, row_int(r.get("ID"), 0)): r
            for kind, (section, parent, _name) in _SECTIONS.items()
            for r in rows_of(rbd, section)
            if row_int(r.get("ID"), 0) and row_int(r.get(parent), 0) == level}


def _shift_right(rbd: Any, level: int, x: float, by: float,
                 keep: set[Key] = frozenset()) -> None:  # type: ignore[assignment]
    """Make room: everything from `x` on moves right."""
    for key, r in _on_level(rbd, level).items():
        rx, ry = _xy(r)
        if rx >= x and key not in keep:
            _place(r, rx + by, ry)


def _between(rbd: Any, level: int, a: Key | None, b: Key | None, new: Key) -> None:
    """Draw `new` between its neighbours, and make room when there is none."""
    if a is None and b is None:
        return
    if a is None or b is None:
        x, y = _xy(row(rbd, a or b))                         # type: ignore[arg-type]
        _place(row(rbd, new), x + (STEP if a else -STEP), y)
        return
    (ax, ay), (bx, _by) = _xy(row(rbd, a)), _xy(row(rbd, b))
    if 0 < bx - ax < 2 * STEP:
        _shift_right(rbd, level, bx, 2 * STEP - (bx - ax), keep={new})
        bx = ax + 2 * STEP
    _place(row(rbd, new), (ax + bx) / 2, ay)


def _lay_out(rbd: Any, level: int) -> None:
    """Auto Layout's own positions for everything on one level."""
    from raptor.core.patterns import hubs
    from raptor.core.fileio.legacy_layout import layout_container_positions
    from raptor.core.fileio.view_transform import FIXED_SCALE
    members = _on_level(rbd, level)
    edges = [_ends(r) for r in rows_of(rbd, "LINK_DATA")
             if row_int(r.get("pID"), 0) == level]
    edges = [(a, b) for a, b in edges if a in members and b in members]
    fed = {b for _a, b in edges}
    feeds = {a for a, _b in edges}
    placed = layout_container_positions(
        set(members), edges, [k for k in members if k not in fed],
        pins={k for k in members if k not in feeds}, scale=FIXED_SCALE,
        auto_compact=True, hubs=hubs(rbd))
    for key, (x, y) in placed.items():
        _place(members[key], x, y)


def arrange(rbd: Any, anchor: tuple[str, int] | None, record: dict, level: int,
            at: tuple[float, float] | None) -> None:
    """Positions for a pattern made from nothing."""
    own = (anchor[1] if anchor and anchor[0] == "hier"
           and anchor[1] != record.get("isolation") else None)
    around = _on_level(rbd, level)
    if own is not None:
        _lay_out(rbd, own)
        ours: set[Key] = {("Hier", own)}
    else:
        shape = find(rbd, record["kind"], record["members"])
        ours = shape.inside | (
            {("Hier", record["isolation"])} if record.get("isolation")
            else {("Block", record["added"][0])})
    others = {k: r for k, r in around.items() if k not in ours}
    if all(k[0] == "Node" and row_int(r.get("Type"), 2) != _ORDINARY
           for k, r in others.items()):
        _lay_out(rbd, level)
        return
    kept = {k: _xy(r) for k, r in others.items()}
    _lay_out(rbd, level)
    for k, (x, y) in kept.items():
        _place(others[k], x, y)
    xs, ys = zip(*(_xy(around[k]) for k in ours))
    x, y = at or (max(p[0] for p in kept.values()) + 2 * STEP,
                  min(p[1] for p in kept.values()))
    for k in ours:
        ox, oy = _xy(around[k])
        _place(around[k], ox - min(xs) + x, oy - min(ys) + y)
