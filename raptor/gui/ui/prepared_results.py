"""The slow part of showing a finished batch, done before the window shows it.

A batch's recorded plots are read back once at its end, every row of every
run: over a minute for 5,000 runs of a model with a capacity plot. On the GUI
thread that held the whole window, so whatever the user clicked next (often
the Event Log or Report Text) seemed to hang it. `prepare` does that work on
the batch's own thread and `ResultsDock.set_results(prepared=...)` only shows
it. The functions are the ones the dock uses itself, so the numbers are the
same either way.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

#: Points kept of each run for drawing (`ResultsDock._PLOT_POINTS_PER_RUN`).
POINTS_PER_RUN = 240


@dataclass(frozen=True)
class PreparedResults:
    ao_runs: list[dict[str, Any]] = field(default_factory=list)
    cap_runs: list[dict[str, Any]] = field(default_factory=list)
    cost_runs: list[dict[str, Any]] = field(default_factory=list)
    #: year-by-year windows, None when the model has none
    periods: dict[str, Any] | None = None
    #: `weak_metric.hier_time_shares` of every run
    hier_shares: dict[int, dict[str, float]] = field(default_factory=dict)


def hier_shares(report_data: Any) -> dict[int, dict[str, float]]:
    """Each hierarchy's share of time in each state, over every run."""
    from raptor.core.engine.weak_metric import hier_time_shares
    totals = getattr(report_data, "totals", None)
    if totals is not None and not totals.weak.get("weak_hiers"):
        return {}          # nothing recorded: do not read every run to see it
    return hier_time_shares(
        d.weak_hiers for d in report_data or () if getattr(d, "weak_hiers", None))


def prepare(*, ao_lines: Any, cap_lines: Any, cost_lines: Any, eor_lines: Any,
            attribution: dict[str, Any] | None, units: str, report_data: Any,
            points: int = POINTS_PER_RUN,
            pulse: Callable[[], None] | None = None,
            stage: Callable[[int, int, str], None] | None = None
            ) -> PreparedResults:
    """Everything `PreparedResults` holds. `pulse` is called often, so the
    caller can stop the work by raising; `stage(done, total, label)` says how
    far it is."""
    from raptor.gui.ui.results_graphs_mixin import ResultsGraphsMixin as graphs

    def say(done: int, label: str) -> None:
        if stage is not None:
            stage(done, 4, label)

    say(0, "availability plot")
    ao = graphs._parse_plot(ao_lines, "ao", points, progress=pulse)
    say(1, "capacity plot")
    outages = (attribution or {}).get("outages")
    yearly = bool(outages) and str(units or "").lower().startswith("hour")
    generated = float(((attribution or {}).get("capacity") or {}).get("generated") or 0.0)
    windows = None
    if yearly:
        from raptor.api.insight.periods import (
            HOURS_PER_YEAR, CapacityWindows, PeriodSpec, period_summary,
        )
        if generated > 0:
            windows = CapacityWindows(generated, outages or {}, PeriodSpec(HOURS_PER_YEAR))
    cap = graphs._parse_plot(cap_lines, "cap", points, progress=pulse,
                             each=windows.add if windows is not None else None)
    say(2, "cost plot")
    cost = graphs._parse_cost(cost_lines, eor_lines, progress=pulse)
    say(3, "year by year")
    periods = None
    if yearly:
        periods = period_summary(outages or {}, PeriodSpec(HOURS_PER_YEAR),
                                 capacity_windows=windows, generated=generated,
                                 rows=True, units=units)
    shares = hier_shares(report_data)
    say(4, "year by year")
    return PreparedResults(ao, cap, cost, periods, shares)
