"""Read a pattern's members from a model, and build the pattern in a copy of it.

Nothing here changes the model it is given: `plan` returns the changed copy,
which the GUI swaps in as one undo step and the CLI and MCP save.
"""
from __future__ import annotations

import copy
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from raptor.api.patterns import topology as topo
from raptor.api.patterns.answers import (Answers, Law, Member, PatternError,
                                         time_law, with_scalars)
from raptor.api.patterns.figures import Figures, solve, value
from raptor.api.patterns.topology import Key, Shape, rows_of
from raptor.core import rate_links
from raptor.core.fileio.rbdlib import (D_EMPIRICAL, D_EXPO, D_FIXED, D_LOGNORM,
                                       D_NORM, dist_param_count)
from raptor.core.fileio.typed import row_int
from raptor.core.patterns import (COMMON_CAUSE, FAULT_ISOLATION, parse_anchor)

#: The columns of a law: its code, its parameter count and its parameters.
_LAWS = {"life": ("FDist", "#FParam", "FParam"),
         "repair": ("RDist", "#RParam", "RParam"),
         "pm": ("Dist", "", "Param{}#3")}


@dataclass
class Plan:
    """What placing (or editing) a pattern gives."""
    model: Any                    # the changed copy
    anchor: str
    figures: Figures
    #: what changed, one sentence each
    changes: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: the pattern is joined to the rest of the diagram
    connected: bool = True

    @property
    def record(self) -> dict:
        return self.model.patterns[self.anchor]


# ---------------------------------------------------------------------------
# reading cells
# ---------------------------------------------------------------------------

def _plain(text: Any) -> str:
    """`"48.000000"` -> `"48"`: a cell as a person types it."""
    try:
        number = float(text)
    except (TypeError, ValueError):
        return str(text or "")
    return str(int(number)) if number == int(number) and abs(number) < 1e15 \
        else repr(number)


def _text(rbd: Any, row: dict, column: str, kind: str = "block") -> str:
    """The cell as its editor shows it: its rate or formula, or its number."""
    from raptor.core.fileio.rbds import inspector_formula_field
    record = (getattr(rbd, "formulas", None) or {}).get(
        f"{kind}:{row.get('ID')}:{inspector_formula_field(column)}")
    if isinstance(record, dict):
        if record.get("rate") is not None:
            return f"@{record['rate']}"
        if record.get("expr"):
            return str(record["expr"])
    return _plain(row.get(column))


def _column(stem: str, i: int) -> str:
    return stem.format(i) if "{}" in stem else f"{stem}{i}"


def _read_law(rbd: Any, row: dict, which: str) -> Law:
    code_col, _count_col, stem = _LAWS[which]
    code = row_int(row.get(code_col), 0) or D_FIXED
    if code == D_EMPIRICAL:
        key = "FEmp" if which == "life" else "REmp"
        points = row.get(key) or ()
        if isinstance(points, str):
            points = points.split()
        return Law(code, [], tuple(float(p) for p in points))
    count = min(3, max(1, dist_param_count(code)))
    params = [_text(rbd, row, _column(stem, i)) for i in range(1, count + 1)]
    while len(params) > 1 and params[-1] == "0" and code not in (D_LOGNORM, D_NORM):
        params.pop()
    return Law(code, params)


def _flag(value: Any) -> bool:
    return str(value or "").strip().upper() in ("1", "T", "TRUE", "YES")


def _number(row: dict, column: str, default: float = 0.0) -> float:
    try:
        return float(row.get(column) or default)
    except (TypeError, ValueError):
        return default


def _extras(row: dict) -> tuple[str, ...]:
    """What the block has that the hand figure leaves out."""
    found = []
    if str(row.get("SpType") or "Infinite") != "Infinite":
        found.append("limited spares")
    if row_int(row.get("NumRes"), 0):
        found.append("repair crews or other resources")
    if any(row_int(row.get(f"{side}-LDTDist"), 0) != D_FIXED
           or _number(row, f"Param1#{n}") for side, n in (("Pre", 1), ("Post", 2))):
        found.append("logistics delays")
    if row_int(row.get("DepNum"), 0):
        found.append("a dependency")
    if _flag(row.get("Phasing")):
        found.append("phases")
    if row_int(row.get("GDType"), 0):
        found.append("growth or decay")
    if _number(row, "_DutyCycle", 1.0) != 1.0:
        found.append("a duty cycle")
    return tuple(found)


def _exposure(row: dict) -> str:
    if _number(row, "_DutyCycle", 1.0) != 1.0:
        return "has a duty cycle"
    if _flag(row.get("Phasing")):
        return "changes with the phase"
    return ""


def _read_member(rbd: Any, row: dict, flow: str, editable: bool,
                 base: dict[str, Any]) -> Member:
    laws = {which: (Law(int(base[which]["code"]), [str(p) for p in base[which]["params"]])
                    if which in base else _read_law(rbd, row, which))
            for which in ("life", "repair")}
    return Member(
        str(row.get("blockName")), laws["life"], laws["repair"], flow,
        id=row_int(row.get("ID"), 0), pm=_flag(row.get("usesPM")),
        pm_every=_text(rbd, row, "PMFreq"),
        pm_elapsed=_text(rbd, row, "PMStaggerTime"),
        pm_time=_read_law(rbd, row, "pm"),
        pm_editable=not _flag(row.get("pmTriggered")),
        flow_editable=editable, extras=_extras(row), exposure=_exposure(row))


def _system(rbd: Any) -> dict:
    return rows_of(rbd, "SYSTEM_DATA")[0]


def default_span(rbd: Any) -> str:
    """The model's own run length, or ten times 8,760 for a model that stops
    after a number of failures or cycles."""
    row = _system(rbd)
    length = _number(row, "TermCondition")
    return _plain(length if str(row.get("TerminationType")) == "TimeSim"
                  and length > 0 else 87_600)


def _capacity_on(rbd: Any) -> bool:
    from raptor.api.insight.capacity_attribution import capacity_analysis_on
    return capacity_analysis_on(rbd)


def _flows(rbd: Any, shape: Shape) -> list[tuple[str, bool]]:
    out = []
    for taps in shape.taps:
        limited = [t for t in taps if t.limit is not None]
        if len(taps) == 1:
            out.append((_text(rbd, taps[0].link, "MaxFlow", "link")
                        if limited else "", True))
        else:
            out.append((str(sum(t.limit or 0 for t in taps)), False))
    return out


def _read(rbd: Any, kind: str, ids: list[int], record: dict | None) -> Answers:
    shape = topo.find(rbd, kind, ids)
    base = (record or {}).get("base") or {}
    blocks = {row_int(r.get("ID"), 0): r for r in rows_of(rbd, "BLOCK_DATA")}
    a = Answers(kind, [
        _read_member(rbd, blocks[i], flow, editable, base.get(str(i)) or {})
        for i, (flow, editable) in zip(shape.members, _flows(rbd, shape))])
    a.span = default_span(rbd)
    missing = [m for m in a.members if not m.flow]
    generated = row_int(_system(rbd).get("flowGenerated"), 0)
    known = sum(round(v) for m in a.members
                if (v := value(m.flow or "0", rbd.rates)) == v)
    if _capacity_on(rbd) and generated > 0:
        a.upstream = str(generated)
    elif kind == FAULT_ISOLATION and known:
        a.upstream = str(known)
    if missing and not known:
        from raptor.api.patterns.answers import shares_of
        up = max(row_int(a.upstream, 100), len(missing))
        a.upstream = str(up)
        flows = (shares_of(up, len(missing)) if kind == FAULT_ISOLATION
                 else [up] * len(missing))
        for m, flow in zip(missing, flows):
            m.flow = str(flow)
    for m in missing:
        m.flow = m.flow or "0"
    if kind == COMMON_CAUSE:
        k = row_int(topo.row(rbd, shape.sink).get("k"), 1)
        a.needed = str(k if k > 0 else len(a.members))
    return a


def read_selection(rbd: Any, kind: str, blocks: Iterable[int]) -> Answers:
    """Answers for a pattern on blocks the model already has."""
    ids = list(dict.fromkeys(int(b) for b in blocks))
    for anchor, record in (getattr(rbd, "patterns", None) or {}).items():
        if record["kind"] == kind and set(ids) & set(record["members"]):
            raise PatternError(
                "These blocks are already in a pattern. Use Edit Pattern "
                f"instead ({_name(rbd, anchor)})")
    return _read(rbd, kind, ids, None)


def _name(rbd: Any, anchor: str) -> str:
    kind, oid = parse_anchor(anchor) or ("", 0)
    column = "blockName" if kind == "block" else "hierarchyName"
    return str(topo.row(rbd, ("Block" if kind == "block" else "Hier", oid)).get(column))


def read_pattern(rbd: Any, anchor: str) -> Answers:
    """The answers of a pattern that is in the model."""
    record = _record(rbd, anchor)
    a = _read(rbd, record["kind"], list(record["members"]), record)
    stored = dict(record["answers"])
    shares = stored.pop("shares", None)
    with_scalars(a, stored)
    if a.flow_as == "share" and isinstance(shares, list) \
            and len(shares) == len(a.members):
        for m, share in zip(a.members, shares):
            m.flow = str(share)
    return a


def _record(rbd: Any, anchor: str) -> dict:
    record = (getattr(rbd, "patterns", None) or {}).get(anchor)
    if record is None:
        raise PatternError(f"{anchor} is not a pattern")
    blocks = {row_int(r.get("ID"), 0) for r in rows_of(rbd, "BLOCK_DATA")}
    lost = ({*record["members"], *record.get("added", ())} - blocks)
    hiers = {row_int(r.get("ID"), 0) for r in rows_of(rbd, "HIERARCHY_DATA")}
    if lost or (record.get("isolation") and record["isolation"] not in hiers):
        raise PatternError(
            "Some of this pattern's blocks were deleted, so it can no longer be "
            "edited as a pattern. Its blocks still work as they are")
    return record


def hand_edits(rbd: Any, anchor: str) -> list[str]:
    """The cells a pattern wrote that somebody has changed since."""
    record = _record(rbd, anchor)
    formulas = getattr(rbd, "formulas", None) or {}
    from raptor.core.fileio.rbds import inspector_formula_field
    out = []
    for ref, cell in (record.get("placed") or {}).items():
        kind, oid, column = ref.split(":", 2)
        if f"{kind}:{oid}:{inspector_formula_field(column)}" in formulas:
            continue
        try:
            row = topo.row(rbd, (kind.title(), int(oid)))
        except PatternError:
            continue
        if not rate_links._same_number(row.get(column), cell):
            name = row.get("blockName") or row.get("Name") or f"{kind} {oid}"
            out.append(f"{name}: {column} is {_plain(row.get(column))}, "
                       f"the pattern set {_plain(cell)}")
    return out


# ---------------------------------------------------------------------------
# writing cells
# ---------------------------------------------------------------------------

class _Writer:
    """Writes cells as typed, keeping rate links, and notes what it wrote."""

    def __init__(self, rbd: Any) -> None:
        self.rbd = rbd
        self.placed: dict[str, str] = {}

    def put(self, kind: str, row: dict, column: str, text: str, *,
            placed: bool = False) -> bool:
        """Write one cell; True when it changed."""
        from raptor.api.build import _record_formula, store_numeric
        from raptor.core.expr_eval import is_plain_number
        from raptor.core.fileio.rbds import inspector_formula_field
        rbd, oid = self.rbd, row.get("ID")
        changed = _text(rbd, row, column, kind) != _plain(text)
        if changed:
            number = value(text, rbd.rates)
            if math.isnan(number):
                raise PatternError(f"{text!r} is not a number")
            if column in ("MaxFlow", "flowGenerated", "k"):
                number = round(number)
            store_numeric(row, column, number)
            rate_links.drop_links(
                rbd, [f"{kind}:{oid}:{inspector_formula_field(column)}"])
            if not is_plain_number(text):
                _record_formula(rbd, kind, oid, column, text, number)
        if placed:
            self.placed[f"{kind}:{oid}:{column}"] = str(row.get(column))
        return changed

    def law(self, row: dict, which: str, law: Law, *, placed: bool = False) -> bool:
        if law.code == D_EMPIRICAL:
            return False
        code_col, count_col, stem = _LAWS[which]
        params = list(law.params) + ["0"] * (3 - len(law.params))
        changed = (row_int(row.get(code_col), 0) or D_FIXED) != law.code
        if changed:
            row[code_col] = str(law.code)
            if count_col:
                row[count_col] = str(dist_param_count(law.code))
                row.pop("FEmp" if which == "life" else "REmp", None)
        for i, text in enumerate(params, 1):
            changed |= self.put("block", row, _column(stem, i), text, placed=placed)
        return changed


def _is_expression(*texts: str) -> bool:
    from raptor.core.expr_eval import is_plain_number
    return any(not is_plain_number(t) for t in texts)


def _bare(text: str) -> str:
    """A formula without its trailing comment, safe inside another one."""
    return f"({str(text).split('#', 1)[0].strip()})"


def _derived(number: float, formula: str, *texts: str) -> str:
    """`formula` when one of `texts` is linked to a rate, else `number`. The
    formula keeps the derived value right when the rate changes."""
    return formula if _is_expression(*texts) and len(formula) < 2_000 \
        else repr(number)


def _unit_laws(a: Answers, f: Figures) -> tuple[list[Law | None], str]:
    """(each unit's new life or None to leave it, the cause's mean time)."""
    if a.cause != "beta":
        return [None] * len(a.members), a.between
    means = [m.life.params[0] if m.life.params else "0" for m in a.members]
    n = len(means)
    if len(set(means)) == 1 and f.split:
        mean, beta = _bare(means[0]), _bare(a.beta)
        cause = _derived(f.between, f"{mean}*100/{beta}", means[0], a.beta)
        unit = _derived(1 / (1 / f.life[0] - 1 / f.between),
                        f"{mean}/(1-{beta}/100)", means[0], a.beta)
        return [Law(D_EXPO, [unit])] * n, cause
    if not f.split:
        return [None] * n, repr(f.between)
    product = "*".join(f"(1/{_bare(m)})" for m in means)
    rate = f"({_bare(a.beta)}/100*({product})**(1/{n}))"
    cause = _derived(f.between, f"1/{rate}", *means, a.beta)
    return [Law(D_EXPO, [_derived(1 / (1 / life - 1 / f.between),
                                  f"1/(1/{_bare(m)}-{rate})", *means, a.beta)])
            for m, life in zip(means, f.life)], cause


def _second_feed_law(a: Answers, f: Figures, rates: Any) -> Law:
    """From the fault until the second feed is on, as one time."""
    both = (a.isolate, a.extra)
    mean = _derived(f.back[0], f"{_bare(a.isolate)}+{_bare(a.extra)}", *both)
    sd = math.hypot(value(a.isolate_sd, rates), value(a.extra_sd, rates)
                    if value(a.extra, rates) else 0.0)
    return time_law(mean, repr(sd))


def _never(span: float, rbd: Any) -> str:
    """A life far longer than any run of this model: the added blocks fail
    only with the block they follow."""
    longest = max(span, _number(_system(rbd), "TermCondition"), 1.0)
    return str(max(1_000_000, 10 ** math.ceil(math.log10(longest * 100))))


def _write(rbd: Any, a: Answers, f: Figures, shape: Shape, record: dict,  # noqa: C901, PLR0912 - one flat pass
           plan: Plan) -> None:
    w = _Writer(rbd)
    blocks = {row_int(r.get("ID"), 0): r for r in rows_of(rbd, "BLOCK_DATA")}
    base: dict[str, dict] = {}
    edited, flow_changed = [], False
    fault = a.kind == FAULT_ISOLATION
    lives, cause_mean = (([None] * len(a.members), "") if fault
                         else _unit_laws(a, f))
    for m, taps, life in zip(a.members, shape.taps, lives):
        row, touched = blocks[m.id or 0], False
        kept: dict[str, Any] = {}
        repair: Law | None = (_second_feed_law(a, f, rbd.rates)
                              if fault and a.second_feed else None)
        for which, own, new in (("life", m.life, life), ("repair", m.repair, repair)):
            changed = w.law(row, which, new or own, placed=new is not None)
            if new is not None:
                kept[which] = {"code": own.code, "params": list(own.params)}
            else:
                touched |= changed
        if kept:
            base[str(m.id)] = kept
        touched |= _write_pm(w, row, m)
        if m.flow_editable and taps:
            flow_changed |= w.put("link", taps[0].link, "MaxFlow", _flow_text(a, m))
        if touched:
            edited.append(m.name)
    if fault and a.second_feed:
        plan.changes.append(
            f"The repair time of each section in the model is now {f.back[0]:,.6g}: "
            "the time until the second feed is on. The repair time you entered is "
            "kept with the pattern.")
    if fault:
        law = time_law(a.isolate, a.isolate_sd)
        for m, oid in zip(a.members, record["added"]):
            w.law(blocks[oid], "life", Law(D_FIXED, [_never(value(a.span, rbd.rates), rbd)]))
            w.law(blocks[oid], "repair", law, placed=True)
            w.placed[f"block:{oid}:DepNum"] = str(m.id)
            w.placed[f"block:{oid}:DepFail"] = blocks[oid]["DepFail"]
    else:
        row = blocks[record["added"][0]]
        w.law(row, "life", Law(D_EXPO, [cause_mean]), placed=True)
        w.law(row, "repair", time_law(a.restore, a.restore_sd), placed=True)
        sink = topo.row(rbd, shape.sink)
        if row_int(sink.get("k"), -1) != f.needed and not (
                row_int(sink.get("k"), -1) <= 0 and f.needed == len(a.members)):
            sink["k"] = str(f.needed)
            plan.changes.append(f"{sink.get('Name')} now needs {f.needed} of "
                                f"{len(a.members)}.")
        if f.split and a.cause == "beta":
            plan.changes.append("Each unit keeps the rest of its own failure rate, so "
                                "its mean life in the model is longer than the one "
                                "you entered.")
    _write_capacity(rbd, a, f, shape, record, plan, flow_changed)
    if edited and record.get("members"):
        plan.changes.append("New values for " + _some(edited) + ".")
    record["base"], record["placed"] = base, w.placed


def _some(names: list[str]) -> str:
    return ", ".join(names[:4]) + (f" and {len(names) - 4} more"
                                   if len(names) > 4 else "")


def _write_pm(w: _Writer, row: dict, m: Member) -> bool:
    changed = False
    if _flag(row.get("usesPM")) != m.pm and m.pm_editable:
        row["usesPM"] = "1" if m.pm else "0"
        changed = True
    if m.pm and m.pm_editable:
        changed |= w.put("block", row, "PMFreq", m.pm_every)
        changed |= w.put("block", row, "PMStaggerTime", m.pm_elapsed or "0")
        changed |= w.law(row, "pm", m.pm_time)
    return changed


def _flow_text(a: Answers, m: Member) -> str:
    if a.flow_as != "share":
        return m.flow
    return (f"{_bare(m.flow)}*{_bare(a.upstream)}/100"
            if _is_expression(m.flow, a.upstream)
            else str(round(float(m.flow) * float(a.upstream) / 100)))


def _write_capacity(rbd: Any, a: Answers, f: Figures, shape: Shape,
                    record: dict, plan: Plan, flow_changed: bool) -> None:
    """Flow needs capacity analysis and a node that adds the flows up."""
    sink, system = topo.row(rbd, shape.sink), _system(rbd)
    if shape.sink[0] == "Node" and row_int(sink.get("Type"), 2) == 2 \
            and row_int(sink.get("fullflow"), 1):
        sink["fullflow"] = "0"
        plan.changes.append(f"{sink.get('Name')} adds up the flows that reach it.")
    if not _capacity_on(rbd):
        system["capacityAnalysis"] = "1"
        system["flowGenerated"] = str(round(f.upstream))
        record["sets_flow"] = True
        # Nothing checks or uses a link's capacity cells until now.
        for link in rows_of(rbd, "LINK_DATA"):
            if not 1 <= row_int(link.get("CapPri"), 0) <= 99:
                link["CapPri"] = "50"
        for link in (*shape.entry, *shape.leaving):
            if 0 <= row_int(link.get("MaxFlow"), -1) < f.upstream:
                link["MaxFlow"] = link["nomFlow"] = str(round(f.upstream))
        plan.changes.append("Turns capacity analysis on, with "
                            f"{round(f.upstream):,} as the flow generated.")
    elif record.get("sets_flow") and \
            row_int(system.get("flowGenerated"), 0) != round(f.upstream):
        system["flowGenerated"] = str(round(f.upstream))
        plan.changes.append(f"The flow generated is now {round(f.upstream):,}.")


# ---------------------------------------------------------------------------
# the plan
# ---------------------------------------------------------------------------

def plan(rbd: Any, answers: Answers, *, anchor: str | None = None,
         parent: int = 0, at: tuple[float, float] | None = None) -> Plan:
    """The model with the pattern placed in it, or changed (`anchor`).

    Members without an id become new blocks: all of them for a pattern made
    from nothing (on level `parent`, near `at`), or the last ones when a line
    or a group is made longer. Raises `PatternError` and changes nothing when
    an answer, the diagram or an input rule stands in the way."""
    from raptor.api.build import _fix_link_counts
    from raptor.core.fileio.builder import sync_counts
    answers = copy.deepcopy(answers)
    answers.span = answers.span or default_span(rbd)
    figures = solve(answers, rbd.rates)
    out = copy.deepcopy(rbd)
    if out.formulas is None:
        out.formulas = {}
    old = copy.deepcopy(_record(out, anchor)) if anchor else None
    result = Plan(out, anchor or "", figures, notes=list(figures.notes))
    record = old or {"kind": answers.kind, "created": [], "added": []}
    new = all(m.id is None for m in answers.members)
    build = topo.Builder(out)
    if new:
        if starter := build.skeleton(answers, parent):
            result.changes.append(f"Replaces the starting block {starter}.")
        record["created"] = [m.id for m in answers.members]
    else:
        _resize(build, answers, record, result)
    shape = topo.find(out, answers.kind, [m.id or 0 for m in answers.members])
    if [m.id for m in answers.members] != shape.members:
        by_id = {m.id: m for m in answers.members}
        answers.members = [by_id[i] for i in shape.members]
        result.figures = figures = solve(answers, rbd.rates)
    if not old:
        build.insert(answers, shape, record)
        result.connected = bool(shape.entry or shape.leaving)
        if answers.own_hierarchy:
            oval = topo.wrap(out, shape, record, answers.kind)
            result.anchor = f"hier:{oval}"
        elif answers.kind == FAULT_ISOLATION:
            result.anchor = f"hier:{record['isolation']}"
        else:
            result.anchor = f"block:{record['added'][0]}"
        result.changes[:0] = _what(out, answers, result, new, record)
    _write(out, answers, figures, topo.find(out, answers.kind, shape.members),
           record, result)
    record["members"] = list(shape.members)
    record["answers"] = answers.scalars()
    record["answers"]["own_hierarchy"] = parse_anchor(result.anchor) != (
        "hier", record.get("isolation")) and result.anchor.startswith("hier")
    if answers.flow_as == "share":
        record["answers"]["shares"] = [m.flow for m in answers.members]
    out.patterns = {**(out.patterns or {}), result.anchor: record}
    _fix_link_counts(out)
    sync_counts(out)
    if new:
        topo.arrange(out, parse_anchor(result.anchor), record, parent, at)
    _check(rbd, out)
    return result


def _what(rbd: Any, a: Answers, result: Plan, new: bool, record: dict) -> list[str]:
    """What placing it adds, a sentence each (the GUI translates them)."""
    n = len(a.members)
    out = [f"Adds {n} new blocks with their links."] if new else []
    if a.kind == FAULT_ISOLATION:
        name = _name(rbd, f"hier:{record['isolation']}")
        out.append(f"Adds the hierarchy {name}: one ordinary block for each section "
                   f"({n}). Each stops the whole line while its section is isolated.")
    else:
        out.append("Adds one ordinary block, Common_Cause, in series after the units.")
    if result.anchor and a.own_hierarchy:
        out.append(f"All of it is in the hierarchy {_name(rbd, result.anchor)}.")
    return out


def _resize(build: topo.Builder, a: Answers, record: dict, result: Plan) -> None:
    """Members added at the end, or taken off it, since the model was read."""
    ids = [m.id for m in a.members if m.id is not None]
    gone = [i for i in record.get("members", []) if i not in ids]
    foreign = [i for i in gone if i not in record["created"]]
    if foreign:
        raise PatternError("Only blocks that the pattern made can be taken out of "
                           "it. Delete the others on the canvas")
    extra = [m for m in a.members if m.id is None]
    if any(m.id is not None for m in a.members[len(a.members) - len(extra):]) and extra:
        raise PatternError("New blocks go at the end")
    if gone:
        build.shorten(a.kind, record, gone)
        result.changes.append(f"Takes out {len(gone)} block(s) at the end.")
    if extra:
        build.extend(a, record, extra)
        record["created"] += [m.id for m in extra if record.get("members")]
        result.changes.append(f"Adds {len(extra)} block(s) at the end: "
                              + _some([m.name for m in extra]) + ".")


def _check(before: Any, after: Any) -> None:
    from raptor.core.input_rules import new_violations, refusal_text
    problems = new_violations(before, after)
    if problems:
        raise PatternError("RAPTOR's input rules refuse this: "
                           + refusal_text(problems, limit=4))


__all__ = ["Key", "Plan", "default_span", "hand_edits", "plan", "read_pattern",
           "read_selection"]
