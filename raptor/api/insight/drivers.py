"""Reading a stored attribution: the downtime drivers, in words and numbers."""
from __future__ import annotations
from raptor.api.insight.axes import pct

import json
import math
from typing import Any

from raptor.api.insight.attribution import CAUSE_LABELS
from raptor.api.workspace import RunArtefactsError
from raptor.api.run_needs import how


class NoAttribution(RunArtefactsError):
    """The run was made without downtime attribution."""


def read(workspace: Any, run_id: str) -> dict[str, Any]:
    """The run's stored attribution. Raises `NoAttribution` when it has none."""
    from raptor.api.run import run_dir
    path = run_dir(workspace, run_id) / "attribution.json"
    if not path.is_file():
        summary = run_dir(workspace, run_id) / "summary.json"
        try:
            skipped = json.loads(summary.read_text()).get("attribution_skipped")
        except (OSError, ValueError):
            skipped = None
        if skipped:       # asked for, but the batch was stopped first
            raise NoAttribution(f"run {run_id!r}: {skipped}")
        raise NoAttribution(
            f"run {run_id!r} has no downtime attribution: {how('attribution')}")
    return json.loads(path.read_text())


def with_outages(workspace: Any, run_id: str,
                 attribution: dict[str, Any] | None) -> dict[str, Any] | None:
    """`attribution` with the run's per-run outage record attached, as the
    window does: the run stores it apart (outages.json), so the ensemble
    ribbon drawn from MCP or the command line was always empty."""
    if attribution is None or attribution.get("outages"):
        return attribution
    from raptor.api.run import run_dir
    path = run_dir(workspace, run_id) / "outages.json"
    if not path.is_file():
        return attribution
    try:
        return {**attribution, "outages": json.loads(path.read_text())}
    except (OSError, ValueError):
        return attribution


def periods(workspace: Any, run_id: str, length: float | None = None, *,
            offset: float = 0.0, below: float | None = None,
            partial: str = "drop", rows: bool = False) -> dict[str, Any]:
    """Availability period by period for a run made with attribution.
    `length` defaults to a year when the model's unit measures time.

    With capacity analysis the summary also has ``capacity``: the same
    statistics for delivered capacity fraction (energy delivered /
    flow generated x period), from the run's capacity sink.  `rows` adds
    ``rows``, one entry per (run, period), for an export."""
    from raptor.api.insight.periods import PeriodSpec, period_summary, year_length
    from raptor.api.run import run_dir
    if below is not None and not (isinstance(below, (int, float))
                                  and not isinstance(below, bool)
                                  and 0.0 <= below <= 1.0):
        # 1.5 read as "100 % of periods fall below 150 %"
        raise ValueError(f"below is an availability, 0 to 1 (e.g. 0.97); got {below!r}")
    attribution = read(workspace, run_id)
    units = str(attribution.get("units") or "")
    if length is None:
        length = year_length(units)
        if length is None:
            raise ValueError(
                f"the model's unit is {units or 'not set'}, which has no years: give the period length in that unit")
    path = run_dir(workspace, run_id) / "outages.json"
    if not path.is_file():
        raise NoAttribution(
            f"run {run_id!r} kept no outage intervals (too many to store); use fewer runs")
    generated = float((attribution.get("capacity") or {}).get("generated") or 0.0)
    sinks = None
    sink_path = run_dir(workspace, run_id) / "capacity.txt"
    if generated > 0 and sink_path.is_file():
        from raptor.api.series import parse_capacity_runs
        sinks = parse_capacity_runs(sink_path.read_text())
    summary = period_summary(
        json.loads(path.read_text()),
        PeriodSpec(float(length), float(offset), partial),  # type: ignore[arg-type]
        capacity_runs=sinks, generated=generated, threshold=below, rows=rows,
        units=units)
    summary["run_id"] = run_id
    return summary


#: The values `scope` takes: every phase (the default), or the mission
#: phases alone.
SCOPES = ("all", "mission")


def mission_note(attribution: dict[str, Any]) -> str:
    """What a mission-only view leaves out, as a sentence (C4): "Mission
    phases only: excludes Winter, a non-mission phase holding 66.5 % of all
    downtime." Empty for an attribution that is not scoped."""
    scope = attribution.get("phase_scope") or {}
    excluded = list(scope.get("excluded") or [])
    if not excluded:
        return ""
    share = _pct(float(scope.get("excluded_share") or 0.0))
    if len(excluded) == 1:
        return (f"Mission phases only: excludes {excluded[0]}, a non-mission "
                f"phase holding {share} of all downtime.")
    return (f"Mission phases only: excludes {', '.join(excluded)}, non-mission "
            f"phases holding {share} of all downtime.")


def scoped(attribution: dict[str, Any], scope: str | None) -> dict[str, Any]:
    """`attribution` for `scope`: unchanged for ``"all"`` (or None), the
    mission phases alone for ``"mission"`` (C4): elements, causes and the
    system totals then count mission-phase time only, and ``phase_scope``
    says what was left out. What has no per-phase form (outage sequences
    and durations, the hierarchy roll-up, lost capacity, the outage record)
    is left out, so no chart can mix the two scopes. Raises ValueError for
    a model with no non-mission phase and `NoAttribution` for a run stored
    before the mission view existed."""
    if scope in (None, "", "all"):
        return attribution
    if scope != "mission":
        raise ValueError(f"scope must be one of {', '.join(SCOPES)}; got {scope!r}")
    mission = attribution.get("mission")
    if not mission:
        if not any(row.get("mission") is False
                   for row in attribution.get("phases") or []):
            raise ValueError(
                "scope='mission' needs a phased model with a non-mission phase: "
                "every phase of this run counts toward the mission already")
        raise NoAttribution(
            "this run was attributed before the mission-only view existed: "
            "run it again to get it")
    keep = {key: value for key, value in attribution.items()
            if key not in ("sequences", "outage_durations", "hierarchies",
                           "tags", "tag_within", "capacity", "outages")}
    return {**keep, "elements": mission["elements"], "system": mission["system"],
            "causes": mission["causes"],
            "runs_with_outage": mission["runs_with_outage"],
            "phase_scope": {"scope": "mission", "phases": mission["phases"],
                            "excluded": mission["excluded"],
                            "excluded_share": mission["excluded_share"],
                            "availability": mission["availability"]}}


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{pct(x)}"


def top(attribution: dict[str, Any], n: int = 10) -> list[dict[str, Any]]:
    rows = [e for e in attribution["elements"] if (e["red_time"]["mean"] or 0) > 0]
    rows.sort(key=lambda e: (-(e["dtci"]["mean"] or 0.0), e["name"]))
    return rows[:n]


def is_system(row: dict[str, Any]) -> bool:
    """The "(no single element)" row: downtime no element started."""
    return str(row.get("kind", "")).lower() == "system"


def chain_text(seq: dict[str, Any]) -> str:
    """One outage sequence in words. Two elements handing the outage back
    and forth read as that, not as six arrows: "A (hands-on repair) and
    B (hands-on repair) in turn, 5 hand-overs"."""
    steps = [f"{s['element']} ({CAUSE_LABELS.get(s['cause'], s['cause']).lower()})"
             for s in seq.get("steps") or []]
    more = float(seq.get("more_steps") or 0.0)
    if not steps:
        return "(unknown)"
    alternating = (len(steps) >= 3 and len(set(steps)) == 2
                   and all(steps[i] == steps[i - 2] for i in range(2, len(steps))))
    if alternating:
        handovers = len(steps) - 1 + more
        text = (f"{steps[0]} and {steps[1]} in turn, "
                f"{'about ' if more else ''}{handovers:,.0f} hand-overs")
        return text
    text = " -> ".join(steps)
    if more:
        text += f" -> … ({more:,.0f} more step{'s' if round(more) != 1 else ''} on average)"
    return text


def system_label(attribution: dict[str, Any]) -> str:
    """The "(no single element)" row's name in a short list."""
    if not attribution.get("phase_scope") and any(
            row.get("mission") is False and row.get("share_of_downtime")
            for row in attribution.get("phases") or []):
        return "(non-mission phase)"
    return "(no single element)"


def system_sentence(attribution: dict[str, Any], share: float) -> str:
    """What the "(no single element)" downtime is, in words: a phased car
    wash spent 93 % of its downtime in a non-mission phase and the Story
    counted "(no single element)" as an element whose outages were "other"."""
    idle = [row["name"] for row in attribution.get("phases") or []
            if row.get("mission") is False and (row.get("down") or row.get("share_of_downtime"))
            and not attribution.get("phase_scope")]     # left out of a mission view
    if idle:
        return (f"{_pct(share)} of system downtime is time in a non-mission phase "
                f"({', '.join(idle)}), counted as down by design, not a failure.")
    return (f"{_pct(share)} of system downtime is not started by any one element "
            "(a phase change or a node, not a block failure).")


def _agree(count: int, noun: str = "element") -> str:
    """'1 element causes', '2 elements cause'."""
    return f"{count} {noun} causes" if count == 1 else f"{count} {noun}s cause"


#: The smallest share a driver caption names beside the lead (C17).
MATERIAL_SHARE = 0.01


def lead_reason(rbd: Any, attribution: dict[str, Any]) -> str | None:
    """Why the top driver was still down when its runs ended (its spare
    pool ran dry, it has no repair, it is an event), from the model: the
    Story's advice sentence (`still_down_reason`), or None when the top
    driver's main cause is something else or the model does not say."""
    lead = next((e for e in top(attribution, 3) if not is_system(e)), None)
    if lead is None or lead.get("main_cause") != "done" or rbd is None:
        return None
    from raptor.api.advisor.context import ModelContext
    from raptor.api.advisor.rules_run.drivers import still_down_reason
    return still_down_reason(ModelContext(rbd), lead)


def stored_lead_reason(workspace: Any, run_id: str,
                       attribution: dict[str, Any]) -> str | None:
    """`lead_reason` for a stored run, from its model while that is open."""
    from raptor.api.run import run_dir
    from raptor.api.run_tables import read_summary
    try:
        summary = read_summary(run_dir(workspace, run_id), run_id) or {}
        rbd = workspace.get(summary["model_id"]).rbd
    except Exception:  # noqa: BLE001 - the model is closed: no reason to give
        return None
    return lead_reason(rbd, attribution)


def _lead_tail(lead: dict[str, Any], why: str | None) -> str:
    """The sentence after the driver list: what the lead's time went on."""
    cause = CAUSE_LABELS.get(lead["main_cause"] or "", "").lower()
    lead_share = lead["causes"].get(lead["main_cause"], 0) if cause else 0
    tail = ""
    if lead["main_cause"] == "done":
        # a noun for the sentence: "is still down when the run ended"
        # read as the downtime itself being down
        cause = "time " + cause
    if cause and lead_share >= 0.995:
        tail = f" All of {lead['name']}'s downtime is {cause}."
    elif cause:
        # the share's denominator is the lead's own downtime (C11)
        tail = (f" {lead['name']}'s outages are mostly {cause} "
                f"({_pct(lead_share)} of its own downtime).")
    if why and lead["main_cause"] == "done" and tail:
        # why it was still down, beside the number (C5)
        tail += f" {why}"
    return tail


def _short_of_all(share: float) -> str:
    """`_pct` with the digits it takes not to read "100 %" beside a rest
    that is named (#699)."""
    from raptor.api.insight.axes import pct
    digits = 3
    while digits < 8 and pct(share, digits) == "100 %" and share < 1.0:
        digits += 1
    return pct(share, digits)


def caption(attribution: dict[str, Any], why: str | None = None) -> str:
    """One sentence a report can quote. `why` (`lead_reason`) follows the
    top driver when it was still down at the end of its runs (C5)."""
    drivers = top(attribution, 3)
    if not drivers and attribution.get("phase_scope"):
        return (f"No system downtime in the mission phases in "
                f"{attribution['runs']:,} runs. {mission_note(attribution)}")
    if not drivers:
        if (attribution.get("system") or {}).get("outages", {}).get("mean"):
            # an event-only model: a failure with no down time (the Story
            # said "No system outage" beside "1 system failure")
            return (f"No down time was recorded in {attribution['runs']:,} runs "
                    "(the model has no run length, so a failure takes no time).")
        return f"No system outage occurred in {attribution['runs']:,} runs."
    elements = [e for e in drivers if not is_system(e)]
    # a contributor under the materiality floor is noise, not a driver: the
    # lead is always named, the rest only from 1 % (C17)
    elements = elements[:1] + [e for e in elements[1:]
                               if (e["dtci"]["mean"] or 0.0) >= MATERIAL_SHARE]
    system = sum(e["dtci"]["mean"] or 0.0 for e in drivers if is_system(e))
    unattributed = sum(e["dtci"]["mean"] or 0.0
                       for e in attribution.get("elements") or [] if is_system(e))
    parts = []
    if elements:
        share = sum(e["dtci"]["mean"] or 0.0 for e in elements)
        names = ", ".join(f"{e['name']} {_pct(e['dtci']['mean'])}" for e in elements)
        # what the named ones leave, so the sentence adds up to 100 %
        others = 1.0 - share - unattributed
        whole = _pct(share)
        if others > 0 and _pct(others) != _pct(0.0):
            names += f"; others {_pct(others)}"
            whole = _short_of_all(share)
        tail = _lead_tail(elements[0], why)
        of = ("mission-phase downtime" if attribution.get("phase_scope")
              else "system downtime")
        parts.append(f"{_agree(len(elements))} {whole} of {of}: "
                     f"{names}.{tail}")
    if system > 0:
        parts.insert(0 if system >= 0.5 else len(parts),
                     system_sentence(attribution, system))
    note = mission_note(attribution)
    if note:
        parts.append(note)
    return " ".join(parts)


def text_lines(attribution: dict[str, Any], n: int = 10,
               why: str | None = None) -> list[str]:
    """The drivers as a plain-text table."""
    units = attribution.get("units") or ""
    system = attribution["system"]
    lines = [caption(attribution, why), ""]
    red, outs = system["red_time"]["mean"], system["outages"]["mean"]
    runs = attribution["runs"]
    lines.append(f"System down {red:,.4g} {units} a run in {outs:,.3g} outages "
                 f"({runs:,} run{'s' if runs != 1 else ''})".replace("  ", " "))
    by_cause = sorted(attribution["causes"].items(), key=lambda kv: -kv[1])
    if by_cause:
        lines.append("By cause: " + ", ".join(
            f"{CAUSE_LABELS[c].lower()} {_pct(v)}" for c, v in by_cause))
    rows = top(attribution, n)
    if rows:        # no header over an empty table when nothing went down
        lines.append("")
        lines.append(f"{'Element':<22}{'Downtime':>10}{'±':>11}{'Outages':>10}"
                     f"{'Failures':>10}  Main cause")
    for e in rows:
        sem = e["dtci"]["sem"]
        lines.append(
            f"{e['name'][:21]:<22}{_pct(e['dtci']['mean']):>10}"
            f"{(_pct(sem) if sem is not None else ''):>11}{_pct(e['deci']['mean']):>10}"
            f"{_pct(e['fci']['mean']):>10}  "
            f"{CAUSE_LABELS.get(e['main_cause'] or '', '')}")
    sequences = attribution.get("sequences") or []
    if sequences:
        lines += ["", "What the outages look like (share of downtime; each arrow is "
                      "the next thing that kept the system down):"]
        for seq in sequences[:5]:
            lines.append(f"  {_pct(seq['share']):>7}  {chain_text(seq)}")
    if attribution.get("hierarchies"):
        lines += [""] + hierarchy_lines(attribution, n)
    if attribution.get("phases"):
        lines += [""] + phase_lines(attribution)
    capacity = attribution.get("capacity")
    if capacity:
        from raptor.api.insight.capacity_attribution import text_lines as capacity_lines
        lines += [""] + capacity_lines(capacity, n)
    return lines


#: The keys of a summary statistic kept by `compact`: enough to quote a
#: mean with its interval and say how many runs it rests on.
SUMMARY_STAT = ("mean", "sem", "n")


def _is_stat(value: Any) -> bool:
    return isinstance(value, dict) and "mean" in value and "sem" in value


def _round(value: Any, digits: int = 6) -> Any:
    if isinstance(value, float) and math.isfinite(value) and value != 0.0:
        return float(f"{value:.{digits}g}")
    return value


def compact(value: Any, top: int = 10) -> Any:
    """`value` (an attribution, or part of one) for a reader rather than a
    store: each statistic cut to `SUMMARY_STAT`, floats to six significant
    figures, and the ranked lists (outage sequences, lost-capacity elements)
    to their first `top`. The numbers kept are unchanged apart from rounding."""
    if _is_stat(value):
        return {k: _round(value[k]) for k in SUMMARY_STAT if k in value}
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in ("sequences", "elements") and isinstance(item, list):
                item = item[:top]
            out[key] = compact(item, top)
        return out
    if isinstance(value, list):
        return [compact(item, top) for item in value]
    return _round(value)


def ranked_hierarchies(attribution: dict[str, Any]) -> list[dict[str, Any]]:
    """The hierarchy rows, largest share of system downtime first or, with
    capacity analysis, largest lost capacity first (then downtime), as the
    Story and Recommend rank elements. Each row then also gets
    `lost_capacity` (flow x time a run) and `lost_capacity_share`, as the element rows have. Their `sem` is None: a
    run stores the errors of the elements, which are not independent, so
    they cannot be added up."""
    from raptor.api.insight import hierarchy as hier
    rows = list(attribution.get("hierarchies") or [])
    lost_energy = (attribution.get("capacity") or {}).get("lost_energy") or {}
    if not float(lost_energy.get("mean") or 0.0) > 0:
        return rows
    out = []
    for row in rows:
        lost, share, _causes = hier.lost_capacity(attribution, row)
        n = lost_energy.get("n")
        out.append({**row, "lost_capacity": {"mean": lost, "sem": None, "n": n},
                    "lost_capacity_share": {"mean": share, "sem": None, "n": n}})
    out.sort(key=lambda r: (-r["lost_capacity_share"]["mean"],
                            -float((r.get("dtci") or {}).get("mean") or 0.0)))
    return out


def hierarchy_lines(attribution: dict[str, Any], n: int = 10) -> list[str]:
    """Each hierarchy's share of downtime: the outages started by anything
    inside it, at any depth, pooled over the runs (so ± is its own).  With
    capacity analysis a "Lost cap." column gives its share of the lost flow:
    in a parallel farm no turbine takes the system down, so its downtime
    share is 0 while it loses most of the energy."""
    capacity = (attribution.get("capacity") or {})
    lost_total = float((capacity.get("lost_energy") or {}).get("mean") or 0.0)
    head = (f"{'Hierarchy':<22}{'Downtime':>10}{'±':>11}"
            + (f"{'Lost cap.':>11}" if lost_total > 0 else "")
            + f"{'In/Started':>11}  Main cause")
    lines = ["By hierarchy (everything inside it, at any depth):", head]
    for row in ranked_hierarchies(attribution)[:n]:
        sem = row["dtci"]["sem"]
        indent = "  " * max(0, int(row.get("depth") or 1) - 1)
        starters = int(row.get("starter_count", row.get("elements") or 0))
        members = row.get("member_count")
        inside = (f"{int(members)}/{starters}" if members is not None
                  else str(starters))
        lost = (f"{_pct(row['lost_capacity_share']['mean']):>11}"
                if lost_total > 0 else "")
        lines.append(f"{(indent + row['name'])[:21]:<22}{_pct(row['dtci']['mean']):>10}"
                     f"{(_pct(sem) if sem is not None else ''):>11}{lost}{inside:>11}  "
                     f"{CAUSE_LABELS.get(row['main_cause'] or '', '')}")
    if lost_total > 0 and not any(
            float((row.get("dtci") or {}).get("mean") or 0.0)
            for row in attribution.get("hierarchies") or []):
        lines.append("(No hierarchy takes the system down; Lost cap. is "
                     "each one's share of the lost flow, largest first.)")
    return lines


def phase_lines(attribution: dict[str, Any]) -> list[str]:
    """Downtime by mission phase: availability in each phase, its share of
    the downtime and the element that starts most of it."""
    units = attribution.get("units") or ""
    lines = ["Downtime by phase:",
             f"{'Phase':<24}{'Mission':>8}{'Time':>12}{'Down':>10}{'Avail.':>10}"
             f"{'Share':>8}  Main driver"]
    for row in attribution.get("phases") or []:
        mission = {True: "yes", False: "no"}.get(row.get("mission"), "")
        driver = row["drivers"][0] if row.get("drivers") else None
        lead = f"{driver['name']} ({_pct(driver['share'])})" if driver else ""
        lines.append(
            f"{row['name'][:23]:<24}{mission:>8}"
            f"{row['time']['mean'] or 0.0:>12,.4g}{row['red_time']['mean'] or 0.0:>10,.4g}"
            f"{_avail(row['availability']):>10}{_pct(row['share_of_downtime']):>8}  {lead}")
    lines.append(f"(time and down time are means per run, in {units or 'model units'})")
    return lines


def _below_line(pooled: dict[str, Any], summary: dict[str, Any]) -> list[str]:
    """The share of periods under the threshold with its Wilson interval,
    and what that interval takes for granted; [] without a threshold."""
    if summary.get("threshold") is None or "p_below" not in pooled:
        return []
    return [f"Below {_avail(summary['threshold'])}: {pooled['below']:,} of "
            f"{pooled['n']:,} periods, {_pct(pooled['p_below'])} (95 % interval "
            f"{_pct(pooled['p_below_low'])} to {_pct(pooled['p_below_high'])}, "
            "taking the periods as independent)"]


def period_lines(summary: dict[str, Any]) -> list[str]:
    """The period (yearly) results as plain text."""
    pooled = summary["pooled"]
    lines = [summary["sentence"], ""]
    if not pooled.get("n"):
        return lines
    lines.append(f"{pooled['n']:,} periods of {summary['length']:,.6g} {summary.get('units') or ''}"
                 f" from {summary['runs']:,} runs"
                 + (f" ({summary['dropped_partial_periods']:,} part periods left out)"
                    if summary["dropped_partial_periods"] else ""))
    lines.append("Pooled:  " + "  ".join(
        f"P{p} {_avail(pooled[f'p{p}'])}" for p in (1, 5, 10, 50, 90, 95, 99)))
    lines += _below_line(pooled, summary)
    lines += ["", f"{'Period':>6}{'Mean':>12}{'P5':>12}{'P50':>12}{'P95':>12}"
              + (f"{'Below':>12}" if summary.get("threshold") is not None else "")]
    for row in summary["by_index"]:
        if not row.get("n"):
            continue
        lines.append(f"{row['index']:>6}{_avail(row['mean']):>12}{_avail(row['p5']):>12}"
                     f"{_avail(row['p50']):>12}{_avail(row['p95']):>12}"
                     + (f"{_avail(row['p_below']):>12}" if "p_below" in row else ""))
    worst = summary["worst"][:3]
    if worst:
        lines += ["", "Worst: " + ", ".join(
            f"{_avail(w['value'])} (run {w['run']}, period {w['index']})" for w in worst)]
    capacity = summary.get("capacity")
    if capacity and (capacity.get("pooled") or {}).get("n"):
        cp = capacity["pooled"]
        lines += ["", "Delivered capacity fraction (energy delivered / flow "
                      "generated), same periods:",
                  "Pooled:  " + "  ".join(f"P{p} {_avail(cp[f'p{p}'])}"
                                          for p in (1, 5, 10, 50, 90, 95, 99))]
        lines += _below_line(cp, summary)
        cw = capacity["worst"][:3]
        if cw:
            lines.append("Worst: " + ", ".join(
                f"{_avail(w['value'])} (run {w['run']}, period {w['index']})"
                for w in cw))
    return lines


def _avail(x: float | None) -> str:
    """An availability to enough digits to tell 99.9991 % from 100 %."""
    from raptor.api.insight.periods import share_text
    return "" if x is None else share_text(x, 5)
