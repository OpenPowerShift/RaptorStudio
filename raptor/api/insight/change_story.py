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
from raptor.api.insight.story import FRACTION_FIELDS, REQUIREMENT_LABELS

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
    #: after - before run by run, when some runs lack the measure
    #: (`runner.trial_values`); None: from the values themselves
    deltas: tuple[float, ...] | None = None
    #: the study's own chance of being better, and the chance it asked for
    chance: float | None = None
    confidence: float | None = None
    #: what a value is in, for a measure that is not a fraction
    units: str = ""

    @property
    def label(self) -> str:
        from raptor.api.scenarios.runner import LABELS
        return LABELS.get(self.field) or REQUIREMENT_LABELS.get(self.field, self.field)

    @property
    def noun(self) -> str:
        return self.label.lower()

    @property
    def lower_better(self) -> bool:
        from raptor.api.scenarios.runner import LOWER_IS_BETTER
        return self.field in LOWER_IS_BETTER

    @property
    def fraction(self) -> bool:
        from raptor.api.scenarios.runner import FRACTIONS
        return self.field in FRACTIONS or self.field in FRACTION_FIELDS

    @property
    def gains(self) -> list[float]:
        if self.deltas is not None:
            return list(self.deltas)
        return [b - a for a, b in zip(self.before, self.after, strict=False)]

    def gain(self) -> tuple[float, float]:
        """(mean change, its standard error)."""
        return _mean_sem(self.gains)

    def bar(self) -> float:
        """The chance of being better that this change needs."""
        from raptor.api.scenarios.runner import SURE
        return (self.confidence if self.confidence is not None
                else max(SURE, 1.0 - FAMILY_ERROR / max(1, self.tested)))

    def verdict(self) -> str:
        """"better", "worse" or "unsure": the rule and the numbers of the
        study's own table (`runner.real_change`)."""
        from raptor.api.scenarios.runner import _paired, real_change
        mean, sem = self.gain()
        chance = self.chance
        if chance is None:
            _stat, chance = _paired(list(self.before), list(self.after),
                                    self.lower_better)
        real = real_change(-mean if self.lower_better else mean, sem, chance,
                           self.bar())
        return {1: "better", -1: "worse"}.get(real, "unsure")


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
    `Recommendations`, on the measure it was judged on, read from the stored
    runs; None for a row with nothing to show (it failed, or every run was
    the same as today's)."""
    lead = str(getattr(result, "metric", None) or "availability")
    return changes_by_measure(workspace, result, (lead,))[lead]


def changes_by_measure(workspace: Any, result: Any, measures: Sequence[str]
                       ) -> dict[str, list[Change | None]]:
    """`read_changes` for each of several measures, reading each run once."""
    from raptor.api.run import run_dir
    from raptor.api.run_tables import read_per_run, run_units
    from raptor.api.scenarios.runner import SURE

    def rows_of(run_id: str | None) -> list[dict[str, Any]]:
        if not run_id:
            return []
        try:
            return read_per_run(run_dir(workspace, run_id), run_id) or []
        except (OSError, ValueError, KeyError):
            return []

    base_id = (result.base or {}).get("run_id")
    base = rows_of(base_id)
    try:
        units = run_units(workspace, base_id) if base_id else ""
    except Exception:  # noqa: BLE001 - a story without its unit is still one
        units = ""
    # the bar of the study itself: What If judges each change on its own
    confidence = (getattr(result, "bars", None) or {}).get("confidence", SURE)
    out: dict[str, list[Change | None]] = {measure: [] for measure in measures}
    for row in result.rows:
        other = [] if row.get("error") else rows_of(row.get("run_id"))
        for measure, changes in out.items():
            changes.append(_change(
                str(row.get("name") or "the change"), base, other,
                max(1, len(result.rows)), measure, confidence, units))
    return out


def _change(name: str, base: list[dict[str, Any]], other: list[dict[str, Any]],
            tested: int, measure: str = "availability",
            confidence: float | None = None, units: str = "") -> Change | None:
    from raptor.api.scenarios.runner import UNITS, _compared, _differences, trial_values
    n = min(len(base), len(other))
    base, other = base[:n], other[:n]
    deltas = _differences(trial_values(base, measure), trial_values(other, measure))
    if not any(deltas):
        return None
    _stat, chance, _is_paired = _compared(base, other, measure)
    costs = [_numbers(rows, "grand_total") for rows in (base, other)]
    cost = (_mean_sem(_differences(*costs))
            if any(costs[0]) and len(costs[0]) == len(costs[1]) else None)
    return Change(name, measure, tuple(_numbers(base, measure)),
                  tuple(_numbers(other, measure)), tested,
                  None if measure == "grand_total" else cost,
                  tuple(deltas), chance, confidence,
                  units if UNITS.get(measure) == "time" else "")


def _amount(change: Change, value: float, digits: int = 3) -> str:
    """The size of a change, never in e-notation: "0.451 points", "2.1 hours"."""
    from raptor.api.scenarios.runner import plain
    if change.fraction:
        return plain(100 * value, digits, sign=False) + " points"
    if change.field == "grand_total":
        return format_value(value, "money")
    return plain(value, digits, sign=False) + (f" {change.units}" if change.units else "")


def _signed(change: Change, value: float) -> str:
    return ("+" if value > 0 else "-" if value < 0 else "") + _amount(change, abs(value))


def _shares(change: Change, values: Sequence[float]) -> list[str]:
    """Percentages to the decimals the gain needs: a gain of 0.067 points
    reads 99.43 % to 99.50 %, not "99.4 % to 99.5 %"."""
    if not change.fraction:
        return [_amount(change, value, 5) for value in values]
    mean, sem = change.gain()
    size = 100 * max(abs(mean), 2 * sem)
    places = min(6, max(1, -math.floor(math.log10(size)))) if size > 0 else 1
    return [f"{100 * value:.{places}f} %" for value in values]


def _axis(values: Sequence[float], share: bool = True) -> list[float]:
    low, high = nice_range(min(values), max(values), 5, share=share)
    pad = max(1e-9, (high - low) * 0.03)
    return [low - pad, high + pad]


def _format(change: Change) -> str:
    return ("percent" if change.fraction else
            "money" if change.field == "grand_total" else "")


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
        caption=(("Filled dots are at or below today's average, hollow dots are "
                  "above it." if change.lower_better else
                  "Filled dots reached today's average, hollow dots fell short of it.")
                 + (" Same axis as today's chart." if compared else "")),
        provenance={"runs": len(values), "format": _format(change),
                    "measure": change.field, "units": change.units,
                    "higher_is_better": not change.lower_better,
                    "arrival": True, "x_range": axis})


def _today_scene(change: Change, today: float, axis: list[float]) -> Scene:
    shown = _shares(change, [today, min(change.before), max(change.before)])
    say = (f"This is the design as it is. Over {len(change.before):,} runs its "
           f"{change.noun} averages {shown[0]}, and single runs range from "
           f"{shown[1]} to {shown[2]}. The dashed line marks that average.")
    return Scene("today", "Today", say,
                 _dots(change, change.before, f"{change.label} today, run by run",
                       today, axis, compared=False))


def _share_at(change: Change, values: Sequence[float], level: float) -> float:
    return sum(1 for v in values
               if (v <= level if change.lower_better else v >= level)) / len(values)


def _after_scene(change: Change, today: float, axis: list[float]) -> Scene:
    after = _mean_sem(change.after)[0]
    was, now = (_share_at(change, v, today) for v in (change.before, change.after))
    averages = _shares(change, [today, after])
    say = (f"Now the same design with one difference. {change.name}. The average "
           f"goes from {averages[0]} to {averages[1]}, and {100 * now:.0f} % of runs "
           f"{'are at or below' if change.lower_better else 'reach'} "
           f"today's average, against {100 * was:.0f} % before.")
    return Scene("after", "With the change", say,
                 _dots(change, change.after, f"{change.label} with the change, run by run",
                       today, axis, compared=True))


def _gain_scene(change: Change) -> Scene:
    mean, sem = change.gain()
    scale = 100 if change.fraction else 1
    unit = "points" if change.fraction else change.units
    label = f"{'Change' if change.lower_better else 'Gain'} in {change.noun}"
    chart = charts.convergence([{"gain": scale * g} for g in change.gains], "gain",
                               label=label + (f" ({unit})" if unit else ""))
    chart.title = "Is the gain real?"
    chart.subtitle = "the band is +/- 2 standard errors; clear of the line means a real change"
    chart.marks = [{"kind": "target", "value": 0.0, "label": "no change",
                    "in_range": True}]
    chart.provenance = {**chart.provenance, "mean_label": (
        "average gain (points)" if change.fraction else "average change")}
    verdict = change.verdict()
    size, error = _signed(change, mean), _amount(change, 2 * sem, 2)
    if change.fraction:                 # "+0.451 ± 0.05 points"
        size = size.removesuffix(" points")
    word = "change" if change.lower_better else "gain"
    chart.caption = (f"After {len(change.gains):,} runs of each design the average "
                     f"{word} is {size} ± {error} (95 %).")
    title = {"better": "The gain is real", "worse": "It makes things worse",
             "unsure": "Too close to call"}[verdict]
    size, error = _signed(change, mean), error.removesuffix(" points")
    side = "above" if change.lower_better else "below"
    say = {"better": f"Could that be luck? The average {word} settles at "
                     f"{size}, give or take {error}. The "
                     "band stays clear of zero, so the change helps.",
           "worse": f"The average change settles at {size}, give or "
                    f"take {error}. The band stays {side} zero, so the "
                    "change does harm.",
           "unsure": f"The average change is {size}, give or take "
                     f"{error}. These runs cannot tell that from no "
                     "change at all. Run more trials before deciding."}[verdict]
    if verdict == "unsure" and abs(mean) > 2 * sem > 0:
        from raptor.api.scenarios.runner import SURE
        why = (f"{change.tested} changes were tested together and one can look "
               "good by luck" if change.bar() > SURE else
               "too few runs differ to rule out luck")
        say = (f"The average change is {size}, give or take {error}. That looks "
               f"clear of zero, but {why}. Run more trials before deciding.")
    if change.cost is not None:
        say += " " + _cost_words(*change.cost)
    return Scene("gain", title, say, chart)


def _cost_words(mean: float, sem: float) -> str:
    if abs(mean) <= 2 * sem or mean == 0:
        return "The cost of a run does not clearly change."
    return (f"A run costs {format_value(abs(mean), 'money')} "
            f"{'more' if mean > 0 else 'less'} on average.")


def _promise_scene(change: Change) -> Scene:
    higher = not change.lower_better
    chart = charts.ecdf([{change.field: v} for v in change.after], change.field,
                        label=change.label, units=change.units, higher_is_better=higher)
    chart.provenance = {**chart.provenance, "format": _format(change)}
    before = charts.exceedance_points(list(change.before), higher_is_better=higher)
    chart.title = f"Chance of reaching {change.noun}, before and after"
    chart.series = [{"name": "with the change", "points": chart.series[0]["points"]},
                    {"name": "today", "points": before}]
    chart.marks = []
    was, now = (charts._reached(points, 0.9)
                for points in (before, chart.series[0]["points"]))
    shown = _shares(change, [was, now])
    least = "at least" if higher else "at most"
    chart.caption = (f"9 runs in 10 reached {least} {shown[1]} with the change, "
                     f"and {shown[0]} today.")
    lead = f"What could you promise? 9 runs in 10 reach {least} "
    side = "above" if higher else "below"
    say = (f"{lead}{shown[0]}, with or without the change." if shown[0] == shown[1] else
           f"{lead}{shown[1]} with the change, against {shown[0]} today. Where the "
           f"coloured curve is {side} the grey one, the change helps.")
    return Scene("promise", "What you could promise", say, chart)


def scenes(changes: Sequence[Change]) -> list[Scene]:
    """Today's design, then each change in turn, all on one axis."""
    if not changes:
        return []
    out: list[Scene] = []
    for key in dict.fromkeys(change.field for change in changes):
        group = [change for change in changes if change.field == key]
        axis = _axis([v for change in group for v in (*change.before, *change.after)],
                     group[0].fraction)
        today = _mean_sem(group[0].before)[0]
        out.append(_today_scene(group[0], today, axis))
        for change in group:
            found = [_after_scene(change, today, axis), _gain_scene(change)]
            if min(len(change.before), len(change.after)) >= PROMISE_RUNS:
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
