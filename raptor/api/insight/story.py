"""The Story: answer first, evidence second, raw data third.

One Qt-free object built from a finished batch.  The GUI paints it, the
command line prints it, the MCP server returns it and the report embeds it,
so the four surfaces cannot tell different stories.

The order is deliberate (plan P1, section 7.3): the headline against the
target, the distribution of outcomes, what drives the loss, what to look at,
then the key numbers and provenance.  A section appears only when the model
uses that feature (complexity rule C1).
"""
from __future__ import annotations
from raptor.api.insight.axes import current_currency, pct

import math
from dataclasses import asdict, dataclass, field
from typing import Any

from raptor.api.insight.attribution import CAUSE_LABELS
from raptor.api.insight.dots import quantile_dots, proportion_text, split_at
from raptor.api.insight.drivers import top as top_drivers
from raptor.api.metric_definitions import kind_of

#: A share of the drivers left over below this is rounding, not "others"
#: ("others 1.11e-14 %").
NOISE = 0.0005
#: Fractions whose shortfall is time down: only these become "h a year".
DOWN_FRACTIONS = {"availability", "dependability"}

#: Requirement metric -> the per-run field that carries it: one table for
#: the Story, the Advisor's verdict and scenarios.
from raptor.api.advisor.context import REQUIREMENT_FIELDS  # noqa: E402
REQUIREMENT_LABELS = {
    "availability": "Availability",
    "reliability": "Reliability",
    "dependability": "Dependability",
    "capacity_weighted_availability": "Delivered capacity fraction",
    "mtbde": "Time between outages (average of each run's)",
    "mdt": "Time down per outage (average of each run's)",
    "mtbm": "Time between maintenance",
}

#: Which metrics are fractions (shown as a percentage) and which are durations.
FRACTION_FIELDS = {"availability", "reliability", "dependability",
                   "capacity_weighted_availability"}
TIME_FIELDS = {"mtbde", "mdt", "mtbm", "mttff", "total_time", "uptime",
               "downtime"}


@dataclass(frozen=True)
class StoryHeadline:
    field: str
    label: str
    value: float | None
    target: float | None
    op: str | None
    met: bool | None
    target_text: str
    gap: float | None
    gap_text: str
    value_text: str
    units: str
    sentence: str = ""
    #: half the 95 % interval of `value` (2 standard errors); None when the
    #: runs cannot say (one run)
    margin: float | None = None
    #: the target lies inside that interval: `met` is this batch's answer,
    #: and another seed could give the other one
    close: bool = False


@dataclass(frozen=True)
class DriverLine:
    name: str
    kind: str
    id: int
    share: float
    downtime_share: float
    causes: dict[str, float]
    red_time: float


@dataclass(frozen=True)
class HierarchyLine:
    name: str
    path: str
    share: float
    main_cause: str
    members: int
    starters: int
    status: str
    #: what `share` is a share of: "downtime" (system downtime) or
    #: "lost capacity" (the system's lost flow)
    measure: str = "downtime"


@dataclass(frozen=True)
class PhaseLine:
    name: str
    mission: bool
    entered: bool
    availability: float | None
    share: float


@dataclass(frozen=True)
class NumberChip:
    label: str
    value: float | None
    #: as `describe_metrics` gives them: "" for a fraction or a count, the
    #: model's time unit for a duration, the model's currency for money
    units: str
    field: str
    #: the value as words when a number would mislead ("none in 20 runs
    #: (each 100 hours)"); empty: format `value`
    text: str = ""
    #: "fraction", "duration", "money" or "count"
    #: (`metric_definitions.kind_of`)
    kind: str = ""
    #: a qualifier the number needs beside it (Reliability counts planned
    #: maintenance as an outage)
    note: str = ""


@dataclass(frozen=True)
class StorySection:
    key: str
    title: str
    line: str
    action: str = ""


@dataclass(frozen=True)
class StoryFinding:
    rule: str
    severity: str
    title: str
    message: str


@dataclass
class Story:
    headline: StoryHeadline | None
    dots: list[dict[str, Any]]
    dot_target: float | None
    met: int | None          # runs that met the target; None with no target
    total: int | None
    proportion: str
    drivers: list[DriverLine]
    drivers_available: bool
    other_drivers_share: float
    others_time: float
    findings: list[StoryFinding]
    numbers: list[NumberChip]
    sections: list[StorySection]
    provenance: dict[str, Any]
    caption: str
    units: str = ""
    #: what `drivers` are shares of: "lost capacity" when capacity analysis
    #: ranked them, else "downtime".  Every door labels the list from this.
    drivers_measure: str = "downtime"
    #: The hierarchy answer: one line per top-level hierarchy, zero rows
    #: included.  A run without hierarchies leaves it empty.
    hierarchies: list[HierarchyLine] = field(default_factory=list)
    #: The phase answer: one line per entered phase, in model order.  A
    #: run without phases leaves it empty.
    phases: list[PhaseLine] = field(default_factory=list)
    #: The capacity target (a fraction of the generated flow) and the
    #: verdict on it, from the runs' delivered capacity fraction; both
    #: empty without a target or without capacity analysis.
    capacity_target: float | None = None
    capacity_verdict: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _mean(values: list[float]) -> float | None:
    present = [v for v in values if v is not None and math.isfinite(v)]
    return sum(present) / len(present) if present else None


def _values(per_run: list[dict], field_name: str) -> list[float]:
    out = []
    for row in per_run:
        value = row.get(field_name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if math.isfinite(float(value)):
                out.append(float(value))
    return out


def _fraction_digits(value: float) -> int:
    """Significant digits for a fraction shown as a percentage: enough to
    keep two digits of the shortfall, so 0.99986 reads 99.986 %, not 99.99 %."""
    import math
    shortfall_pct = 100.0 * (1.0 - value)
    if 0.0 < shortfall_pct < 1.0:
        decimals = 1 - math.floor(math.log10(shortfall_pct))
        return min(9, 2 + decimals)
    return 4


def _fmt(value: float | None, field_name: str, units: str) -> str:
    if value is None:
        return "not available"
    if field_name in FRACTION_FIELDS:
        return f"{100 * value:.{_fraction_digits(value)}g} %"
    if field_name in TIME_FIELDS:
        # whole units past 10,000: "1.314e+05 hours" read as an error
        text = f"{value:,.0f}" if abs(value) >= 1e4 else f"{value:,.4g}"
        return text + (f" {units}" if units else "")
    if field_name == "grand_total":
        # money: whole units with separators, never 1.933e+05, in the
        # model's currency (`axes.currency`, set by `build`)
        from raptor.api.insight.axes import with_currency
        return with_currency(f"{value:,.0f}" if abs(value) >= 100 else f"{value:,.2f}")
    return f"{value:,.4g}" + (f" {units}" if units else "")


def _meets(value: float | None, op: str | None, target: float | None) -> bool | None:
    if value is None or target is None or not op:
        return None
    return {
        ">=": value >= target, ">": value > target,
        "<=": value <= target, "<": value < target,
        "==": abs(value - target) < 1e-12, "!=": abs(value - target) >= 1e-12,
    }.get(op)


def _margin(values: list[float]) -> float | None:
    """2 standard errors of the mean; None when one run cannot say."""
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return 2.0 * math.sqrt(var / len(values))


def _on_the_line(value: float | None, target: float | None,
                 margin: float | None) -> bool:
    """The target is within the sampling error of the mean."""
    return (value is not None and target is not None and bool(margin)
            and abs(value - target) <= (margin or 0.0))


def _line_text(value: float, target: float, margin: float,
               show: Any) -> str:
    """"on the line: 0.19 points below the target, and the runs only
    resolve ± 0.28 points; run more"."""
    gap, resolved = show(abs(value - target)), show(margin)
    if value < target:          # two whole sentences, so each translates as one
        return (f"on the line: {gap} below the target, but these runs only "
                f"resolve ± {resolved}")
    return (f"on the line: {gap} above the target, but these runs only "
            f"resolve ± {resolved}")


def _capacity_verdict(per_run: list[dict], units: str,
                      target: float | None) -> str:
    """"Capacity delivered 97.8 % against the capacity target 95 %: met;
    every run met the capacity target", or "" with no target or no
    delivered capacity fraction in the runs."""
    if target is None:
        return ""
    values = _values(per_run, "capacity_weighted_availability")
    value = _mean(values)
    if value is None:
        return ""
    field_name = "capacity_weighted_availability"
    met = value >= target
    margin = _margin(values)
    gap = ("met" if met else
           f"missed by {100.0 * (target - value):.3g} points")
    if _on_the_line(value, target, margin):
        gap = _line_text(value, target, margin or 0.0,
                         lambda v: f"{100 * v:.3g} points")
    done, total = split_at(values, target, ">=")
    return (f"Capacity delivered {_fmt(value, field_name, units)} against the "
            f"capacity target {_fmt(target, field_name, units)}: {gap}; "
            + proportion_text(done, total).replace(
                "met the target", "met the capacity target") + ".")


def _headline(per_run: list[dict], units: str, requirements: list[dict],
              has_capacity: bool, has_phases: bool,
              capacity_target: float | None = None) -> StoryHeadline | None:
    if per_run:
        if requirements:
            req = requirements[0]
            field_name = REQUIREMENT_FIELDS.get(str(req.get("metric", "")))
            if field_name:
                return _headline_for(
                    per_run, units, field_name, str(req.get("label") or ""),
                    float(req["value"]) if req.get("value") is not None else None,
                    str(req.get("op") or ">="))
        if has_capacity:
            values = _values(per_run, "capacity_weighted_availability")
            if values:
                return _headline_for(
                    per_run, units, "capacity_weighted_availability", "",
                    capacity_target, None if capacity_target is None else ">=")
        timeless = not (_mean(_values(per_run, "ending_sim_time"))
                        or _mean(_values(per_run, "total_time")))
        if has_phases or timeless:
            values = _values(per_run, "reliability")
            if values:
                return _headline_for(per_run, units, "reliability", "", None, None)
        return _headline_for(per_run, units, "availability", "", None, None)
    return None


def _headline_for(per_run: list[dict], units: str, field_name: str,
                  custom_label: str, target: float | None,
                  op: str | None) -> StoryHeadline:
    values = _values(per_run, field_name)
    value = _mean(values)
    label = custom_label or REQUIREMENT_LABELS.get(field_name, field_name)
    met = _meets(value, op, target)
    margin = _margin(values)
    # a verdict the next seed could reverse is not a verdict (#675)
    close = _on_the_line(value, target, margin)
    word = "on the line" if close else "met" if met else "missed"
    target_text = ""
    gap_text = ""
    if target is not None:
        target_text = f"{label} {op or '>='} {_fmt(target, field_name, units)}"
        if value is not None:
            if field_name in FRACTION_FIELDS:
                points = 100.0 * abs(value - target)
                gap_text = f"{points:.3g} points"
                # a year is 8,760 hours whatever the run length; only a share
                # of time is time ("Reliability ... = 4.38e+03 h a year")
                if units.lower().startswith("hour") and field_name in DOWN_FRACTIONS:
                    hours = points / 100 * 8760
                    gap_text += (f" = {hours:,.0f} h a year" if hours >= 100
                                 else f" = {hours:.3g} h a year")
            else:
                gap_text = _fmt(abs(value - target), field_name, units)
            gap_text = ("met" if met else "missed by") + (
                "" if met else f" {gap_text}")
            if close:
                gap_text = _line_text(
                    value, target, margin or 0.0,
                    (lambda v: f"{100 * v:.3g} points")
                    if field_name in FRACTION_FIELDS
                    else (lambda v: _fmt(v, field_name, units)))
    gap = (value - target) if value is not None and target is not None else None
    return StoryHeadline(
        field=field_name, label=label, value=value, target=target, op=op,
        met=met, target_text=target_text, gap=gap, gap_text=gap_text,
        value_text=_fmt(value, field_name, units), units=units,
        margin=margin, close=close,
        sentence=(f"{label} is {_fmt(value, field_name, units)}"
                  + (f"; the target is {op or '>='} {_fmt(target, field_name, units)}"
                     f" ({word})" if target is not None else "")
                  + "."))


def _driver_lines(attribution: dict | None, has_capacity: bool
                  ) -> tuple[list[DriverLine], float, float, str]:
    if not attribution:
        return [], 0.0, 0.0, "downtime"
    downtime = {(row["kind"], row["id"]): row
                for row in attribution.get("elements") or []}
    if has_capacity and (attribution.get("capacity") or {}).get("elements"):
        ranked = sorted(attribution["capacity"]["elements"],
                        key=lambda r: -(r["share"]["mean"] or 0.0))
        lines = []
        for row in ranked[:3]:
            base = downtime.get((row["kind"], row["id"])) or {}
            lines.append(DriverLine(
                name=row["name"], kind=row["kind"], id=int(row["id"]),
                share=row["share"]["mean"] or 0.0,
                downtime_share=(base.get("dtci") or {}).get("mean") or 0.0,
                causes=base.get("causes") or {},
                red_time=(base.get("red_time") or {}).get("mean") or 0.0))
        return (lines, _residue(1.0 - sum(line.share for line in lines)), 0.0,
                "lost capacity")
    from raptor.api.insight.drivers import system_label
    rows = top_drivers(attribution, 3)
    lines = [DriverLine(
        name=system_label(attribution) if row["kind"] == "system" else row["name"],
        kind=row["kind"], id=int(row["id"]),
        share=row["dtci"]["mean"] or 0.0,
        downtime_share=row["dtci"]["mean"] or 0.0,
        causes=row["causes"], red_time=row["red_time"]["mean"] or 0.0)
        for row in rows]
    red = (attribution.get("system") or {}).get("red_time", {}).get("mean") or 0.0
    others = _residue(1.0 - sum(line.share for line in lines))
    return (lines, others,
            max(0.0, red - sum(line.red_time for line in lines)) if others else 0.0,
            "downtime")


def _residue(share: float) -> float:
    return share if share >= NOISE else 0.0


def _caveats(per_run: list[dict], requested: int | None,
             why: str, out_of_service: str = "") -> list[StoryFinding]:
    """What the reader must know before trusting any number: a batch cut
    short was shown as complete ("502 runs" of 100,000 asked for), and
    one run was read as the answer."""
    out = []
    if out_of_service:
        out.append(StoryFinding("S-RUN-003", "warning", "Not the model as built",
                                out_of_service))
    if requested:
        reason = {"time limit": "the time limit ran out",
                  "cancelled": "it was stopped"}.get(why, "it was stopped")
        out.append(StoryFinding(
            "S-RUN-001", "warning", "Stopped early",
            f"Only {len(per_run):,} of the {requested:,} runs asked for finished "
            f"({reason}); every number here is from those {len(per_run):,}."))
    if len(per_run) == 1:
        out.append(StoryFinding(
            "S-RUN-002", "warning", "One run",
            "This is one run: one possible future, with no spread to judge it "
            "by. Run at least 30 for an interval."))
    return out


def _finding_list(findings: list[Any]) -> list[StoryFinding]:
    out = []
    picked = list(findings[:3])
    rule = (lambda f: str(f.get("rule", "") if isinstance(f, dict)
                          else getattr(f, "rule", "")))
    if picked and not any(rule(f).startswith("R-DRV") for f in picked):
        # what to change: "a spare wait keeps it down" lost its place to
        # three findings on how far to trust the numbers
        lever = next((f for f in findings[3:] if rule(f) == "R-DRV-002"), None)
        if lever is not None:
            picked[-1] = lever
    for finding in picked:
        if isinstance(finding, dict):
            out.append(StoryFinding(
                rule=str(finding.get("rule", "")),
                severity=str(finding.get("severity", "")),
                title=str(finding.get("title", "")),
                message=str(finding.get("message", ""))))
        else:
            out.append(StoryFinding(
                rule=str(getattr(finding, "rule", "")),
                severity=str(getattr(finding, "severity", "")),
                title=str(getattr(finding, "title", "")),
                message=str(getattr(finding, "message", ""))))
    return out


_METRIC_CHOICES = (
    ("availability", "Availability"),
    ("reliability", "Reliability"),
    ("mtbde", "Time between outages (all runs pooled)"),
    ("mdt", "Time down per outage (all runs pooled)"),
    ("capacity_weighted_availability", "Delivered capacity fraction"),
    ("grand_total", "Grand total cost"),
)


def pooled_times(per_run: list[dict]) -> tuple[int, float, float]:
    """(outages, up time, down time) summed over every run.

    The chips divide these: Raptor's MTBDE and MDT are means of each run's
    own figure, so with rare outages "time between failures" read about the
    run length (8,759 h for 2 outages in 30 years) and the chips did not
    equal the "down X a run in N outages" line beside them."""
    outages, up, down = 0, 0.0, 0.0
    for row in per_run:
        outages += int(row.get("num_system_failures") or 0)
        # The red share counts the statistics window (`total_time`), not the
        # whole run: with statistics from year 10 of 20, the run length
        # doubled the down time and the "time down per outage" chip.
        length = float(row.get("total_time") or row.get("ending_sim_time") or 0.0)
        red = float(row.get("red_percent") or 0.0) / 100.0
        uptime = row.get("uptime")
        downtime = row.get("downtime")
        up += float(uptime) if isinstance(uptime, (int, float)) else length * (1 - red)
        down += (float(downtime) if isinstance(downtime, (int, float))
                 else length * red)
    return outages, up, down


def _chips(per_run: list[dict], units: str, has_capacity: bool,
           cost_on: bool, headline_field: str | None = None,
           has_phases: bool | None = None) -> list[NumberChip]:
    out = []
    choices = list(_METRIC_CHOICES)
    if headline_field:
        choices.sort(key=lambda item: 0 if item[0] == headline_field else 1)
    outages, up, down = pooled_times(per_run)
    length = _mean(_values(per_run, "ending_sim_time")) or _mean(
        _values(per_run, "total_time"))
    timeless = not length          # an event-only model: no run length
    runs = f"{len(per_run):,} run{'s' if len(per_run) != 1 else ''}"
    for field_name, label in choices:
        if field_name == "capacity_weighted_availability" and not has_capacity:
            continue
        if field_name == "grand_total" and not cost_on:
            continue
        if timeless and field_name in ("availability", "mtbde", "mdt"):
            continue           # "Availability 100 %" of a model with no time
        value = _mean(_values(per_run, field_name))
        text = ""
        if field_name in ("mtbde", "mdt"):
            if field_name == "mdt" and not outages:
                continue
            label, value, text = _time_chip(field_name, label, outages, up, down,
                                            length, runs, units)
        if field_name == "grand_total" and value is not None:
            text = _fmt(value, field_name, units)   # now, in the model's currency
        if value is None and not text:
            continue
        kind, chip_units, note = _chip_meta(field_name, per_run, units,
                                            has_phases)
        out.append(NumberChip(label=label, value=value, units=chip_units,
                              field=field_name, text=text, kind=kind,
                              note=note))
    return out[:6]


def _chip_meta(field_name: str, per_run: list[dict], units: str,
               has_phases: bool | None = None) -> tuple[str, str, str]:
    """(kind, units, note) of one chip.  The units are `describe_metrics`'s
    (C3: every chip said "hours", Availability and money included); a
    standalone Reliability says what it counts (C2)."""
    kind = kind_of(field_name)
    chip_units = (units if kind == "duration" else
                  current_currency() if kind == "money" else "")
    note = ""
    if field_name == "reliability":
        from raptor.api.insight.charts import reliability_note
        note = reliability_note(per_run, units, has_phases)
        note = note[:1].upper() + note[1:] + "."
    return kind, chip_units, note


def _time_chip(field_name: str, label: str, outages: int, up: float, down: float,
               length: float | None, runs: str, units: str
               ) -> tuple[str, float | None, str]:
    """(label, value, text) of a pooled time chip."""
    if field_name == "mdt":
        return label, down / outages, ""
    value = up / outages if outages and up > 0 else None
    text = ""
    if not outages:
        # not "100 hours", the run length, as if it had been measured
        text = (f"none in {runs}" + (f" (more than {_fmt(length, 'mtbde', units)})"
                                      if length else ""))
    elif outages < 10 and value is not None:
        text = (f"{_fmt(value, 'mtbde', units)} (from {outages} "
                f"outage{'s' if outages != 1 else ''}: a rough figure)")
    return "Time between outages (all runs pooled)", value, text


def chip_text(chip: NumberChip) -> str:
    """A chip's value as shown on every surface."""
    return chip.text or _fmt(chip.value, chip.field, chip.units)


def _sections(per_run: list[dict], attribution: dict | None, has_capacity: bool,
              cost_on: bool) -> list[StorySection]:
    out: list[StorySection] = []
    causes = (attribution or {}).get("causes") or {}
    if attribution:
        for cause, key, title, action in (
                ("wait_spare", "spares", "Spares",
                 "Stock one more at the pool that waited"),
                ("wait_resource", "resources", "People and equipment",
                 "Add a crew or equipment unit"),
                ("pm", "pm", "Planned maintenance",
                 "Compare a longer PM interval")):
            if causes.get(cause, 0.0) > 0:
                out.append(StorySection(
                    key, title,
                    f"{CAUSE_LABELS[cause]} causes "
                    f"{pct(causes[cause])} of system downtime.",
                    action))
    if has_capacity:
        capacity = (attribution or {}).get("capacity") or {}
        rows = capacity.get("elements") or []
        top = next((row for row in rows if row["kind"] != "system"), None)
        delivered = _fmt(
            _mean(_values(per_run, "capacity_weighted_availability")) or 0.0,
            "capacity_weighted_availability", "")
        out.append(StorySection(
            "capacity", "Capacity",
            "The runs delivered "
            f"{delivered}"
            " of demand"
            + (f"; {top['name']} loses the most capacity." if top else "."),
            "Show the lost-capacity drivers"))
    if cost_on:
        total = _mean(_values(per_run, "grand_total"))
        out.append(StorySection(
            # `grand_total` is per run: the mean is a run's cost, not the batch's
            "cost", "Cost", f"A run costs {_fmt(total, 'grand_total', '')} on average."
            if total is not None else "No cost total was produced.",
            "Show the cost drivers"))
    return out


def _caption(headline: StoryHeadline | None, drivers: list[DriverLine],
             attribution: dict | None, measure: str = "downtime") -> str:
    parts = []
    if headline is not None:
        line = f"{headline.label} {headline.value_text}"
        if headline.target_text:
            line += f" against {headline.target_text}"
            if headline.close:
                line += f"; {headline.gap_text}"
            elif headline.met is False:
                line += f"; missed by {headline.gap_text.removeprefix('missed by ')}"
            elif headline.met:
                line += "; met"
        parts.append(line + ".")
    if drivers:
        parts.append(
            f"{drivers[0].name} causes {pct(drivers[0].share)} of "
            + ("lost capacity." if measure == "lost capacity"
               else "the loss."))
    return " ".join(parts) or "No result to summarise."


def _phase_lines(attribution: dict | None) -> list[PhaseLine]:
    """Entered phases in model order, with availability and share."""
    out = []
    for row in (attribution or {}).get("phases") or []:
        time = float((row.get("time") or {}).get("mean") or 0.0)
        out.append(PhaseLine(
            name=str(row.get("name") or ""),
            mission=row.get("mission") is not False,
            entered=time > 0,
            availability=row.get("availability"),
            share=float(row.get("share_of_downtime") or 0.0)))
    return out


def _hierarchy_lines(attribution: dict | None,
                     measure: str = "downtime") -> list[HierarchyLine]:
    """Top-level hierarchy rows, largest first, zero rows kept.

    With capacity analysis (`measure` "lost capacity") the rows are shares
    of the lost flow: in a parallel farm no unit takes the system fully
    down, so a share of system downtime is 0 for every one of them and
    "no downtime" would call a working-but-failing unit perfect."""
    from raptor.api.insight import hierarchy as hier
    rows = hier.top_rows(attribution)
    capacity = measure == "lost capacity"
    out = []
    for row in rows:
        if capacity:
            _lost, share, causes = hier.lost_capacity(attribution, row)
            status = "" if share > 0 else "no lost capacity"
        else:
            share = float((row.get("dtci") or {}).get("mean") or 0.0)
            causes = row.get("causes") or {}
            status = "" if share else "no downtime"
        cause = max(causes, key=lambda name: causes[name]) if causes else ""
        out.append(HierarchyLine(
            name=str(row.get("name") or ""),
            path=hier.path_text(row),
            share=share,
            main_cause=str(cause),
            members=int(row.get("member_count") or 0),
            starters=int(row.get("starter_count") or 0),
            status=status,
            measure=measure))
    out.sort(key=lambda line: (-line.share, line.name))
    return out


def build(
    per_run: list[dict],
    *,
    units: str = "",
    attribution: dict | None = None,
    findings: list[Any] | None = None,
    requirements: list[dict] | None = None,
    has_capacity: bool | None = None,
    has_phases: bool | None = None,
    phased: bool | None = None,
    cost_on: bool | None = None,
    model_name: str = "",
    run_id: str = "",
    model_hash: str = "",
    requested_runs: int | None = None,
    truncated: str = "",
    currency: str | None = None,
    capacity_target: float | None = None,
    out_of_service: str = "",
) -> Story:
    """Build the Story from a finished batch's per-run dicts, money in
    `currency` (the model's; "$" when not given).  See `_build`."""
    from raptor.api.insight.axes import currency as _currency
    with _currency(currency):
        return _build(
            per_run, units=units, attribution=attribution, findings=findings,
            requirements=requirements, has_capacity=has_capacity,
            has_phases=has_phases, phased=phased, cost_on=cost_on,
            model_name=model_name, run_id=run_id, model_hash=model_hash,
            requested_runs=requested_runs, truncated=truncated,
            capacity_target=capacity_target, out_of_service=out_of_service)


def _build(
    per_run: list[dict],
    *,
    units: str = "",
    attribution: dict | None = None,
    findings: list[Any] | None = None,
    requirements: list[dict] | None = None,
    has_capacity: bool | None = None,
    has_phases: bool | None = None,
    phased: bool | None = None,
    cost_on: bool | None = None,
    model_name: str = "",
    run_id: str = "",
    model_hash: str = "",
    requested_runs: int | None = None,
    truncated: str = "",
    capacity_target: float | None = None,
    out_of_service: str = "",
) -> Story:
    """Build the Story from a finished batch's per-run dicts.

    `per_run` is `raptor.api.run._rd_to_dict` rows (plain, JSON-safe).  The
    caller decides `has_capacity`/`has_phases`/`cost_on` when it knows the
    model better; left out, they are inferred from the rows.
    """
    requirements = list(requirements or [])
    if has_capacity is None:
        has_capacity = any(row.get("capacity_weighted_availability") is not None
                           for row in per_run)
    if has_phases is None:
        has_phases = (phased if phased is not None else
                      any(bool(row.get("has_phases")) for row in per_run))
    if cost_on is None:
        cost_on = any(row.get("grand_total") is not None for row in per_run)
    headline = _headline(per_run, units, requirements, bool(has_capacity),
                         bool(has_phases), capacity_target)
    values = _values(per_run, headline.field) if headline else []
    dots = quantile_dots(values, 40)
    target = headline.target if headline else None
    met: int | None
    total: int | None
    met, total = split_at(values, target, headline.op if headline else None)
    if target is None:
        # "met 20 of 20" with no target set read as a verdict
        met, total = None, None
    drivers, others_share, others_time, measure = _driver_lines(
        attribution, bool(has_capacity))
    # `total_time` is the statistics window: with statistics from half way,
    # "87,600 hours each" was said of runs of 175,200
    counted = _mean(_values(per_run, "total_time"))
    run_length = _mean(_values(per_run, "ending_sim_time")) or counted
    stopped = bool(requested_runs and requested_runs > len(per_run))
    provenance = {
        "runs": len(per_run),
        "requested_runs": requested_runs if stopped else None,
        "truncated": (truncated or "stopped") if stopped else "",
        "run_length": run_length,
        "counted_length": counted,
        "units": units,
        "model_name": model_name,
        "model_hash": model_hash,
        "run_id": run_id,
        "has_capacity": bool(has_capacity),
        "has_phases": bool(has_phases),
    }
    return Story(
        headline=headline, dots=dots, dot_target=target, met=met, total=total,
        proportion=(proportion_text(met, total)
                    if met is not None and total is not None else ""),
        drivers=drivers, drivers_available=attribution is not None,
        other_drivers_share=others_share, others_time=others_time,
        findings=_caveats(per_run, requested_runs if stopped else None,
                          truncated, out_of_service) + _finding_list(list(findings or [])),
        numbers=_chips(per_run, units, bool(has_capacity), bool(cost_on),
                       headline.field if headline else None,
                       bool(has_phases)),
        sections=_sections(per_run, attribution, bool(has_capacity),
                           bool(cost_on)),
        provenance=provenance,
        caption=_caption(headline, drivers, attribution, measure),
        units=units, drivers_measure=measure,
        hierarchies=_hierarchy_lines(attribution, measure),
        phases=_phase_lines(attribution),
        capacity_target=capacity_target,
        capacity_verdict=_capacity_verdict(per_run, units, capacity_target))


def verdict_is_headline(story: dict[str, Any]) -> bool:
    """`story` (a `Story` as a dict): the capacity verdict sentence says all
    that the headline's target, gap and share of runs say, as it does when
    the capacity target is the only one."""
    head = story.get("headline") or {}
    return bool(story.get("capacity_verdict")
                and head.get("field") == "capacity_weighted_availability"
                and head.get("target") == story.get("capacity_target"))


def from_run(workspace: Any, run_id: str,
             requirements: list[dict] | None = None,
             capacity_target: float | None = None) -> Story:
    """The Story for a stored run, from its summary, per-run rows and
    attribution.  One implementation for the CLI, MCP and the report.
    `requirements` (``{metric, op, value}``) give the headline its target:
    no surface passed one, so the target headline could never show.
    `capacity_target` (a fraction) gives the Story its capacity verdict.
    Without them the targets saved in the run's model are used
    (`run_tables.resolve_targets`, the rule the charts use too), so the
    exported report's Story shows the saved target as `run_story` does."""
    from raptor.api.advisor import advise_run
    from raptor.api.insight import drivers
    from raptor.api.run import run_dir
    from raptor.api.run_tables import read_per_run, read_summary, resolve_targets

    saved, capacity_target = resolve_targets(workspace, run_id, None,
                                             capacity_target)
    if not requirements and saved is not None:
        requirements = [{"metric": "availability", "op": ">=", "value": saved}]
    runs_dir = run_dir(workspace, run_id)
    summary = read_summary(runs_dir, run_id, required=True)
    per_run = read_per_run(runs_dir, run_id) or []
    try:
        attribution = drivers.read(workspace, run_id)
    except drivers.NoAttribution:
        attribution = None
    rbd = workspace.get(summary["model_id"]).rbd
    findings = advise_run(rbd, summary, per_run, requirements=requirements,
                          attribution=attribution)
    return build(
        per_run, units=str(summary.get("units") or ""),
        attribution=attribution, findings=findings, requirements=requirements,
        has_phases=any(bool(row.get("has_phases")) for row in per_run),
        cost_on=(summary.get("analyses") or {}).get("cost", False),
        model_name=str(summary.get("model_name") or ""),
        model_hash=str(summary.get("model_hash") or ""),
        run_id=run_id,
        requested_runs=summary.get("requested_runs"),
        truncated=str(summary.get("truncated") or ""),
        currency=getattr(rbd, "currency", None),
        capacity_target=capacity_target,
        # the run's own record: the model may have changed since
        out_of_service=str(summary.get("out_of_service") or ""))


def text_lines(story: Story) -> list[str]:  # noqa: C901, PLR0912
    """The Story as plain text (the command line's `explain --story`)."""
    lines: list[str] = []
    head = story.headline
    if head is not None and verdict_is_headline(
            {"headline": asdict(head), "capacity_verdict": story.capacity_verdict,
             "capacity_target": story.capacity_target}):
        lines.append(f"{head.label}: {head.value_text}")
    elif head is not None:
        lines.append(f"{head.target_text or head.label}: {head.value_text}"
                     + (f"  ({story.proportion})" if story.proportion else ""))
        if head.target_text and head.met is not None:
            lines.append(head.gap_text)
    if story.capacity_verdict:
        lines.append(story.capacity_verdict)
    if story.drivers:
        lines += ["", f"Where the {story.drivers_measure} comes from:"]
        for line in story.drivers:
            lines.append(f"  {line.name:<22}{pct(line.share):>9}")
        if story.other_drivers_share > 0:
            lines.append(f"  {'others':<22}{pct(story.other_drivers_share):>9}")
    if story.phases:
        lines += ["", "By phase:"]
        for item in story.phases:
            if not item.entered:
                lines.append(f"  {item.name:<24}{'not entered':>10}")
                continue
            availability = (f"{100 * item.availability:.4g} %"
                            if item.availability is not None else "n/a")
            mark = "" if item.mission else "  (non-mission)"
            lines.append(f"  {item.name:<24}{availability:>9}"
                         f"  {pct(item.share):>7} of downtime{mark}")
    if story.hierarchies:
        lines += ["", "By hierarchy (share of lost capacity):"
                  if story.hierarchies[0].measure == "lost capacity"
                  else "By hierarchy:"]
        for hline in story.hierarchies:
            detail = (f"{hline.members} inside, {hline.starters} started an outage"
                      if hline.members or hline.starters else hline.status)
            lines.append(f"  {hline.path:<24}{pct(hline.share):>8}  {detail}")
    if story.findings:
        lines += ["", "What to look at:"]
        for finding in story.findings:
            lines.append(f"  [{finding.severity}] {finding.message}")
    if story.numbers:
        lines += ["", "Key numbers:"]
        width = max(26, *(len(chip.label) + 2 for chip in story.numbers))
        for chip in story.numbers:
            lines.append(f"  {chip.label:<{width}}{chip_text(chip)}")
            if chip.note:
                lines.append(f"  {'':<{width}}({chip.note})")
    prov = story.provenance
    runs = prov["runs"]
    lines += ["", f"{runs:,} run{'s' if runs != 1 else ''}"
                  + (f" of {prov['requested_runs']:,} asked for"
                     if prov.get("requested_runs") else "")
                  + (f" · {_fmt(prov['run_length'], 'mtbde', prov['units'])} each"
                     if prov.get("run_length") else "")
                  + f" · model {str(prov.get('model_hash') or '')[:8]}"
                  + f" · run {prov.get('run_id') or ''}"]
    length, counted = prov.get("run_length"), prov.get("counted_length")
    if length and counted and length - counted > 1e-6 * length:
        lines.append("The results count the last "
                     f"{_fmt(counted, 'mtbde', prov['units'])} of each run.")
    return lines
