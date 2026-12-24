"""Qt-free charts of the system over simulated time.

These replace the old Graphs tab's hand-painted plots (Per Trial Ao,
Interval Ao, Multi-run Ao, Capacity (Flow), Multi-run Capacity) with
`ChartSpec`s, so the application, the report, the command line and the MCP
server draw the same figure from the same numbers.

All five have the kind ``timeline``: a time axis and a list of layers.  A
layer is either an ``area`` (``lo`` and ``hi`` per time) or a ``line``
(``y`` per time), with a ``tone`` the painters map to a theme colour
(``up``, ``degraded``, ``down``, ``accent``, ``muted``, ``ink``).  A step
function is written out as explicit corner points, so a painter only ever
joins points and never has to know which way a step goes.

Inputs are the parsed sink rows from `raptor.api.series`:
``parse_ao_runs`` (``t``, ``values``, ``green``, ``yellow``, ``red``,
``interval``) and ``parse_capacity_runs`` (``t``, ``flow``, ``capacity``).

Large runs: every builder caps what it hands a painter at `MAX_POINTS`
corners per layer.  The caption's numbers always come from the full data.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from typing import Any

from raptor.api.insight.axes import format_value
from raptor.api.insight.charts import ChartSpec
from raptor.api.run_needs import message

#: Corners per layer a chart hands to a painter (a screen cannot show more).
MAX_POINTS = 1500
#: Grid points for the across-runs bands.
BAND_POINTS = 240

TIME_CHARTS = ("availability-through-run", "interval-availability",
               "availability-band", "capacity-through-run", "capacity-band")
#: The charts drawn for one run (they take a run number).
PER_RUN_CHARTS = ("availability-through-run", "interval-availability",
                  "capacity-through-run")


def _pct(value: float, digits: int = 4) -> str:
    return format_value(value, "percent", digits)


def _time(value: float, units: str) -> str:
    text = f"{value:,.0f}" if abs(value) >= 100 else f"{value:.3g}"
    return f"{text} {units}".strip()


def _stride(n: int, limit: int = MAX_POINTS) -> list[int]:
    """At most `limit` evenly spaced indices of `n`, first and last kept."""
    if n <= limit:
        return list(range(n))
    step = (n - 1) / (limit - 1)
    return sorted({0, n - 1, *(round(i * step) for i in range(limit))})


def _pick_run(runs: list[dict[str, Any]], run: int) -> tuple[int, dict[str, Any]]:
    if not runs:
        raise ValueError("this chart needs recorded plot data for at least one run")
    if not 1 <= run <= len(runs):
        raise ValueError(f"run {run} is not in this result (1 to {len(runs)})")
    return run, runs[run - 1]


def _usable_floor(highs: list[float], floor: float | None) -> tuple[float | None, str]:
    """The axis floor, unless it is above every value: then the plot was
    blank with no word why.  Returns the floor to use and a caption note."""
    tops = [v for v in highs if v is not None]
    if floor is not None and 0 < floor < 1 and tops and floor >= max(tops):
        return None, (f" The axis floor ({_pct(floor)}) is above every value, so "
                      "the axis fits the data instead.")
    return floor, ""


def _floor_range(lows: list[float], floor: float | None, *, zoom: bool) -> list[float]:
    """The suggested y range for a fraction chart.

    A manual floor (> 0) always wins.  Otherwise a zooming chart starts at a
    round value below its lowest point, so a 99.9 % system is not a flat
    line along the top; a share-of-time chart starts at 0."""
    if floor is not None and 0 < floor < 1:
        return [floor, 1.0]
    if not zoom or not lows:
        return [0.0, 1.0]
    low = min(lows)
    if low <= 0.5:
        return [0.0, 1.0]
    gap = 1.0 - low
    step = 10 ** math.floor(math.log10(gap)) if gap > 0 else 0.001
    return [max(0.0, math.floor(low / step - 1) * step), 1.0]


def too_short(t: float, units: str) -> str:
    """Why a run with a single availability sample has no chart over time:
    a 2 h run with a 10 h interval drew an empty plot whose five ticks all
    read "2.00000000"."""
    return (f"The run is shorter than two recording intervals (one sample, at "
            f"{_time(t, units)}), so there is nothing to draw over time. Lower "
            "the availability plot's interval under Run panel ▸ Recording, "
            "then run again.")


def in_key(layer: dict[str, Any]) -> bool:
    """Whether a layer belongs in the key: not one marked out of it, and
    not an area with nothing in it (a run that lost no capacity listed
    "capacity lost" for a band that was never drawn)."""
    if layer.get("key") is False:
        return False
    if layer.get("role") == "area":
        return any(float(h) - float(lo) > 1e-12
                   for h, lo in zip(layer.get("hi") or (), layer.get("lo") or ()))
    return True


def spread_labels(ys: Sequence[float], gap: float, top: float,
                  bottom: float) -> list[float]:
    """Vertical positions for direct end labels: each as near its line end
    as possible, none closer than `gap` to another, all within top..bottom.

    A forward pass pushes labels down off the one above; if the last then
    falls below `bottom`, a backward pass pushes them back up.  Input order
    is kept in the result.
    """
    order = sorted(range(len(ys)), key=lambda i: ys[i])
    placed = [min(max(ys[i], top), bottom) for i in order]
    for k in range(1, len(placed)):
        placed[k] = max(placed[k], placed[k - 1] + gap)
    if placed and placed[-1] > bottom:
        placed[-1] = bottom
        for k in range(len(placed) - 2, -1, -1):
            placed[k] = min(placed[k], placed[k + 1] - gap)
    out = [0.0] * len(ys)
    for k, i in enumerate(order):
        out[i] = placed[k]
    return out


def _spec(title: str, subtitle: str, units: str, layers: list[dict[str, Any]], *,
          caption: str, fmt: str, y_label: str, y_range: list[float] | None,
          provenance: dict[str, Any], target: float | None = None,
          marks: list[dict[str, Any]] | None = None) -> ChartSpec:
    return ChartSpec(
        "timeline", title, subtitle,
        x_label=f"simulated time ({units})" if units else "simulated time",
        y_label=y_label, series=layers,
        marks=(marks if marks is not None else
               [{"kind": "target", "value": target}] if target is not None else []),
        caption=caption,
        provenance={"format": fmt, "time_units": units, "y_range": y_range,
                    **provenance})


# -- availability ----------------------------------------------------------

def _full_rows(run: dict[str, Any]) -> list[int]:
    return [i for i, (g, y, r) in enumerate(zip(run["green"], run["yellow"], run["red"]))
            if g is not None and y is not None and r is not None]


def availability_through_run(ao_runs: list[dict[str, Any]], run: int = 1, *,
                             units: str = "", target: float | None = None,
                             y_floor: float | None = None) -> ChartSpec:
    """How one run's time split between up, degraded and down, as it went.

    The bands are the cumulative shares of time so far (green fully up,
    yellow up with something failed, red down); their top edge is the
    run's availability to date."""
    number, data = _pick_run(ao_runs, run)
    rows = _full_rows(data)
    if not rows:
        raise ValueError("this run's availability plot has no green/yellow/red rows")
    if len(rows) < 2:
        raise ValueError(too_short(float(data["t"][rows[0]]), units))
    keep = [rows[i] for i in _stride(len(rows))]
    t = [float(data["t"][i]) for i in keep]
    green = [float(data["green"][i]) for i in keep]
    degraded = [g + float(data["yellow"][i]) for g, i in zip(green, keep, strict=True)]
    total = [d + float(data["red"][i]) for d, i in zip(degraded, keep, strict=True)]
    last = rows[-1]
    g_end, y_end, r_end = (float(data[k][last]) for k in ("green", "yellow", "red"))
    ao_end = float(data["values"][last])
    caption = (f"Run {number}: up {_pct(ao_end)} of the time by "
               f"{_time(float(data['t'][last]), units)} (fully up {_pct(g_end)}, "
               f"degraded {_pct(y_end)}); down {_pct(r_end)}.")
    if target is not None:
        caption += (" It met the target." if ao_end >= target
                    else f" It missed the target {_pct(target)}.")
    layers: list[dict[str, Any]] = [
        {"name": "fully up", "role": "area", "tone": "up", "t": t,
         "lo": [0.0] * len(t), "hi": green},
        {"name": "degraded", "role": "area", "tone": "degraded", "t": t,
         "lo": green, "hi": degraded},
        {"name": "down", "role": "area", "tone": "down", "t": t,
         "lo": degraded, "hi": total},
        {"name": "availability so far", "role": "line", "tone": "ink", "t": t,
         "y": degraded, "width": 1.6},
    ]
    y_floor, floor_note = _usable_floor(list(degraded), y_floor)
    caption += floor_note
    return _spec(f"Availability through run {number}",
                 "the share of time so far spent fully up, degraded and down",
                 units, layers, caption=caption, fmt="percent",
                 y_label="share of time so far",
                 y_range=_floor_range([], y_floor, zoom=False),
                 provenance={"run": number, "runs": len(ao_runs),
                             "samples": len(rows), "y_floor": y_floor,
                             "availability": ao_end},
                 target=target)


def interval_availability(ao_runs: list[dict[str, Any]], run: int = 1, *,
                          units: str = "", target: float | None = None,
                          y_floor: float | None = None) -> ChartSpec:
    """The availability seen in each recording interval of one run.

    Each step is one interval (the value the engine recorded at its end,
    for the time since the previous sample); the line is the run's
    availability to date.  More intervals than a painter can show are
    grouped, keeping the worst interval of each group, so a dip never
    disappears."""
    number, data = _pick_run(ao_runs, run)
    pairs = [(float(t), float(v)) for t, v in zip(data["t"], data["interval"])
             if v is not None]
    if not pairs:
        # "tick the Availability plot" was said with the plot ticked: the
        # run was shorter than one interval
        times = [float(t) for t in data.get("t") or []]
        raise ValueError(too_short(times[-1], units) if times else
                         "this run has no interval samples (the availability "
                         "plot needs a recording interval)")
    starts = [0.0] + [t for t, _ in pairs[:-1]]
    spans = [(s, e, v) for s, (e, v) in zip(starts, pairs, strict=True)]
    worst = min(spans, key=lambda span: span[2])
    group = max(1, math.ceil(len(spans) / MAX_POINTS))
    xs: list[float] = []
    ys: list[float] = []
    for i in range(0, len(spans), group):
        chunk = spans[i:i + group]
        value = min(v for _s, _e, v in chunk)
        xs += [chunk[0][0], chunk[-1][1]]
        ys += [value, value]
    cumulative_t = [float(t) for t in data["t"]]
    keep = _stride(len(cumulative_t))
    line_t = [cumulative_t[i] for i in keep]
    line_y = [float(data["values"][i]) for i in keep]
    caption = (f"Run {number}: {len(spans):,} intervals; the worst was "
               f"{_pct(worst[2])}, ending at {_time(worst[1], units)}.")
    if target is not None:
        below = sum(1 for _s, _e, v in spans if v < target)
        caption += f" {below:,} of them were below the target {_pct(target)}."
    if group > 1:
        caption += f" Each step shows the worst of {group} intervals."
    layers = [
        {"name": "availability in the interval", "role": "line", "tone": "accent",
         "t": xs, "y": ys, "width": 1.6, "fill": True},
        {"name": "availability so far", "role": "line", "tone": "ink",
         "t": line_t, "y": line_y, "width": 1.2, "dash": True},
    ]
    y_floor, floor_note = _usable_floor(ys + line_y, y_floor)
    caption += floor_note
    return _spec(f"Availability interval by interval, run {number}",
                 "the share of each recording interval the system was up",
                 units, layers, caption=caption, fmt="percent",
                 y_label="availability in the interval",
                 y_range=_floor_range(ys + line_y, y_floor, zoom=True),
                 provenance={"run": number, "runs": len(ao_runs),
                             "intervals": len(spans), "grouped": group,
                             "y_floor": y_floor, "worst": worst[2]},
                 target=target)


def _quantile(ordered: list[float], share: float) -> float:
    if len(ordered) == 1:
        return ordered[0]
    pos = share * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (pos - lo) * (ordered[hi] - ordered[lo])


def _sample(ts: list[float], vs: list[float], grid: list[float], *, step: bool) -> list[float]:
    """Values of one run at each grid time.

    `step` holds the last value (capacity change points); otherwise the
    value is interpolated (cumulative availability).  Before the first row
    the first value holds; after the last, the last.  One binary search per
    grid time (in C), so a run with many rows costs no more than one with few."""
    out: list[float] = []
    n = len(ts)
    for x in grid:
        j = bisect_right(ts, x) - 1          # last row at or before x
        if j < 0:
            out.append(vs[0])
        elif step or j + 1 >= n:
            out.append(vs[j])
        else:
            span = ts[j + 1] - ts[j]
            frac = 0.0 if span <= 0 else (x - ts[j]) / span
            out.append(vs[j] + frac * (vs[j + 1] - vs[j]))
    return out


def _bands(columns: list[list[float]]) -> dict[str, list[float]]:
    """Across-run mean, min, max and the 10th/90th percentiles per time."""
    out: dict[str, list[float]] = {"mean": [], "min": [], "max": [], "p10": [], "p90": []}
    for values in columns:
        ordered = sorted(values)
        out["mean"].append(sum(ordered) / len(ordered))
        out["min"].append(ordered[0])
        out["max"].append(ordered[-1])
        out["p10"].append(_quantile(ordered, 0.1))
        out["p90"].append(_quantile(ordered, 0.9))
    return out


def _band_layers(grid: list[float], bands: dict[str, list[float]], *,
                 what: str) -> list[dict[str, Any]]:
    return [
        {"name": "every run (lowest to highest)", "role": "area", "tone": "accent",
         "alpha": 0.14, "read": "range", "t": grid, "lo": bands["min"], "hi": bands["max"]},
        {"name": "8 runs in 10", "role": "area", "tone": "accent", "alpha": 0.32,
         "read": "range",
         "t": grid, "lo": bands["p10"], "hi": bands["p90"]},
        {"name": f"mean {what}", "role": "line", "tone": "accent", "t": grid,
         "y": bands["mean"], "width": 2.0},
    ]


def availability_band(ao_runs: list[dict[str, Any]], *, units: str = "",
                      target: float | None = None,
                      y_floor: float | None = None,
                      points: int = BAND_POINTS) -> ChartSpec:
    """Every run's availability to date, as bands across the runs.

    The darker band holds 8 runs in 10, the lighter one every run, and the
    line is the mean.  The bands narrow as the runs settle: where they stop
    narrowing, more simulated time no longer changes the answer."""
    usable = [r for r in ao_runs if r.get("t")]
    if len(usable) < 2:
        raise ValueError("this chart needs the availability plot of at least 2 runs")
    horizon = min(float(r["t"][-1]) for r in usable)
    # from the first sample: the stretch before it was the first value
    # copied back to 0, drawn as if it had been measured
    start = max(float(r["t"][0]) for r in usable)
    if horizon <= start:
        raise ValueError(too_short(horizon, units))
    count = max(2, points)
    grid = [start + (horizon - start) * i / (count - 1) for i in range(count)]
    samples = [_sample([float(x) for x in r["t"]], [float(v) for v in r["values"]],
                       grid, step=False) for r in usable]
    bands = _bands([list(col) for col in zip(*samples, strict=True)])
    early = max(1, count // 10)
    width_early = bands["p90"][early] - bands["p10"][early]
    width_end = bands["p90"][-1] - bands["p10"][-1]
    caption = (f"{len(usable):,} runs end with 8 in 10 between {_pct(bands['p10'][-1])} "
               f"and {_pct(bands['p90'][-1])} (mean {_pct(bands['mean'][-1])}); the "
               f"band is {_pct(width_early, 2)} wide at a tenth of the time and "
               f"{_pct(width_end, 2)} at the end.")
    if target is not None:
        met = sum(1 for column in samples if column[-1] >= target)
        caption += (f" {met:,} of the {len(usable):,} runs ended at or above "
                    "the target.")
    y_floor, floor_note = _usable_floor(bands["max"], y_floor)
    caption += floor_note
    return _spec("Availability across all runs",
                 "each run's availability so far: where the runs agree",
                 units, _band_layers(grid, bands, what="availability"),
                 caption=caption, fmt="percent", y_label="availability so far",
                 y_range=_floor_range(bands["min"][early:], y_floor, zoom=True),
                 provenance={"runs": len(usable), "horizon": horizon,
                             "y_floor": y_floor,
                             "final": {k: v[-1] for k, v in bands.items()}},
                 target=target)


# -- capacity --------------------------------------------------------------

def _delivered(t: list[float], flow: list[float], full: float, *,
               area: list[float] | None = None,
               below: list[float] | None = None,
               start: float = 0.0) -> tuple[float, float, float]:
    """(flow-time, full-capacity time, time below full) for one run's change
    points, from the statistics start `start` to the run's last row.

    `area` is the exact flow-time from the first row to each row, kept when
    the run was reduced for drawing (`series._sample_capacity_run`): the
    flow-time then comes from it, not from the few rows kept, which held a
    bucket's lowest flow across the whole bucket (#646). `below`, kept the
    same way, is the exact time below the run's highest flow. Inside one
    kept gap the start is placed by straight-line interpolation."""
    if not t:
        return 0.0, 0.0, 0.0
    lo, hi = max(float(start), t[0]), t[-1]
    if hi <= lo:
        return 0.0, 0.0, 0.0
    flow_time = short = 0.0
    for i in range(len(t) - 1):
        span = min(t[i + 1], hi) - max(t[i], lo)
        if span <= 0:
            continue
        flow_time += flow[i] * span
        if flow[i] < full - 1e-9:
            short += span
    if area is not None and len(area) == len(t):
        flow_time = area[-1] - _area_at(t, area, lo)
    if below is not None and len(below) == len(t):
        top = max(flow)
        if top < full - 1e-9:
            short = hi - lo                 # never at full: always short
        elif abs(top - full) <= 1e-9 * max(1.0, full):
            short = below[-1] - _area_at(t, below, lo)
    return flow_time, full * (hi - lo), short


def _area_at(t: list[float], area: list[float], x: float) -> float:
    """The cumulative flow-time at time `x` (exact at a kept row)."""
    from bisect import bisect_right
    j = bisect_right(t, x) - 1
    if j < 0:
        return area[0]
    if j >= len(t) - 1 or t[j + 1] <= t[j]:
        return area[j]
    share = (x - t[j]) / (t[j + 1] - t[j])
    return area[j] + share * (area[j + 1] - area[j])


#: Raptor's capacity plot value for "no limit" (999,999,999), with a margin
UNLIMITED = 999_999_999.0 * 0.999


def _full(runs: list[dict[str, Any]], generated: float | None) -> tuple[float, str]:
    """The flow a fully working system delivers, and what to call it.

    The model's flow generated (the same reference lost capacity uses);
    without the model, the highest capacity any run recorded."""
    if generated is not None and generated > 0:
        return float(generated), "flow generated"
    seen = max((float(c) for r in runs for c in r["capacity"]
                if float(c) < UNLIMITED), default=0.0)
    if seen <= 0:
        # no limit was ever recorded: the most the system ever delivered
        seen = max((float(f) for r in runs for f in r["flow"]), default=0.0)
    return seen, "full capacity (highest recorded)"


def _until(data: dict[str, Any], end: float | None) -> dict[str, Any]:
    """A capacity run held at its last value to the end of the run.

    The capacity plot records a row only when the flow changes, so the last
    row is the last change, not the end of the run."""
    if end is None or not data["t"] or end <= float(data["t"][-1]):
        return data
    held = {"t": [*data["t"], end], "flow": [*data["flow"], data["flow"][-1]],
            "capacity": [*data["capacity"], data["capacity"][-1]]}
    span = end - float(data["t"][-1])
    if data.get("area"):
        tail = float(data["flow"][-1]) * span
        held["area"] = [*data["area"], float(data["area"][-1]) + tail]
    if data.get("below"):
        short = float(data["flow"][-1]) < max(data["flow"]) - 1e-9
        held["below"] = [*data["below"],
                         float(data["below"][-1]) + (span if short else 0.0)]
    return held


def _interval_flow(run: dict[str, Any], grid: list[float]) -> list[float]:
    """One run's average flow over each step of `grid` (the first point is
    the flow at the start).

    Taken from the exact flow-time (`area`), so a run reduced for drawing
    gives the same band as the whole run (#646); after the last row the
    last flow holds."""
    t = [float(x) for x in run["t"]]
    flow = [float(v) for v in run["flow"]]
    area = run.get("area")
    if not area or len(area) != len(t):
        from raptor.api.series import _flow_area
        area = _flow_area(t, flow)

    def at(x: float) -> float:
        if x <= t[0]:
            return float(area[0]) - flow[0] * (t[0] - x)
        if x >= t[-1]:
            return float(area[-1]) + flow[-1] * (x - t[-1])
        return _area_at(t, area, x)

    out = [_sample(t, flow, grid[:1], step=True)[0]]
    before = at(grid[0])
    for i in range(1, len(grid)):
        now = at(grid[i])
        span = grid[i] - grid[i - 1]
        out.append((now - before) / span if span > 0 else out[-1])
        before = now
    return out


def _window_note(stats_start: float, first: float, units: str) -> str:
    """The caption's sentence that the delivered share counts from the
    statistics start, as Capacity_Weighted_Availability does (empty when
    the window starts with the run)."""
    if stats_start and stats_start > first:
        return (" The delivered capacity fraction counts from the statistics start, "
                f"{_time(stats_start, units)}.")
    return ""


def _end(ends: list[float | None] | None, index: int) -> float | None:
    if not ends or index >= len(ends):
        return None
    value = ends[index]
    return float(value) if value is not None else None


#: Probabilities kept for the capacity y-axis presets (sorted by value).
_CAPACITY_SHARES = (0.0, 0.01, 0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95, 0.99, 1.0)


def _weighted_quantiles(values: list[float], weights: list[float],
                        shares: Sequence[float]) -> list[float]:
    """The value at each cumulative weight in `shares` (0 to 1, ascending),
    from one sort: a band's pooled samples run to millions."""
    pairs = sorted(zip(values, weights, strict=True))
    if not pairs:
        return [0.0] * len(shares)
    total = sum(weight for _value, weight in pairs)
    if total <= 0:
        last = len(pairs) - 1
        return [pairs[min(last, max(0, round(share * last)))][0]
                for share in shares]
    out: list[float] = []
    seen = 0.0
    wanted = iter(shares)
    share = next(wanted, None)
    for value, weight in pairs:
        seen += weight
        while share is not None and seen >= share * total - 1e-12:
            out.append(value)
            share = next(wanted, None)
        if share is None:
            break
    return out + [pairs[-1][0]] * (len(shares) - len(out))


def _capacity_summary(values: list[float], weights: list[float] | None,
                      full: float) -> dict[str, float]:
    """The quantities the y-axis presets read, from every recorded sample."""
    ordered = [float(v) for v in values]
    if not ordered:
        return {"min": 0.0, "max": full, "mean": 0.0, "full": full,
                **{f"p{int(100 * share):02d}": 0.0
                   for share in _CAPACITY_SHARES}}
    weights = weights or [1.0] * len(ordered)
    total = sum(weights) or 1.0
    return {
        "min": min(ordered), "max": max(ordered),
        "mean": sum(v * w for v, w in zip(ordered, weights, strict=True)) / total,
        "full": full,
        **{f"p{int(100 * share):02d}": value
           for share, value in zip(
               _CAPACITY_SHARES,
               _weighted_quantiles(ordered, weights, _CAPACITY_SHARES),
               strict=True)},
    }


def _capacity_mark(capacity_target: float | None, full: float) -> list[dict[str, Any]]:
    """The capacity target as a line on the flow axis: the share of the
    full flow it asks for (`share` lets a painter word it as a percentage)."""
    if capacity_target is None:
        return []
    return [{"kind": "target", "value": capacity_target * full,
             "share": capacity_target, "label": "capacity target"}]


def capacity_through_run(cap_runs: list[dict[str, Any]], run: int = 1, *,
                         units: str = "", generated: float | None = None,
                         ends: list[float | None] | None = None,
                         capacity_target: float | None = None,
                         stats_start: float = 0.0) -> ChartSpec:
    """One run's flow against what a fully working system delivers.

    The filled area is the flow delivered; the shaded gap above it, up to
    the dashed full-capacity line, is the capacity lost (the same loss the
    lost-capacity charts split by element).  When the system could carry
    more than it delivered at some moment (the capacity column above the
    flow), that capacity is drawn as its own line."""
    number, data = _pick_run(cap_runs, run)
    data = _until(data, _end(ends, number - 1))
    t = [float(x) for x in data["t"]]
    flow = [float(x) for x in data["flow"]]
    cap = [float(x) for x in data["capacity"]]
    if not t:
        raise ValueError("this run's capacity plot is empty")
    full, full_name = _full([data], generated)
    flow_time, full_time, short = _delivered(
        t, flow, full, area=data.get("area"), below=data.get("below"),
        start=stats_start)
    duration = full_time / full if full else 0.0
    # corners of the step: each value holds until the next change
    xs, fs, cs = [], [], []
    for i in range(len(t)):
        stop = t[i + 1] if i + 1 < len(t) else t[i]
        xs += [t[i], stop]
        fs += [flow[i], flow[i]]
        cs += [cap[i], cap[i]]
    keep = _stride(len(xs))
    xs, fs, cs = [xs[i] for i in keep], [fs[i] for i in keep], [cs[i] for i in keep]
    if full_time > 0 and duration > 0:
        caption = (f"Run {number} delivered {_pct(flow_time / full_time)} of its "
                   f"{full_name}; it ran below full {_pct(short / duration, 3)} of "
                   f"the time, lowest flow {min(flow):,.4g} of {full:,.4g}."
                   f"{_window_note(stats_start, t[0], units)}")
    else:
        caption = f"Run {number}: lowest flow {min(flow):,.4g}."
    if capacity_target is not None and full_time > 0:
        caption += (" It met the capacity target."
                    if flow_time / full_time >= capacity_target
                    else f" It missed the capacity target {_pct(capacity_target)}.")
    layers: list[dict[str, Any]] = [
        {"name": "capacity lost", "role": "area", "tone": "down", "alpha": 0.28,
         "t": xs, "lo": fs, "hi": [full] * len(xs)},
        {"name": "flow delivered", "role": "area", "tone": "accent", "alpha": 0.30,
         "read": "none",
         "t": xs, "lo": [0.0] * len(xs), "hi": fs},
        # the top edge of "flow delivered": one key entry is enough
        {"name": "flow", "role": "line", "tone": "accent", "t": xs, "y": fs, "width": 1.8,
         "key": False},
    ]
    # Raptor writes 999,999,999 for "no limit": with no link or block
    # capacities set the system can carry anything while it is up, which is
    # not a number to draw (it squashed the flow to a line along the floor)
    unlimited = [c >= UNLIMITED for c in cap]
    finite = [c for c, u in zip(cs, (c >= UNLIMITED for c in cs), strict=True) if not u]
    top = max(finite + fs + [full]) or 1.0
    if any(unlimited):
        caption += (" No capacity limit applies while the system is up"
                    if all(u or c <= f + 1e-9 for u, c, f in
                           zip(unlimited, cap, flow, strict=True))
                    else " Where no capacity limit applies the capacity line runs "
                         "along the top edge") + " (Raptor records it as unlimited)."
    if any(not u and c > f + 1e-9 for u, c, f in zip(unlimited, cap, flow, strict=True)):
        layers.append({"name": "capacity available", "role": "line", "tone": "muted",
                       "t": xs, "y": [min(c, top) for c in cs], "width": 1.2})
    layers.append({"name": full_name, "role": "line", "tone": "ink",
                   "t": [xs[0], xs[-1]], "y": [full, full], "width": 1.2, "dash": True})
    weights = [max(0.0, t[i + 1] - t[i]) for i in range(len(t) - 1)] + [0.0]
    return _spec(f"Capacity through run {number}",
                 "flow delivered against a fully working system", units, layers,
                 caption=caption, fmt="", y_label="flow",
                 y_range=[0.0, top], marks=_capacity_mark(capacity_target, full),
                 provenance={"run": number, "runs": len(cap_runs),
                             "changes": len(t), "full": full,
                             "capacity_range": _capacity_summary(flow, weights, full),
                             "delivered": flow_time / full_time if full_time else None})


def _flow(value: float) -> str:
    """A flow in a sentence: 41,780, never 4.178e+04."""
    return f"{value:,.0f}" if abs(value) >= 1000 else f"{value:,.4g}"


def capacity_band(cap_runs: list[dict[str, Any]], *, units: str = "",
                  generated: float | None = None,
                  ends: list[float | None] | None = None,
                  points: int = BAND_POINTS,
                  capacity_target: float | None = None,
                  stats_start: float = 0.0) -> ChartSpec:
    """Every run's flow at each time, as bands across the runs.

    The delivered share in the caption is over the statistics window (from
    `stats_start`), the same window as Capacity_Weighted_Availability."""
    usable = [_until(r, _end(ends, i)) for i, r in enumerate(cap_runs) if r.get("t")]
    if len(usable) < 2:
        raise ValueError("this chart needs the capacity plot of at least 2 runs")
    horizon = max(float(r["t"][-1]) for r in usable)
    count = max(2, points)
    grid = [horizon * i / (count - 1) for i in range(count)]
    samples = [_interval_flow(r, grid) for r in usable]
    bands = _bands([list(col) for col in zip(*samples, strict=True)])
    full, full_name = _full(usable, generated)
    delivered = [_delivered([float(x) for x in r["t"]], [float(v) for v in r["flow"]],
                            full, area=r.get("area"), below=r.get("below"),
                            start=stats_start)
                 for r in usable]
    flow_time = sum(d[0] for d in delivered)
    full_time = sum(d[1] for d in delivered)
    caption = f"{len(usable):,} runs"
    if full_time > 0:
        caption += f" delivered {_pct(flow_time / full_time)} of their {full_name}"
    caption += (f"; the mean flow fell as low as {_flow(min(bands['mean']))} "
                f"of {_flow(full)}.")
    if full_time > 0:
        caption += _window_note(stats_start,
                                min(float(r["t"][0]) for r in usable), units)
    if capacity_target is not None:
        met = sum(1 for d in delivered
                  if d[1] > 0 and d[0] / d[1] >= capacity_target)
        caption += (f" {met:,} of the {len(usable):,} runs delivered at or "
                    "above the capacity target.")
    layers = _band_layers(grid, bands, what="flow")
    layers.append({"name": full_name, "role": "line", "tone": "ink",
                   "t": [0.0, horizon], "y": [full, full], "width": 1.2,
                   "dash": True})
    pooled = [float(value) for column in samples for value in column]
    return _spec("Capacity across all runs",
                 "average flow in each interval: where the runs agree", units, layers,
                 caption=caption, fmt="", y_label="flow",
                 y_range=[0.0, max(full, max(bands["max"])) or 1.0],
                 marks=_capacity_mark(capacity_target, full),
                 provenance={"runs": len(usable), "horizon": horizon, "full": full,
                             "capacity_range": _capacity_summary(pooled, None, full),
                             "delivered": flow_time / full_time if full_time else None})


def time_chart(name: str, *, ao_runs: list[dict[str, Any]] | None = None,
               cap_runs: list[dict[str, Any]] | None = None, run: int = 1,
               units: str = "", target: float | None = None,
               y_floor: float | None = None,
               generated: float | None = None,
               ends: list[float | None] | None = None,
               capacity_target: float | None = None,
               stats_start: float | None = None) -> ChartSpec:
    """One of `TIME_CHARTS` by name (ValueError naming what is missing).

    `stats_start` is the run's statistics start time: the capacity charts
    give the share delivered from it, as Capacity_Weighted_Availability does."""
    if name.startswith("availability") or name == "interval-availability":
        if not ao_runs:
            raise ValueError(message("availability_plot"))
        if name == "availability-through-run":
            return availability_through_run(ao_runs, run, units=units, target=target,
                                            y_floor=y_floor)
        if name == "interval-availability":
            return interval_availability(ao_runs, run, units=units, target=target,
                                         y_floor=y_floor)
        return availability_band(ao_runs, units=units, target=target, y_floor=y_floor)
    if not cap_runs:
        raise ValueError(message("capacity_plot"))
    if name == "capacity-through-run":
        return capacity_through_run(cap_runs, run, units=units, generated=generated,
                                    ends=ends, capacity_target=capacity_target,
                                    stats_start=float(stats_start or 0.0))
    return capacity_band(cap_runs, units=units, generated=generated, ends=ends,
                         capacity_target=capacity_target,
                         stats_start=float(stats_start or 0.0))


def stored_inputs(run_dir: Any) -> dict[str, Any]:
    """`chart_named` inputs for the charts over time, from a stored run.

    ``ao_runs`` and ``cap_runs`` are the parsed plot files (empty when the
    run did not record them) and ``units`` the model's time unit."""
    import json
    from pathlib import Path

    from raptor.api.series import parse_ao_runs, parse_capacity_runs
    root = Path(run_dir)
    ao_path, cap_path = root / "availability_plot.txt", root / "capacity.txt"
    units = ""
    start = 0.0
    summary = root / "summary.json"
    if summary.is_file():
        try:
            data = json.loads(summary.read_text())
            units = str(data.get("units") or "")
            start = float(data.get("start_stats") or 0.0)
        except (ValueError, OSError, TypeError):
            units, start = "", 0.0
    return {"ao_runs": parse_ao_runs(ao_path.read_text()) if ao_path.is_file() else [],
            "cap_runs": (parse_capacity_runs(cap_path.read_text())
                         if cap_path.is_file() else []),
            "units": units, "stats_start": start}
