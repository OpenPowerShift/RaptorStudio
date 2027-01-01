"""All phases, the mission phases, or the non-mission phases.

One vocabulary for every surface that takes a phase scope (the window's
Phases control, `raptor explain --scope`, the MCP tools), and one run's
figures restricted to a scope.

`scoped_row` and `scoped_report` give a run's row for a scope, worked out
from the split the engine records (`raptor.core.engine.phase_split`) by the
same rules as the whole run's. A figure that has no value for part of a run
is None there: never the whole run's number under a Mission heading.
"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Mapping
from types import SimpleNamespace
from typing import Any

from raptor.core.engine.phase_split import MISSION, NON_MISSION, PhaseFigures

ALL = "all"
SCOPES = (ALL, MISSION, NON_MISSION)

#: The control's words for each scope.
LABELS = {ALL: "All phases", MISSION: "Mission", NON_MISSION: "Non-mission"}

RUN_AGAIN = ("this run was made before results were split by phase: "
             "run it again to get it")
NOT_SPLIT = ("needs a phased model with both mission and non-mission phases: "
             "in this run every phase is of one kind")
RELIABILITY_REASON = ("Reliability counts missions completed without a failure, "
                      "so it has no value for the non-mission phases.")


def normalise(scope: str | None) -> str:
    """A scope from what a caller gave. Raises ValueError naming the choices."""
    value = str(scope or ALL).strip().lower().replace("_", "-")
    if value not in SCOPES:
        raise ValueError(f"scope must be one of {', '.join(SCOPES)}; got {scope!r}")
    return value


def figures_of(row: Any, scope: str) -> PhaseFigures | None:
    """One run's recorded figures for `scope`, from a report row or its dict."""
    split = (row.get("phase_split") if isinstance(row, Mapping)
             else getattr(row, "phase_split", None))
    found = split.get(scope) if isinstance(split, Mapping) else None
    if isinstance(found, Mapping):
        known = {f.name for f in dataclasses.fields(PhaseFigures)}
        return PhaseFigures(**{k: v for k, v in found.items() if k in known})
    return found


def split_dict(row: Any) -> dict[str, dict[str, Any]] | None:
    """A row's split as plain JSON values, for `per_run.json`."""
    split = getattr(row, "phase_split", None)
    if not split:
        return None
    return {scope: (dict(found) if isinstance(found, Mapping)
                    else dataclasses.asdict(found))
            for scope, found in split.items()}


def has_split(rows: Iterable[Any]) -> bool:
    """Whether the runs were recorded with their figures by phase."""
    return any(figures_of(row, MISSION) is not None for row in rows)


def _mean_time(total: float, count: int, auto_stopped: bool) -> float | None:
    """A mean duration; a run stopped before its failure count leaves its
    last period unfinished, so Raptor 7 divides by one less there."""
    if auto_stopped:
        count -= 1
    return total / count if count > 0 else None


def _ratio(num: float, den: float) -> float | None:
    return num / den if den > 0 else None


def run_figures(f: PhaseFigures, generated: float | None = None) -> dict[str, Any]:
    """The run figures that can be worked out for one kind of phase, by the
    rules of `reporting.build_run_report_data`."""
    up = f.green_time + f.yellow_time
    total = up + f.red_time
    jobs = f.component_failures + f.pms
    mmtu = _mean_time(f.repair_time, f.repairs, f.auto_stopped_repairs)
    mmts = _mean_time(f.pm_time, f.pms, f.auto_stopped_pms)
    weights = [(mean, count) for mean, count in
               ((mmtu, f.repairs - f.auto_stopped_repairs),
                (mmts, f.pms - f.auto_stopped_pms)) if mean is not None]
    out: dict[str, Any] = {
        "availability": _ratio(up, total),
        "operational_availability": _ratio(up, total),
        # no failure: the up time is a lower bound, not a measured mean
        "mtbde": (up / f.failures if f.failures else up or None),
        "mdt": _mean_time(f.red_time, f.outages, f.auto_stopped),
        "mtbm": (up / jobs if jobs else up) or None,
        "mtbmu": (up / f.component_failures if f.component_failures else up) or None,
        "mtbms": up / f.pms if f.pms and up else None,
        "mmt": (sum(mean * count for mean, count in weights)
                / sum(count for _mean, count in weights) if weights else None),
        "mmtu": mmtu, "mmts": mmts,
        "num_system_failures": f.failures,
        "num_component_failures": f.component_failures,
        "num_component_cms": f.repairs,
        "num_component_pms": f.pms,
        "green_percent": 100.0 * f.green_time / total if total > 0 else None,
        "yellow_percent": 100.0 * f.yellow_time / total if total > 0 else None,
        "red_percent": 100.0 * f.red_time / total if total > 0 else None,
        "inherent_availability": _ratio(up, up + f.red_corrective_time),
        "achieved_availability": _ratio(
            up, up + f.red_corrective_time + f.red_pm_time),
        "mtbf_total": _ratio(total, f.component_failures),
        "mtbe_total": _ratio(total, f.failures),
        "total_time": total, "uptime": up, "downtime": f.red_time,
    }
    out.update({name: getattr(f, name) for name in (
        "red_corrective_time", "red_pm_time", "red_logistics_time",
        "red_done_time", "red_other_time")})
    if f.delivered is not None:
        flow = _ratio(f.delivered, total)
        out.update({
            "units_produced": f.delivered,
            "mean_flow": flow,
            "mean_capacity": _ratio(f.capacity or 0.0, total),
            "capacity_weighted_availability": (
                flow / generated if generated and flow is not None else None),
            "lost_flow": (generated - flow
                          if generated and flow is not None else None),
        })
    return out


#: What a scoped row keeps of the whole run's: what the run was, not a figure.
_CONTEXT = ("run_number", "ending_sim_time", "stats_start_time", "has_phases")
#: Mission figures of the whole run, so the same under Mission.
_MISSION_FIGURES = ("reliability", "conditional_reliability", "dependability",
                    "missions_attempted")


def scoped_row(row: Mapping[str, Any], scope: str) -> dict[str, Any]:
    """One run's `per_run.json` row for `scope`; the row itself for all
    phases. Raises ValueError for a run without the split."""
    scope = normalise(scope)
    if scope == ALL:
        return dict(row)
    f = figures_of(row, scope)
    if f is None:
        raise ValueError(RUN_AGAIN)
    generated = _generated(row)
    keep = _CONTEXT + (_MISSION_FIGURES if scope == MISSION else ())
    figures = run_figures(f, generated)
    return {**{key: None for key in row if key not in ("phase_split",)},
            **{key: row[key] for key in keep if key in row}, **figures,
            "mtbde_censored": f.failures == 0,
            "mtbm_censored": f.component_failures + f.pms == 0,
            "mtbmu_censored": f.component_failures == 0,
            "phase_scope": scope}


def _generated(row: Mapping[str, Any]) -> float | None:
    """The flow the model generates, from a run's capacity figures."""
    flow, lost = row.get("mean_flow"), row.get("lost_flow")
    return None if flow is None or lost is None else flow + lost


def scoped_report(rd: Any, scope: str) -> Any:
    """One run's report row for `scope`, for the Overview and the tables
    that read report rows; the row itself for all phases."""
    scope = normalise(scope)
    if scope == ALL:
        return rd
    f = figures_of(rd, scope)
    if f is None:
        raise ValueError(RUN_AGAIN)
    cap = getattr(rd, "capacity", None)
    generated = float(cap.flow_generated) if cap is not None else None
    values = run_figures(f, generated)
    fields: dict[str, Any] = {key: None for key in vars(rd)}
    fields.update({key: getattr(rd, key) for key in _CONTEXT if hasattr(rd, key)})
    if scope == MISSION:
        fields.update({key: getattr(rd, key) for key in _MISSION_FIGURES
                       if hasattr(rd, key)})
    fields.update(values)
    fields.update(
        mtbde_suspected=f.failures == 0,
        mtbm_suspected=f.component_failures + f.pms == 0,
        mtbmu_suspected=f.component_failures == 0,
        phase_scope=scope)
    if cap is not None and f.delivered is not None:
        fields["capacity"] = SimpleNamespace(
            units_produced=f.delivered, flow_generated=cap.flow_generated,
            system_node_id=cap.system_node_id,
            nodes={cap.system_node_id: SimpleNamespace(
                ave_flow=values["mean_flow"], ave_cap=values["mean_capacity"])})
    return SimpleNamespace(**fields)


def scoped_rows(rows: Iterable[Mapping[str, Any]], scope: str
                ) -> list[dict[str, Any]]:
    """Every run's `scoped_row`."""
    return [scoped_row(row, scope) for row in rows]


def facts(rows: Iterable[Any], scope: str) -> dict[str, Any]:
    """What a scope leaves out, from the runs' own figures: an attribution's
    ``phase_scope`` without the phases' names, for a run made without one."""
    red = {MISSION: 0.0, NON_MISSION: 0.0}
    time = dict(red)
    for row in rows:
        for kind in red:
            f = figures_of(row, kind)
            if f is not None:
                red[kind] += f.red_time
                time[kind] += f.green_time + f.yellow_time + f.red_time
    whole = sum(red.values())
    return {"scope": scope, "phases": [], "excluded": [],
            "excluded_share": 1.0 - red[scope] / whole if whole > 0 else 0.0,
            "availability": (1.0 - red[scope] / time[scope]
                             if time[scope] > 0 else None),
            "carried_share": 0.0, "ran_on_share": 0.0}


def part_text(share: float) -> str:
    """A share of a whole as a percentage that reads "100 %" only when it is
    the whole: "> 99.9 %" for 0.9997."""
    from raptor.api.insight.axes import pct
    text = pct(share)
    return "> 99.9 %" if text == "100 %" and share < 1.0 - 1e-9 else text


def note(found: Mapping[str, Any] | None) -> str:
    """What a scope (its ``phase_scope`` facts) leaves out, as a sentence:
    "Mission phases only: excludes Winter, a non-mission phase holding 66.5 %
    of all downtime." Empty for all phases."""
    if not found:
        return ""
    scope = found.get("scope") or MISSION
    other = LABELS[NON_MISSION if scope == MISSION else MISSION].lower()
    share = part_text(float(found.get("excluded_share") or 0.0))
    names = [str(name) for name in found.get("excluded") or []]
    head = f"{LABELS[scope]} phases only: excludes"
    if len(names) == 1:
        return f"{head} {names[0]}, a {other} phase holding {share} of all downtime."
    listed = f"{', '.join(names)}, " if names else "the "
    return f"{head} {listed}{other} phases holding {share} of all downtime."


#: The whole run's words in a chart's text, and what each becomes in a scope
#: ("%s" is the scope).
_WORDS = tuple((re.compile(plain), form) for plain, form in (
    (r"\bsystem outages\b", "%s-phase outages"),
    (r"\bsystem downtime\b", "%s-phase downtime"),
    (r"(?<!-phase )\boutages started\b", "%s-phase outages started"),
    (r"\bshare of downtime\b", "share of %s-phase downtime"),
    (r"\bof all downtime\b", "of all %s-phase downtime"),
    (r"\bThe system never went down\b(?! in the )",
     "The system never went down in the %s phases")))


def reword(text: str, scope: str) -> str:
    """`text`, written about the whole run, about one kind of phase."""
    if not text or scope == ALL:
        return text
    for plain, form in _WORDS:
        text = plain.sub(form % scope, text)
    return text
