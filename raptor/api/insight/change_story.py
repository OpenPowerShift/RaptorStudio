"""A change as a sequence: the design today, the design with it, the gain.

What If and Recommend answer with a row of numbers. These scenes show the
same comparison the way `playback` shows one result set: today's runs land,
the changed design's runs land on the same axis, the average gain settles
clear of zero or does not, and the two curves say what may be promised.

**No scene matches run 7 of one design with run 7 of the other.** Both
designs start from the same seed, but the random streams run on from one
trial into the next (`raptor.api.scenarios.runner`), so after the change
first moves an event the two runs share no luck. Only the averages and the
spreads are comparable, and only they are drawn.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from raptor.api.insight import charts
from raptor.api.insight.axes import current_currency, format_value, nice_range
from raptor.api.insight.charts import ChartSpec
from raptor.api.insight.playback import DOT_RUNS, Scene
from raptor.api.insight.story import REQUIREMENT_LABELS

#: The chance, across all the changes tested together, of calling one real by
#: luck: the bar Recommend's verdicts use.
FAMILY_ERROR = 0.05
#: Fewer runs than this say nothing about 9 runs in 10.
PROMISE_RUNS = 10


@dataclass(frozen=True)
class Change:
    """One tested change: both designs' values, run by run, and its cost."""
    name: str
    field: str
    before: tuple[float, ...]
    after: tuple[float, ...]
    #: changes tested together with this one, itself included
    tested: int = 1
    #: mean change in a run's total cost and its standard error, when priced
    cost: tuple[float, float] | None = None

    @property
    def label(self) -> str:
        return REQUIREMENT_LABELS.get(self.field, self.field)

    @property
    def gains(self) -> list[float]:
        return [b - a for a, b in zip(self.before, self.after, strict=False)]

    def gain(self) -> tuple[float, float]:
        """(mean gain, its standard error)."""
        return _mean_sem(self.gains)

    def verdict(self) -> str:
        """"better", "worse" or "unsure".

        Sure means zero is outside the drawn band (2 standard errors) and the
        chance of being better clears the bar for `tested` changes."""
        from raptor.api.advisor.stats import t_cdf
        mean, sem = self.gain()
        if abs(mean) <= 2 * sem or mean == 0:
            return "unsure"
        chance = 1.0 if sem == 0 else t_cdf(abs(mean) / sem, len(self.gains) - 1)
        if chance < 1.0 - FAMILY_ERROR / max(1, self.tested):
            return "unsure"
        return "better" if mean > 0 else "worse"


@dataclass(frozen=True)
class ChangeStory:
    """What the player and the web page show beside the scenes."""
    provenance: dict[str, Any] = field(default_factory=dict)


def _mean_sem(values: Sequence[float]) -> tuple[float, float]:
    n = len(values)
    if n < 2:
        return (values[0] if values else 0.0), 0.0
    mean = sum(values) / n
    return mean, math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1) / n)


def _numbers(rows: Sequence[dict[str, Any]], key: str) -> list[float]:
    return charts._values(list(rows), key)


def read_changes(workspace: Any, result: Any) -> list[Change | None]:
    """One `Change` per row of a What If `Comparison` or a Recommend
    `Recommendations`, read from the stored runs; None for a row with
    nothing to show (it failed, or every run was the same as today's)."""
    from raptor.api.run import run_dir
    from raptor.api.run_tables import read_per_run

    def rows_of(run_id: str | None) -> list[dict[str, Any]]:
        if not run_id:
            return []
        try:
            return read_per_run(run_dir(workspace, run_id), run_id) or []
        except (OSError, ValueError, KeyError):
            return []

    base = rows_of((result.base or {}).get("run_id"))
    out: list[Change | None] = []
    for row in result.rows:
        other = [] if row.get("error") else rows_of(row.get("run_id"))
        out.append(_change(str(row.get("name") or "the change"), base, other,
                           max(1, len(result.rows))))
    return out


def _change(name: str, base: list[dict[str, Any]], other: list[dict[str, Any]],
            tested: int) -> Change | None:
    # the measure the results story leads with
    for key in ("capacity_weighted_availability", "availability"):
        before, after = _numbers(base, key), _numbers(other, key)
        if len(before) > 1 and len(after) > 1:
            break
    else:
        return None
    n = min(len(before), len(after))
    before, after = before[:n], after[:n]
    if before == after:
        return None
    costs = [_numbers(rows, "grand_total")[:n] for rows in (base, other)]
    cost = (_mean_sem([b - a for a, b in zip(*costs, strict=True)])
            if any(costs[0]) and len(costs[0]) == len(costs[1]) else None)
    return Change(name, key, tuple(before), tuple(after), tested, cost)


def _points(value: float, digits: int = 3) -> str:
    """A gain in points, never in e-notation."""
    scaled = 100 * value
    if scaled == 0:
        return "0"
    places = max(0, digits - 1 - math.floor(math.log10(abs(scaled))))
    return f"{scaled:.{places}f}"


def _shares(change: Change, values: Sequence[float]) -> list[str]:
    """Percentages to the decimals the gain needs: a gain of 0.067 points
    reads 99.43 % to 99.50 %, not "99.4 % to 99.5 %"."""
    mean, sem = change.gain()
    size = 100 * max(abs(mean), 2 * sem)
    places = min(6, max(1, -math.floor(math.log10(size)))) if size > 0 else 1
    return [f"{100 * value:.{places}f} %" for value in values]


def _signed(value: float, digits: int = 3) -> str:
    return ("+" if value > 0 else "") + _points(value, digits)


def _axis(values: Sequence[float]) -> list[float]:
    low, high = nice_range(min(values), max(values), 5, share=True)
    pad = max(1e-9, (high - low) * 0.03)
    return [low - pad, high + pad]


def _dots(change: Change, values: Sequence[float], title: str, today: float,
          axis: list[float], *, compared: bool) -> ChartSpec:
    sample = list(values[:DOT_RUNS])
    subtitle = "one dot per run, landing in the order they ran"
    if len(sample) < len(values):
        subtitle += f"; the first {len(sample)} of {len(values):,} runs"
    return ChartSpec(
        "dot_plot", title, subtitle, change.label, "runs",
        series=[{"name": "runs", "values": sample,
                 "dots": [{"value": v, "count": 1} for v in sample]}],
        marks=[{"kind": "target", "value": today, "label": "today's average"}],
        caption=("Filled dots reached today's average, hollow dots fell short of it."
                 + (" Same axis as today's chart." if compared else "")),
        provenance={"runs": len(values), "format": "percent", "measure": change.field,
                    "higher_is_better": True, "arrival": True, "x_range": axis})


def _today_scene(change: Change, today: float, axis: list[float]) -> Scene:
    shown = _shares(change, [today, min(change.before), max(change.before)])
    say = (f"This is the design as it is. Over {len(change.before):,} runs its "
           f"{change.label.lower()} averages {shown[0]}, and single runs range from "
           f"{shown[1]} to {shown[2]}. The dashed line marks that average.")
    return Scene("today", "Today", say,
                 _dots(change, change.before, f"{change.label} today, run by run",
                       today, axis, compared=False))


def _share_at(values: Sequence[float], level: float) -> float:
    return sum(1 for v in values if v >= level) / len(values)


def _after_scene(change: Change, today: float, axis: list[float]) -> Scene:
    after = _mean_sem(change.after)[0]
    was, now = (_share_at(v, today) for v in (change.before, change.after))
    averages = _shares(change, [today, after])
    say = (f"Now the same design with one difference. {change.name}. The average "
           f"goes from {averages[0]} to {averages[1]}, and {100 * now:.0f} % of runs "
           f"reach today's average, against {100 * was:.0f} % before.")
    return Scene("after", "With the change", say,
                 _dots(change, change.after, f"{change.label} with the change, run by run",
                       today, axis, compared=True))


def _gain_scene(change: Change) -> Scene:
    mean, sem = change.gain()
    chart = charts.convergence([{"gain": 100 * g} for g in change.gains], "gain",
                               label=f"Gain in {change.label.lower()} (points)")
    chart.title = "Is the gain real?"
    chart.subtitle = "the band is +/- 2 standard errors; clear of the line means a real change"
    chart.marks = [{"kind": "target", "value": 0.0, "label": "no change",
                    "in_range": True}]
    chart.provenance = {**chart.provenance, "mean_label": "average gain (points)"}
    verdict = change.verdict()
    chart.caption = (f"After {len(change.gains):,} runs of each design the average "
                     f"gain is {_signed(mean)} ± {_points(2 * sem, 2)} points (95 %).")
    title = {"better": "The gain is real", "worse": "It makes things worse",
             "unsure": "Too close to call"}[verdict]
    say = {"better": "Could that be luck? The average gain settles at "
                     f"{_signed(mean)} points, give or take {_points(2 * sem, 2)}. The "
                     "band stays clear of zero, so the change helps.",
           "worse": f"The average change settles at {_signed(mean)} points, give or "
                    f"take {_points(2 * sem, 2)}. The band stays below zero, so the "
                    "change does harm.",
           "unsure": f"The average change is {_signed(mean)} points, give or take "
                     f"{_points(2 * sem, 2)}. These runs cannot tell that from no "
                     "change at all. Run more trials before deciding."}[verdict]
    if verdict == "unsure" and abs(mean) > 2 * sem > 0:
        say = (f"The average change is {_signed(mean)} points, give or take "
               f"{_points(2 * sem, 2)}. That looks clear of zero, but {change.tested} "
               "changes were tested together and one can look good by luck. Run more "
               "trials before deciding.")
    if change.cost is not None:
        say += " " + _cost_words(*change.cost)
    return Scene("gain", title, say, chart)


def _cost_words(mean: float, sem: float) -> str:
    if abs(mean) <= 2 * sem or mean == 0:
        return "The cost of a run does not clearly change."
    return (f"A run costs {format_value(abs(mean), 'money')} "
            f"{'more' if mean > 0 else 'less'} on average.")


def _promise_scene(change: Change) -> Scene:
    chart = charts.ecdf([{change.field: v} for v in change.after], change.field,
                        label=change.label)
    before = charts.exceedance_points(list(change.before))
    chart.title = f"Chance of reaching {change.label.lower()}, before and after"
    chart.series = [{"name": "with the change", "points": chart.series[0]["points"]},
                    {"name": "today", "points": before}]
    chart.marks = []
    was, now = (charts._reached(points, 0.9)
                for points in (before, chart.series[0]["points"]))
    shown = _shares(change, [was, now])
    chart.caption = (f"9 runs in 10 reached at least {shown[1]} with the change, "
                     f"and {shown[0]} today.")
    lead = "What could you promise? 9 runs in 10 reach at least "
    say = (f"{lead}{shown[0]}, with or without the change." if shown[0] == shown[1] else
           f"{lead}{shown[1]} with the change, against {shown[0]} today. Where the "
           "coloured curve is above the grey one, the change helps.")
    return Scene("promise", "What you could promise", say, chart)


def scenes(changes: Sequence[Change]) -> list[Scene]:
    """Today's design, then each change in turn, all on one axis."""
    if not changes:
        return []
    out: list[Scene] = []
    for key in dict.fromkeys(change.field for change in changes):
        group = [change for change in changes if change.field == key]
        axis = _axis([v for change in group for v in (*change.before, *change.after)])
        today = _mean_sem(group[0].before)[0]
        out.append(_today_scene(group[0], today, axis))
        for change in group:
            found = [_after_scene(change, today, axis), _gain_scene(change)]
            if len(change.after) >= PROMISE_RUNS:
                found.append(_promise_scene(change))
            if len(changes) > 1:
                found = [Scene(s.key, f"{change.name}: {s.title[:1].lower()}{s.title[1:]}",
                               s.say, s.chart) for s in found]
            out += found
    for scene in out:
        charts.with_currency_stamp(scene.chart)
    return out


def story_for(changes: Sequence[Change], model_name: str = "") -> ChangeStory:
    """The facts shown under the page's title."""
    return ChangeStory({"runs": min((len(c.before) for c in changes), default=0),
                        "each_design": True, "model_name": model_name,
                        "currency": current_currency()})
