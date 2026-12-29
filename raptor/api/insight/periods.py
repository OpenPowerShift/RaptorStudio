"""Availability period by period: what a bad year looks like.

A guarantee is usually judged per calendar year, but a run's availability is
an average over its whole life, so one bad year is invisible in it. Here
each run's system outages (exact start and end times, from the attribution
replay) are cut on period boundaries, giving one availability per (run,
period). The summary pools them, and also reports by period index, because
years within one life are not independent and late life differs from early
life when equipment ages.

Percentiles use the nearest-rank method. The chance of falling below a
threshold is a proportion, so it carries a Wilson interval.
"""
from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from raptor.api.insight.axes import pct
from raptor.core.units_conv import HOURS_PER_UNIT

#: P25 and P75 are the year-by-year chart's inner band; before they were
#: here the band was drawn only from hand-made data, never from a run.
PERCENTILES = (1, 5, 10, 25, 50, 75, 90, 95, 99)
#: How many equal-share dots stand for the pooled run-years.
DOTS = 20
#: A shortfall smaller than this share of a period is arithmetic, not a loss.
_NOISE = 1e-12
#: Hours in a year, converted to the model's unit when it is another.
HOURS_PER_YEAR = 8760.0
#: Hours in each unit that measures time, by the names a model may carry.
#: Any other unit (miles, cycles, a name of the user's own) is not time, and
#: a run counted in it has no years.
_TIME_UNITS = {**HOURS_PER_UNIT, "seconds": 1 / 3600, "hrs": 1.0,
               "kilo-hrs": 1e3, "mega-hrs": 1e6, "giga-hrs": 1e9, "tera-hrs": 1e12}
#: Units whose name takes an "s" for more than one.
_PLURAL_UNITS = {*_TIME_UNITS, "cycles", "units", "miles", "kilometers",
                 "kilometres", "operations", "rounds"}
#: A run that is not counted in time is cut into at most this many periods.
MAX_SLICES = 15
#: Where the downtime bands end: hours for a year, and shares of the period
#: for a run that is not counted in time (about what a day, a week and a
#: month are of a year).
YEAR_BANDS = (24.0, 7 * 24.0, 28 * 24.0)
SLICE_BANDS = (0.002, 0.02, 0.1)


def hours_per_unit(units: str | None) -> float | None:
    """Hours in one of the model's units, or None when it is not time."""
    name = (units or "").strip().lower()
    if name.startswith("hour"):                 # "hours", "Hours (op)"
        return 1.0
    return _TIME_UNITS.get(name) or _TIME_UNITS.get(name + "s")


def year_length(units: str | None) -> float | None:
    """A year in the model's units, or None when they do not measure time."""
    hours = hours_per_unit(units)
    return HOURS_PER_YEAR / hours if hours else None


def singular(units: str) -> str:
    """"miles" -> "mile", for "a 1,000-mile period"; other names stay."""
    return units[:-1] if units.strip().lower() in _PLURAL_UNITS else units


def _round_up(value: float) -> float:
    """The next 1, 2 or 5 times a power of ten."""
    scale = 10.0 ** math.floor(math.log10(value))
    return next(m * scale for m in (1, 2, 5, 10) if m * scale >= value * (1 - 1e-9))


@dataclass(frozen=True)
class PeriodSpec:
    length: float                                   # model time units per period
    offset: float = 0.0                             # where the first period starts
    partial: Literal["drop", "prorate"] = "drop"    # the incomplete last period

    def __post_init__(self) -> None:
        if not self.length > 0:
            raise ValueError("the period length must be positive")
        if self.offset < 0:
            raise ValueError("the period offset cannot be negative")


def default_spec(units: str | None, outages: dict[str, Any] | None) -> PeriodSpec | None:
    """The periods to cut a run into when nobody chose: years when the model
    counts time, otherwise equal round lengths of whatever it does count
    (1,000 miles). None when there is nothing to cut."""
    if not (units or "").strip():
        return None
    year = year_length(units)
    if year is not None:
        return PeriodSpec(year)
    # Runs that stop on a count or a failure differ in length: the middle
    # one sets the scale, so that one very long run cannot.
    spans = sorted(float(r["end"]) - float(r["start"])
                   for r in (outages or {}).get("runs", []))
    middle = spans[len(spans) // 2] if spans else 0.0
    return PeriodSpec(_round_up(middle / MAX_SLICES)) if middle > 0 else None


def downtime_bands(per_run: Sequence[Sequence[float]], spec: PeriodSpec,
                   units: str) -> dict[str, Any]:
    """How much downtime each period had, as the share of runs in each band.

    `edges` are where the bands end, in the model's units. Each row's
    `shares` has one entry for no downtime at all, then one per band, the
    last being everything over the final edge; they add up to 1."""
    hours = hours_per_unit(units)
    edges = ([h / hours for h in YEAR_BANDS] if hours
             else [share * spec.length for share in SLICE_BANDS])
    counts: list[list[int]] = []
    for run in per_run:
        for i, value in enumerate(run):
            if i == len(counts):
                counts.append([0] * (len(edges) + 2))
            down = (1.0 - value) * spec.length
            band = 0 if down <= 1e-9 * spec.length else 1 + bisect_left(
                edges, down * (1 - 1e-9))
            counts[i][band] += 1
    return {"edges": edges,
            "by_index": [{"index": i + 1, "n": sum(row),
                          "shares": [c / sum(row) for c in row]}
                         for i, row in enumerate(counts)]}


def period_availability(red: Sequence[tuple[float, float]], start: float, end: float,
                        spec: PeriodSpec) -> tuple[list[float], int]:
    """One run: availability of each period between `start` and `end`, from
    its system-down intervals. Returns (values, number of partial periods
    dropped). A period is partial when the run does not cover all of it."""
    first = start + spec.offset
    if end <= first:
        return [], 0
    count = math.ceil((end - first) / spec.length - 1e-12)
    down = [0.0] * count
    for a, b in red:
        a, b = max(a, first), min(b, end)
        if b <= a:
            continue
        i = min(count - 1, int((a - first) // spec.length))
        while a < b and i < count:
            edge = first + (i + 1) * spec.length
            piece = min(b, edge) - a
            down[i] += piece
            a += piece
            i += 1
    values, dropped = [], 0
    for i in range(count):
        covered = min(end, first + (i + 1) * spec.length) - (first + i * spec.length)
        if covered < spec.length * (1 - 1e-9):
            if spec.partial == "drop":
                dropped += 1
                continue
        values.append(1.0 - down[i] / covered)
    return values, dropped


def period_capacity(points: Sequence[tuple[float, float]], generated: float,
                    start: float, end: float, spec: PeriodSpec
                    ) -> tuple[list[float], int]:
    """One run: delivered capacity fraction of each period, from its
    capacity sink (`points` = (time, delivered flow), a step function: each
    value holds until the next point).  The value of a period is the energy
    delivered / (flow generated x period length).  Returns (values, number
    of partial periods dropped), cut exactly as `period_availability` cuts."""
    first = start + spec.offset
    if end <= first or generated <= 0:
        return [], 0
    count = math.ceil((end - first) / spec.length - 1e-12)
    delivered = [0.0] * count
    steps = sorted((float(t), float(f)) for t, f in points)
    for i, (t, flow) in enumerate(steps):
        a = max(t, first)
        b = min(steps[i + 1][0] if i + 1 < len(steps) else end, end)
        if b <= a:
            continue
        k = min(count - 1, int((a - first) // spec.length))
        while a < b and k < count:
            edge = first + (k + 1) * spec.length
            piece = min(b, edge) - a
            delivered[k] += max(0.0, flow) * piece
            a += piece
            k += 1
    values, dropped = [], 0
    for k in range(count):
        covered = min(end, first + (k + 1) * spec.length) - (first + k * spec.length)
        if covered < spec.length * (1 - 1e-9) and spec.partial == "drop":
            dropped += 1
            continue
        values.append(delivered[k] / (generated * covered))
    return values, dropped


def percentile(sorted_values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile (p in 0..100) of an ascending sequence."""
    if not sorted_values:
        raise ValueError("no values")
    rank = max(1, math.ceil(p / 100.0 * len(sorted_values)))
    return sorted_values[min(len(sorted_values), rank) - 1]


def wilson(successes: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """The Wilson 95 % interval for a proportion."""
    if n == 0:
        return 0.0, 1.0
    p = successes / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    denom = 1 + z * z / n
    return max(0.0, (centre - spread) / denom), min(1.0, (centre + spread) / denom)


def _describe(values: list[float], threshold: float | None) -> dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"n": 0}
    ordered = sorted(values)
    mean = sum(ordered) / n
    sd = math.sqrt(sum((v - mean) ** 2 for v in ordered) / (n - 1)) if n > 1 else None
    out: dict[str, Any] = {"n": n, "mean": mean, "sd": sd, "min": ordered[0], "max": ordered[-1]}
    for p in PERCENTILES:
        out[f"p{p}"] = percentile(ordered, p)
    if threshold is not None:
        # A threshold of exactly 1 counts the periods that lost something,
        # not the last digit of a sum of flows.
        below = sum(v < threshold - _NOISE for v in ordered)
        low, high = wilson(below, n)
        out.update({"below": below, "p_below": below / n, "p_below_low": low,
                    "p_below_high": high})
    return out


def quantile_dots(values: Sequence[float], count: int = DOTS) -> dict[str, Any]:
    """Equal-share dots for a dot plot: every value when there are no more
    than `count`, otherwise the `count` mid-slice quantiles, so that each dot
    stands for the same share of the run-years."""
    ordered = sorted(values)
    n = len(ordered)
    if n == 0:
        return {}
    if n <= count:
        return {"dots": ordered, "dot_share": 1 / n}
    dots = [ordered[min(n - 1, int((k + 0.5) / count * n))] for k in range(count)]
    return {"dots": dots, "dot_share": 1 / count}


def summarise(per_run: list[list[float]], *, threshold: float | None = None,
              dropped: int = 0, spec: PeriodSpec | None = None) -> dict[str, Any]:
    """Pooled and by-index statistics of per-run period availabilities."""
    pooled = [v for run in per_run for v in run]
    longest = max((len(run) for run in per_run), default=0)
    by_index = []
    for i in range(longest):
        column = [run[i] for run in per_run if len(run) > i]
        by_index.append({"index": i + 1, **_describe(column, threshold)})
    worst = sorted(((v, r + 1, i + 1) for r, run in enumerate(per_run)
                    for i, v in enumerate(run)))[:10]
    return {
        "schema": "raptor-periods/1",
        "length": spec.length if spec else None,
        "offset": spec.offset if spec else 0.0,
        "partial": spec.partial if spec else "drop",
        "threshold": threshold,
        "runs": len(per_run),
        "periods_per_run": longest,
        "dropped_partial_periods": dropped,
        "pooled": {**_describe(pooled, threshold), **quantile_dots(pooled)},
        "by_index": by_index,
        "worst": [{"run": r, "index": i, "value": v} for v, r, i in worst],
    }


class CapacityWindows:
    """`from_capacity`, one run at a time: a big batch's capacity rows are
    read once and never all held."""

    def __init__(self, generated: float, outages: dict[str, Any],
                 spec: PeriodSpec) -> None:
        self._windows = outages.get("runs", [])
        self._generated, self._spec = generated, spec
        self._runs = 0
        self.per_run: list[list[float]] = []
        self._dropped = 0

    def add(self, sink: dict[str, Any]) -> None:
        if self._runs < len(self._windows):
            run = self._windows[self._runs]
            values, lost = period_capacity(
                list(zip(sink["t"], sink["flow"], strict=False)),
                self._generated, float(run["start"]), float(run["end"]), self._spec)
            self.per_run.append(values)
            self._dropped += lost
        self._runs += 1

    def finish(self, threshold: float | None = None) -> dict[str, Any] | None:
        """The statistics, or None when the runs do not match the record."""
        if not self._runs or self._runs != len(self._windows):
            return None
        return summarise(self.per_run, threshold=threshold,
                         dropped=self._dropped, spec=self._spec)


def from_capacity(capacity_runs: Sequence[dict[str, Any]], generated: float,
                  outages: dict[str, Any], spec: PeriodSpec,
                  threshold: float | None = None,
                  keep: list[list[float]] | None = None) -> dict[str, Any] | None:
    """Delivered capacity fraction period by period: one parsed capacity
    sink per run (`raptor.api.series.parse_capacity_runs`), cut on the same
    run windows as the outage record.  None when the runs do not match.
    `keep` receives each run's values."""
    if not capacity_runs or len(capacity_runs) != len(outages.get("runs", [])):
        return None
    folded = CapacityWindows(generated, outages, spec)
    for sink in capacity_runs:
        folded.add(sink)
    if keep is not None:
        keep.extend(folded.per_run)
    return folded.finish(threshold)


def run_rows(availability: list[list[float]],
             capacity: list[list[float]] | None = None) -> list[dict[str, Any]]:
    """One row per (run, period): what issue #257 asks to export."""
    rows = []
    for r, values in enumerate(availability):
        for i, value in enumerate(values):
            row: dict[str, Any] = {"run": r + 1, "period": i + 1,
                                   "availability": value}
            if capacity is not None and r < len(capacity) and i < len(capacity[r]):
                row["capacity_weighted"] = capacity[r][i]
            rows.append(row)
    return rows


def from_outages(outages: dict[str, Any], spec: PeriodSpec,
                 threshold: float | None = None,
                 keep: list[list[float]] | None = None) -> dict[str, Any]:
    """Period statistics from a stored `outages` record
    (`attribution.outage_record`): `{"runs": [{"start", "end", "red": [s, e, s, e...]}]}`. `keep` receives each run's values."""
    per_run, dropped = [], 0
    for run in outages.get("runs", []):
        flat = run.get("red", [])
        red = list(zip(flat[0::2], flat[1::2], strict=False))
        values, lost = period_availability(red, float(run["start"]), float(run["end"]), spec)
        per_run.append(values)
        dropped += lost
    if keep is not None:
        keep.extend(per_run)
    return summarise(per_run, threshold=threshold, dropped=dropped, spec=spec)


def period_summary(outages: dict[str, Any], spec: PeriodSpec, *,
                   capacity_runs: Sequence[dict[str, Any]] | None = None,
                   capacity_windows: CapacityWindows | None = None,
                   generated: float = 0.0, threshold: float | None = None,
                   rows: bool = False, units: str = "") -> dict[str, Any]:
    """Everything the period view shows, from a run's outage record and
    (with capacity analysis) its parsed capacity sink.  The API, the GUI and
    the table export all build it here.

    ``capacity`` holds the delivered capacity fraction statistics when
    the sink matches the runs; `rows` adds one entry per (run, period).
    `capacity_windows` stands in for `capacity_runs` when they were folded
    as they were read."""
    availability: list[list[float]] = []
    weighted: list[list[float]] = []
    summary = from_outages(outages, spec, threshold=threshold, keep=availability)
    sinks = capacity_runs if generated > 0 else None
    if sinks:
        capacity = from_capacity(sinks, generated, outages, spec, threshold=threshold,
                                 keep=weighted)
        if capacity is not None:
            summary["capacity"] = capacity
    elif capacity_windows is not None and generated > 0:
        capacity = capacity_windows.finish(threshold)
        if capacity is not None:
            summary["capacity"] = capacity
            weighted.extend(capacity_windows.per_run)
    if rows:
        summary["rows"] = run_rows(availability, weighted or None)
    summary["units"] = units
    year = year_length(units)
    summary["yearly"] = year is not None and math.isclose(spec.length, year, rel_tol=1e-4)
    summary["downtime"] = downtime_bands(availability, spec, units)
    summary["sentence"] = sentence(summary, units)
    return summary


def share_text(fraction: float, digits: int = 4) -> str:
    """An availability or a delivered share as a percentage: `digits`
    significant figures, and next to 100 % enough decimals for two figures of
    the shortfall, so 0.999963 reads 99.9963 % and only a value that is 1 (to
    `_NOISE`) reads 100 %."""
    short = 100.0 * (1.0 - fraction)
    if 100.0 * _NOISE < short < 1.0:
        places = max(digits - 2, 1 - math.floor(math.log10(short)))
        text = f"{100.0 * fraction:.{places}f}".rstrip("0").rstrip(".")
        return f"{text} %"
    return f"{100.0 * fraction:.{digits}g} %"


def _low_tail(stats: dict[str, Any], below: str) -> str:
    """The 1-in-20 clause: "one in twenty is below 97.2 %". When the 5th
    percentile is 1, fewer than one in twenty lost anything, so nothing can
    be said to be "below 100 %" for one in twenty."""
    if 1.0 - stats["p5"] > _NOISE:
        return f"one in twenty {below} {share_text(stats['p5'])}"
    few = "none" if 1.0 - stats["min"] <= _NOISE else "fewer than one in twenty"
    return f"{few} {below} 100 %"


def sentence(summary: dict[str, Any], units: str = "") -> str:
    """One sentence a report can quote."""
    pooled = summary["pooled"]
    if not pooled.get("n"):
        return "The runs are shorter than one period, so there is nothing to slice."
    length = summary["length"]
    year = year_length(units)
    period = "year" if year is not None and math.isclose(length, year, rel_tol=1e-4) \
        else f"{length:,.6g}-{singular(units) or 'unit'} period"
    lead = (f"A typical {period} has availability {share_text(pooled['p50'])}; "
            f"{_low_tail(pooled, 'is below')} and the worst seen was "
            f"{share_text(pooled['min'])}")
    threshold = summary.get("threshold")
    if threshold is not None:
        # "61 % of them ... (61 of 100)": no referent, the count said twice,
        # and the years of one run are not independent draws
        periods = f"{period}s" if period == "year" else "periods"
        lead += (f". {pooled['below']:,} of the {pooled['n']:,} {periods} "
                 f"({pct(pooled['p_below'])}) fall below {share_text(threshold)}")
        if summary.get("periods_per_run", 0) > 1:
            lead += (f"; the {periods} of one run follow each other, so they "
                     "are not independent samples")
    capacity = (summary.get("capacity") or {}).get("pooled") or {}
    if capacity.get("n"):
        lead += (f". Weighted by capacity, a typical {period} delivers "
                 f"{share_text(capacity['p50'])} of the flow, "
                 f"{_low_tail(capacity, 'less than')}")
    if threshold is not None and "p_below" in capacity:
        # a capacity model misses its target in years that stay "available":
        # the availability count alone said 1.25 % where 15 % fell short
        periods = f"{period}s" if period == "year" else "periods"
        lead += (f". {capacity['below']:,} of the {capacity['n']:,} {periods} "
                 f"({pct(capacity['p_below'])}) deliver less than "
                 f"{share_text(threshold)} of the flow")
    return lead + "."
