"""Place, edit and list patterns in a workspace model: what `raptor pattern`
and the MCP tools call. The GUI's dialog uses the same planner directly."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict
from typing import Any

from raptor.api.patterns.answers import (Answers, Law, PatternError,
                                         more_members, new_answers,
                                         shares_of, time_law)
from raptor.api.patterns.model import (Plan, _name, hand_edits, plan,
                                       read_pattern, read_selection)
from raptor.api.patterns.quick import simulate
from raptor.core.fileio.rbdlib import D_EXPO
from raptor.core.fileio.typed import row_int
from raptor.core.patterns import COMMON_CAUSE, FAULT_ISOLATION

#: setting -> the kind it belongs to (None: both)
SETTINGS: dict[str, str | None] = {
    "count": None, "name": None, "node_name": FAULT_ISOLATION, "upstream": None, "flows": None,
    "flow_as": None, "failure_mean": None, "failure_rate": None,
    "repair_mean": None, "repair_rate": None, "repair_sd": None,
    "own_hierarchy": None, "span": None,
    "isolate": FAULT_ISOLATION, "isolate_sd": FAULT_ISOLATION,
    "second_feed": FAULT_ISOLATION, "extra": FAULT_ISOLATION,
    "extra_sd": FAULT_ISOLATION,
    "needed": COMMON_CAUSE, "between": COMMON_CAUSE, "beta": COMMON_CAUSE,
    "restore": COMMON_CAUSE, "restore_sd": COMMON_CAUSE,
}


def mean_from_rate(text: str) -> str:
    """The mean time that is one over a rate, as text: a number stays a
    number, and a saved rate or a formula stays linked."""
    import re
    text = str(text).strip()
    try:
        number = float(text)
    except ValueError:
        inner = re.fullmatch(r"1/\((.*)\)", text) or re.fullmatch(r"1/(@\w+)", text)
        if inner:
            return inner.group(1)
        return f"1/{text}" if re.fullmatch(r"@\w+", text) else f"1/({text})"
    if number <= 0:
        raise PatternError("A rate must be above 0")
    return f"{1 / number:.10g}"


def apply_settings(a: Answers, settings: Mapping[str, Any], *, new: bool) -> None:  # noqa: C901, PLR0912
    """Change `a` by the settings that are given (None means not given)."""
    given = {k: v for k, v in settings.items() if v is not None}
    for key in given:
        if key not in SETTINGS:
            raise PatternError(f"unknown setting {key!r}; use {', '.join(SETTINGS)}")
        if SETTINGS[key] not in (None, a.kind):
            raise PatternError(f"{key} is not used by {a.kind.replace('_', ' ')}")
    for pair in (("failure_mean", "failure_rate"), ("repair_mean", "repair_rate"),
                 ("between", "beta")):
        if all(p in given for p in pair):
            raise PatternError(f"give {pair[0]} or {pair[1]}, not both")
    if "node_name" in given:
        a.node_prefix = str(given["node_name"]).strip()
    if "name" in given and not new:
        a.block_prefix = str(given["name"]).strip()
    if "count" in given and not new:
        more_members(a, int(given["count"]))
    for key in ("isolate", "isolate_sd", "extra", "extra_sd", "between", "beta",
                "restore", "restore_sd", "needed", "upstream", "span"):
        if key in given:
            setattr(a, key, str(given[key]))
    if "second_feed" in given:
        a.second_feed = bool(given["second_feed"])
    elif {"extra", "extra_sd"} & set(given):
        a.second_feed = True
    if "own_hierarchy" in given:
        a.own_hierarchy = bool(given["own_hierarchy"])
    if "beta" in given:
        a.cause = "beta"
    elif "between" in given:
        a.cause = "event"
    _flows(a, given, new)
    _laws(a, given)


def _flows(a: Answers, given: dict[str, Any], new: bool) -> None:
    flow_as = given.get("flow_as")
    if flow_as not in (None, "flow", "share"):
        raise PatternError("flow_as must be 'flow' or 'share'")
    if flow_as and flow_as != a.flow_as and "flows" not in given:
        raise PatternError("give the flows too when you change how they are entered")
    a.flow_as = flow_as or a.flow_as
    if "flows" in given:
        flows = [str(f) for f in given["flows"]]
        if len(flows) not in (1, len(a.members)):
            raise PatternError(f"give one flow for all, or one for each of the "
                               f"{len(a.members)} blocks")
        for m, flow in zip(a.members, flows * (len(a.members) if len(flows) == 1 else 1)):
            m.flow = flow
    elif new and "upstream" in given:
        try:
            total = int(float(a.upstream))
        except ValueError:
            raise PatternError("give the flows too when the upstream flow is a "
                               "expression or a formula") from None
        shares = (shares_of(total, len(a.members)) if a.kind == FAULT_ISOLATION
                  else [total] * len(a.members))
        for m, part in zip(a.members, shares):
            m.flow = str(part)


def _laws(a: Answers, given: dict[str, Any]) -> None:
    life = (str(given["failure_mean"]) if "failure_mean" in given else
            mean_from_rate(given["failure_rate"]) if "failure_rate" in given else None)
    repair = (str(given["repair_mean"]) if "repair_mean" in given else
              mean_from_rate(given["repair_rate"]) if "repair_rate" in given else None)
    for m in a.members:
        if life is not None:
            m.life = Law(D_EXPO, [life])
        if repair is not None or "repair_sd" in given:
            old = m.repair.params
            m.repair = time_law(repair if repair is not None else old[0],
                                str(given.get("repair_sd",
                                              old[1] if len(old) > 1 else 0)))


def block_ids(rbd: Any, selectors: Iterable[str]) -> list[int]:
    from raptor.api.build import BuildError, resolve_element
    out = []
    for selector in selectors:
        try:
            section, row = resolve_element(rbd, selector)
        except BuildError as exc:
            raise PatternError(str(exc)) from exc
        if section != "BLOCK_DATA":
            raise PatternError(f"{selector!r} is not a block")
        out.append(row_int(row.get("ID"), 0))
    return out


def find_pattern(rbd: Any, selector: str) -> str:
    """The anchor for an anchor (`hier:12`) or the anchor element's name."""
    records = getattr(rbd, "patterns", None) or {}
    wanted = str(selector).strip()
    if wanted.lower() in records:
        return wanted.lower()
    hits = [anchor for anchor in records if _name(rbd, anchor) == wanted]
    if len(hits) == 1:
        return hits[0]
    names = ", ".join(f"{_name(rbd, a)} ({a})" for a in records) or "none"
    raise PatternError(f"no pattern {selector!r} in this model (patterns: {names})")


def describe(rbd: Any, anchor: str) -> dict[str, Any]:
    """One pattern as data: what it is, its answers and its blocks."""
    record = rbd.patterns[anchor]
    out: dict[str, Any] = {"pattern": anchor, "name": _name(rbd, anchor),
                           "kind": record["kind"]}
    try:
        a = read_pattern(rbd, anchor)
    except PatternError as exc:
        return {**out, "blocks": [], "answers": record["answers"],
                "hand_edits": [], "problem": str(exc)}
    return {**out, "blocks": [m.name for m in a.members],
            "answers": a.scalars(), "hand_edits": hand_edits(rbd, anchor),
            "problem": None}


def list_patterns(workspace: Any, model_id: str) -> dict[str, Any]:
    rbd = workspace.get(model_id).rbd
    rows = [describe(rbd, anchor) for anchor in getattr(rbd, "patterns", None) or {}]
    return {"patterns": rows, "count": len(rows)}


def _result(p: Plan, *, preview: bool, runs: int, seed: int,
            edits: list[str]) -> dict[str, Any]:
    f = p.figures
    sim = None
    if runs:
        q = simulate(p, runs=runs, seed=seed)
        sim = {**{k: v for k, v in asdict(q).items() if k != "hand"},
               "lost": q.lost, "hand_agrees": q.hand_agrees()}
    return {**{k: v for k, v in describe(p.model, p.anchor).items()
               if k in ("pattern", "name", "kind", "blocks")},
            "preview": preview, "connected": p.connected, "changes": p.changes,
            "notes": p.notes, "replaced_hand_edits": edits,
            "full_flow": f.full, "hand_lost_flow": f.hand,
            "no_hand_reason": f.no_hand or None, "simulation": sim}


def _commit(workspace: Any, model_id: str, p: Plan) -> None:
    rbd = workspace.get(model_id).rbd
    rbd.sections.clear()
    rbd.sections.update(p.model.sections)
    for name in ("counts", "formulas", "patterns", "tags"):
        setattr(rbd, name, getattr(p.model, name))
    from raptor.core.run_experiment import with_system_row
    if rbd.experiment:
        rbd.experiment = with_system_row(rbd.experiment,
                                         rbd.sections["SYSTEM_DATA"].rows[0])
    workspace.save(model_id)


def place(workspace: Any, model_id: str, kind: str,
          blocks: Iterable[str] | None = None,
          settings: Mapping[str, Any] | None = None, *, parent: int = 0,
          preview: bool = False, runs: int = 0, seed: int = 1) -> dict[str, Any]:
    """Place a pattern on `blocks`, or on new blocks when there are none."""
    rbd = workspace.get(model_id).rbd
    settings = dict(settings or {})
    chosen = list(blocks or ())
    if chosen:
        if settings.get("name") is not None:
            raise PatternError("name is for new blocks")
        a = read_selection(rbd, kind, block_ids(rbd, chosen))
    else:
        count = settings.get("count")
        a = new_answers(kind, int(count) if count is not None else None,
                        name=settings.get("name"))
    apply_settings(a, settings, new=not chosen)
    p = plan(rbd, a, parent=parent)
    result = _result(p, preview=preview, runs=runs, seed=seed, edits=[])
    if not preview:
        _commit(workspace, model_id, p)
    return result


def edit(workspace: Any, model_id: str, pattern: str,
         settings: Mapping[str, Any], *, overwrite: bool = False,
         preview: bool = False, runs: int = 0, seed: int = 1) -> dict[str, Any]:
    """Change a pattern's answers. Cells changed by hand since are replaced
    only with `overwrite`."""
    rbd = workspace.get(model_id).rbd
    anchor = find_pattern(rbd, pattern)
    if settings.get("own_hierarchy") is not None:
        raise PatternError("own_hierarchy is set when a pattern is placed")
    a = read_pattern(rbd, anchor)
    edits = hand_edits(rbd, anchor)
    if edits and not (overwrite or preview):
        raise PatternError(
            "these values were changed by hand since the pattern set them: "
            + "; ".join(edits) + ". Editing the pattern replaces them: pass "
            "overwrite to go on")
    apply_settings(a, settings, new=False)
    p = plan(rbd, a, anchor=anchor)
    result = _result(p, preview=preview, runs=runs, seed=seed, edits=edits)
    if not preview:
        _commit(workspace, model_id, p)
    return result


def text(result: Mapping[str, Any]) -> list[str]:
    """A result in lines, for the command line and MCP."""
    lines = [*result["changes"]]
    lines += [f"Replaces: {edit}" for edit in result["replaced_hand_edits"]]
    lines += [f"Note: {note}" for note in result["notes"]]
    if not result["connected"]:
        lines.append(f"{result['name']} is not connected yet: link it into the diagram.")
    full = result["full_flow"]
    if (s := result["simulation"]) is not None and not s["with_ci"] > 0:
        lines.append("Nothing failed in the quick simulation: use longer runs "
                     "(span) or more of them.")
    elif s is not None:
        effect = "takes" if s["change"] < 0 else "adds"
        lines += [
            f"The pattern {effect} {abs(s['change']):.4g} ± {s['change_ci']:.2g} "
            f"{'off' if s['change'] < 0 else 'to'} the mean flow, of {full:,} "
            f"(95 % interval, {s['runs']:,} runs from new, seed {s['seed']}).",
            f"Mean flow {s['with_pattern']:.6g} ± {s['with_ci']:.2g} with it, "
            f"{s['without']:.6g} ± {s['without_ci']:.2g} without it."]
    if result["hand_lost_flow"] is not None:
        lines.append(f"Lost flow by hand, in the long run: {result['hand_lost_flow']:.4g} "
                     f"of {full:,}.")
    elif result["no_hand_reason"]:
        lines.append(f"No figure by hand: {result['no_hand_reason']}.")
    return lines
