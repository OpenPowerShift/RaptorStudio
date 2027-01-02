"""The results as a sequence: charts that draw themselves, in story order.

A static page answers every question at once, and a reader new to Monte Carlo
has to know which one to ask first. Here the same charts are shown one at a
time, each drawn the way the simulation produced it: runs land one by one,
the mean settles, every run lives out its life side by side, and only then
does the chart say what the loss is made of and who causes it.

Two rules keep a moving chart honest:

* **The last frame is the chart.** Movement only decides how much of a
  finished `ChartSpec` is visible (`grown`, or a left-to-right sweep). Axes
  are fitted to the finished chart, so nothing rescales on the way, and a
  reader who skips the movement misses nothing.
* **Things appear in the order they happened or rank.** Dots land in run
  order, time charts sweep along time, rankings start from the largest.

`scenes` builds the sequence. The GUI's story player and the web page
(`raptor.render.story_html`) both show it, and both leave movement out when
the reader has asked for reduced motion. Nothing here imports Qt.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from raptor.api.insight import charts
from raptor.api.insight.attribution import CAUSE_LABELS
from raptor.api.insight.axes import format_value, pct
from raptor.api.insight.charts import ChartSpec
from raptor.api.insight.leaders import join_names, tied_with_top
from raptor.api.insight.story import FRACTION_FIELDS, Story

#: How each chart kind draws itself: "steps" (item by item) or "sweep"
#: (left to right). A kind that is not here is shown finished.
MOTION: dict[str, str] = {
    "dot_plot": "steps", "pareto": "steps", "capacity_pareto": "steps",
    "stacked_bars": "steps",
    "waterfall": "steps",
    "convergence": "sweep", "curve": "sweep", "ribbon": "sweep",
    "timeline": "sweep", "exceedance": "sweep", "fan": "sweep",
}

#: The most runs shown as single dots; the rest are counted in the subtitle.
DOT_RUNS = 60
#: Rows of the run-by-run ribbon, and bars of the last ranking.
RIBBON_ROWS = 60
TOP = 8
#: Fewer runs than this and "the average settles" shows nothing settling.
SETTLE_RUNS = 10


def motion(spec: ChartSpec | None) -> str:
    """"steps", "sweep" or "" (nothing to animate)."""
    if spec is None or not spec.series:
        return ""
    return MOTION.get(spec.kind, "")


def draw_seconds(spec: ChartSpec | None) -> float:
    """How long a chart takes to draw itself; 0 for one with no motion."""
    return {"steps": 4.0, "sweep": 5.0}.get(motion(spec), 0.0)


def grown(reveal: float | None, index: int, count: int) -> float:
    """How much of item `index` of `count` is drawn at `reveal` (0 to 1).

    Items follow one another; None is the finished chart."""
    if reveal is None or reveal >= 1.0:
        return 1.0
    return max(0.0, min(1.0, max(0.0, reveal) * max(1, count) - index))


def landing_levels(levels: Sequence[tuple[float, int]]) -> list[tuple[float, int]]:
    """A dot plot's stacking for dots that arrive in the given order.

    `stack_dots` numbers a column by value, so in run order the third dot of
    a column could land before the first and hang in the air."""
    height: dict[float, int] = {}
    out = []
    for x, _level in levels:
        out.append((x, height.get(x, 0)))
        height[x] = height.get(x, 0) + 1
    return out


@dataclass(frozen=True)
class Scene:
    """One step of the sequence: a sentence or two and the chart behind it."""
    key: str
    title: str
    say: str
    chart: ChartSpec

    @property
    def draw_seconds(self) -> float:
        """How long the chart takes to draw itself."""
        return draw_seconds(self.chart)

    @property
    def hold_seconds(self) -> float:
        """How long the finished chart stays: time to read the words."""
        return max(3.0, 1.5 + 0.28 * len(self.say.split()))


def _shown(value: float, field_name: str, units: str, digits: int = 5) -> str:
    fmt = charts.value_format(field_name, units)
    text = format_value(value, fmt, digits)
    return text if fmt or not units else f"{text} {units}"


def _values(per_run: Sequence[dict[str, Any]], field_name: str) -> list[float]:
    return charts._values(list(per_run), field_name)


def _runs_scene(values: list[float], story: Story) -> Scene:
    head = story.headline
    assert head is not None
    sample = values[:DOT_RUNS]
    low, high = min(values), max(values)
    higher = head.op not in ("<=", "<")
    subtitle = "one dot per run, landing in the order they ran"
    if len(sample) < len(values):
        subtitle += f"; the first {len(sample)} of {len(values):,} runs"
    if low == high:
        say = (f"The same system was run {len(values):,} times with different luck. "
               f"Every run gave {head.label.lower()} "
               f"{_shown(low, head.field, story.units)}.")
    else:
        say = (f"The same system was run {len(values):,} times with different luck: "
               f"when parts fail, and how long repairs take. {head.label} came out "
               f"anywhere from {_shown(low, head.field, story.units)} to "
               f"{_shown(high, head.field, story.units)}.")
    if head.target is not None and story.proportion:
        say += f" {story.proportion[:1].upper()}{story.proportion[1:]}."
    chart = ChartSpec(
        "dot_plot", f"{head.label}, run by run", subtitle, head.label, "runs",
        series=[{"name": "runs", "values": sample,
                 "dots": [{"value": v, "count": 1} for v in sample]}],
        marks=([{"kind": "target", "value": head.target}]
               if head.target is not None else []),
        caption=("Filled dots met the target, hollow dots missed it."
                 if head.target is not None else ""),
        provenance={"runs": len(values), "units": story.units,
                    "format": charts.value_format(head.field, story.units),
                    "measure": head.field, "higher_is_better": higher,
                    # painters stack these in landing order
                    "arrival": True})
    return Scene("runs", "Each run is one possible future", say, chart)


def _settle_scene(per_run: list[dict[str, Any]], story: Story) -> Scene:
    head = story.headline
    assert head is not None and head.value is not None
    chart = charts.convergence(per_run, head.field, target=head.target,
                               label=head.label)
    margin = head.margin or 0.0
    spread = (f"{100 * margin:.2g} points" if head.field in FRACTION_FIELDS
              else _shown(margin, head.field, story.units, 2))
    say = (f"One run is luck; the average of many is an answer. {head.label} settles "
           f"at {head.value_text}, give or take {spread} (95 %).")
    if head.close:
        say += (" That is too close to the target to call: more runs would "
                "decide it.")
    elif head.met is not None:
        say += f" The target is {'met' if head.met else 'missed'}."
    return Scene("settle", "The average settles", say, chart)


def _lives_scene(per_run: list[dict[str, Any]], attribution: dict[str, Any]
                 ) -> Scene | None:
    chart = charts.ensemble_ribbon(attribution, RIBBON_ROWS, per_run=per_run)
    if not any(row["red"] or row.get("yellow") for row in chart.series):
        return None
    worst = chart.series[-1]
    lost = worst["downtime"] / worst["span"]
    degraded = bool(chart.provenance.get("degraded"))
    # a compact run keeps its partly-down share but not when it happened, so
    # the rows cannot show it: green must not be called "working" then
    hidden = max((float(row.get("yellow_percent") or 0.0) for row in per_run),
                 default=0.0) > 0 and not degraded
    say = ("Time runs from left to right and each row is one run"
           + (": green is working, amber is partly down, red is fully down."
              if degraded else
              ": red is fully down; green is up, at full or reduced output."
              if hidden else ": green is working, red is down."))
    say += (f" The worst run, at the bottom, was fully down {pct(lost)} of the time."
            if lost > 0 else " No run took the whole system down.")
    return Scene("lives", "Every run, side by side", say, chart)


def _loss_scene(per_run: list[dict[str, Any]], attribution: dict[str, Any],
                target: float | None) -> Scene | None:
    from raptor.api.insight.measures import availability_ladder
    chart = charts.downtime_waterfall(attribution, target=target,
                                      ladder=availability_ladder(per_run))
    if not chart.series or chart.provenance.get("operational") is None:
        return None
    total = sum(float(step["value"]) for step in chart.series)
    largest = max(chart.series, key=lambda step: float(step["value"]))
    if total <= 0:
        return None
    say = (f"Start from a perfect system and take away each kind of downtime. "
           f"{100 * total:.3g} points are lost")
    say += (f", all of it {str(largest['name']).lower()}." if len(chart.series) == 1
            else f"; {str(largest['name']).lower()} takes "
                 f"{pct(float(largest['value']) / total)} of that.")
    return Scene("loss", "Where the availability goes", say, chart)


def _who_scene(story: Story, attribution: dict[str, Any]) -> Scene | None:
    capacity = story.drivers_measure == "lost capacity"
    chart = (charts.lost_capacity_pareto(attribution, top=TOP) if capacity
             else charts.downtime_pareto(attribution, top=TOP))
    if not chart.series or not story.drivers:
        return None
    lead = story.drivers[0]
    tied = tied_with_top([(float(row["value"]), row.get("sem"))
                          for row in chart.series], pct)
    names = [str(chart.series[i]["name"]) for i in tied]
    if len(names) > 1:
        # the runs cannot rank these, so the words must not either
        named = (join_names(names) if len(names) <= 3 else
                 f"{names[0]} and {len(names) - 1} others")
        say = (f"{named} share the lead: these runs cannot tell them apart. "
               f"{lead.name} causes about {pct(lead.share, 2)} of the "
               f"{story.drivers_measure}")
    else:
        say = f"{lead.name} causes {pct(lead.share)} of the {story.drivers_measure}"
    if lead.causes:
        cause = max(lead.causes, key=lambda name: lead.causes[name])
        say += f", mostly {CAUSE_LABELS.get(cause, cause).lower()}"
    say += "."
    # many small parts can outweigh the tallest bar: say so, or the chart
    # sends the reader to the wrong place (a farm's twelve turbines)
    groups = [line for line in story.hierarchies if line.share > 0]
    together = sum(line.share for line in groups)
    if capacity and len(groups) > 1 and together > lead.share:
        say += (f" But look beyond the tallest bar: the {len(groups)} top-level "
                f"hierarchies together lose {pct(together)}.")
    return Scene("who", "Who is behind it", say, chart)


def _sure_scene(per_run: list[dict[str, Any]], story: Story) -> Scene:
    head = story.headline
    assert head is not None
    chart = charts.ecdf(per_run, head.field, label=head.label, target=head.target,
                        units=story.units,
                        higher_is_better=head.op not in ("<=", "<"))
    say = ("So what can you promise? Read along the bottom to a share of the runs, "
           f"then across to what they reached. {chart.caption}")
    return Scene("promise", "What you can promise", say, chart)


def scenes(story: Story | None, per_run: Sequence[dict[str, Any]],
           attribution: dict[str, Any] | None = None) -> list[Scene]:
    """The sequence for one result set; a scene with nothing to say is left
    out. `story` is the Story shown beside it, so the words agree."""
    if story is None or story.headline is None or story.headline.value is None:
        return []
    rows = list(per_run)
    head = story.headline
    values = _values(rows, head.field)
    if not values:
        return []
    out: list[Scene | None] = [_runs_scene(values, story)]
    varies = min(values) < max(values)
    # reliability is 0 or 1 in each run: its curve of chances says nothing
    graded = varies and len(set(values)) > 2
    if len(values) >= SETTLE_RUNS and varies:
        out.append(_settle_scene(rows, story))
    if attribution:
        if (attribution.get("outages") or {}).get("runs"):
            out.append(_lives_scene(rows, attribution))
        if story.drivers_measure != "lost capacity":
            out.append(_loss_scene(rows, attribution, head.target
                                   if head.field == "availability" else None))
        out.append(_who_scene(story, attribution))
    if graded and len(values) >= SETTLE_RUNS:
        out.append(_sure_scene(rows, story))
    found = [scene for scene in out if scene is not None]
    for scene in found:
        charts.with_currency_stamp(scene.chart)
    return found


def from_run(workspace: Any, run_id: str,
             requirements: list[dict[str, Any]] | None = None,
             capacity_target: float | None = None) -> tuple[Story, list[Scene]]:
    """(Story, scenes) for a stored run, for the command line and scripts."""
    from raptor.api.insight import drivers, story as story_module
    from raptor.api.run import run_dir
    from raptor.api.run_tables import read_per_run
    built = story_module.from_run(workspace, run_id, requirements=requirements,
                                  capacity_target=capacity_target)
    try:
        attribution = drivers.with_outages(workspace, run_id,
                                           drivers.read(workspace, run_id))
    except drivers.NoAttribution:
        attribution = None
    per_run = read_per_run(run_dir(workspace, run_id), run_id) or []
    return built, scenes(built, per_run, attribution)
