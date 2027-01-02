"""The quick simulation: the pattern on its own, with and without its effect.

The pattern's hierarchy is extracted as a standalone model (`api.isolate`) and
run on the ordinary engine, so spares, maintenance and every failure law count.
The same model is run again with the pattern's effect taken out; the two differ
by what the pattern adds or saves.
"""
from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from raptor.api.patterns.answers import Law, PatternError
from raptor.api.patterns.figures import value
from raptor.api.patterns.model import Plan, _Writer
from raptor.api.patterns.topology import find, rows_of, wrap
from raptor.core.fileio.typed import row_int
from raptor.core.patterns import parse_anchor


@dataclass(frozen=True)
class QuickResult:
    """Mean flows, in the model's flow unit, each with its 95 % interval."""
    runs: int
    span: float
    seed: int
    #: the flow with everything working
    full: float
    with_pattern: float
    with_ci: float
    without: float
    without_ci: float
    #: mean flow with the pattern less mean flow without it
    change: float
    change_ci: float
    hand: float | None = None

    @property
    def lost(self) -> float:
        return self.full - self.with_pattern

    def hand_agrees(self) -> bool | None:
        """Whether the hand figure lies within the simulation's interval,
        give or take the 2 % that the hand figure rounds away. None when there
        is nothing to compare: no hand figure, or runs in which nothing failed."""
        if self.hand is None or not self.with_ci > 0:
            return None
        return abs(self.lost - self.hand) <= 1.5 * self.with_ci + 0.02 * self.hand


def _mean_ci(values: list[float]) -> tuple[float, float]:
    n = len(values)
    mean = sum(values) / n
    if n < 2:
        return mean, math.nan
    spread = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))
    from raptor.api.scenarios.stopping import t_critical
    if spread < 1e-9 * max(1.0, abs(mean)):      # every run the same, but for rounding
        spread = 0.0
    return mean, t_critical(n - 1) * spread / math.sqrt(n)


def standalone(plan: Plan) -> Any:
    """The pattern as a model of its own."""
    import copy

    from raptor.api import isolate
    model, record = plan.model, plan.record
    anchor = parse_anchor(plan.anchor)
    hid = (anchor[1] if anchor and anchor[0] == "hier"
           and anchor[1] != record.get("isolation") else None)
    if hid is None:                      # only for this run
        model = copy.deepcopy(model)
        hid = wrap(model, find(model, record["kind"], record["members"]),
                   record, record["kind"])
    try:
        out, _record = isolate.extract(model, hid, {"streams": "separate"})
    except isolate.IsolationError:       # more draws than separate streams
        try:
            out, _record = isolate.extract(model, hid)
        except isolate.IsolationError as exc:
            raise PatternError(f"The pattern cannot be run on its own: {exc}") from exc
    return out


def _without(model: Any, record: dict) -> Any:
    """The same model with the pattern's effect taken out."""
    import copy
    out = copy.deepcopy(model)
    out.out_of_service = {**(out.out_of_service or {}),
                          **{f"block:{i}": "linked" for i in record["added"]}}
    blocks = {row_int(r.get("ID"), 0): r for r in rows_of(out, "BLOCK_DATA")}
    writer = _Writer(out)
    for oid, laws in (record.get("base") or {}).items():
        for which, law in laws.items():
            writer.law(blocks[int(oid)], which, Law(law["code"], list(law["params"])))
    return out


def _run(model: Any, runs: int, seed: int, stop: Callable[[], bool],
         sink: list[Any]) -> list[float]:
    from raptor.api.results import capacity_values
    from raptor.core.engine.runner import run_simulation_with_reports
    run_simulation_with_reports(model, num_runs=runs, report_sink=sink, seed=seed,
                                collect_logs=False, stop_check=stop)
    return [float((capacity_values(report) or {}).get("mean_flow") or 0.0)
            for report in sink]


def simulate(plan: Plan, *, runs: int = 1000, seed: int = 1,
             seconds: float | None = None,
             stop: Callable[[], bool] = lambda: False,
             progress: Callable[[float], None] = lambda _done: None) -> QuickResult:
    """Run the pattern on its own, up to `runs` times with it and as often
    without it. `seconds` ends it sooner, with the runs done by then; `stop`
    ends it with a `PatternError`. `progress` is told how much is done, 0 to 1."""
    from raptor.core.fileio.builder import set_fields
    record = plan.record
    model = standalone(plan)
    span = value(record["answers"]["span"], plan.model.rates)
    row = rows_of(model, "SYSTEM_DATA")[0]
    set_fields(row, TerminationType="TimeSim", TermCondition=float(span),
               StartStats=0.0, NumRuns=float(runs), weakAnalysis=0, costAnalysis=0,
               capacityAnalysis=1)
    model.experiment = None
    full = float(row_int(row.get("flowGenerated"), 0))
    begun = time.monotonic()
    ends = begun + seconds / 2 if seconds else math.inf
    sink: list[Any] = []

    def first_stop() -> bool:
        now = time.monotonic()
        progress(0.5 * min(1.0, max(len(sink) / runs, (now - begun) / (ends - begun)
                                    if seconds else 0.0)))
        return stop() or now > ends
    first = _run(model, runs, seed, first_stop, sink)
    if stop() or not first:
        raise PatternError("The quick simulation was stopped before a run ended")
    after: list[Any] = []

    def second_stop() -> bool:
        progress(0.5 + 0.5 * min(1.0, len(after) / len(first)))
        return stop()
    second = _run(_without(model, record), len(first), seed, second_stop, after)
    if stop() or not second:
        raise PatternError("The quick simulation was stopped before a run ended")
    n = min(len(first), len(second))
    first, second = first[:n], second[:n]
    a, a_ci = _mean_ci(first)
    b, b_ci = _mean_ci(second)
    change, change_ci = _mean_ci([x - y for x, y in zip(first, second)])
    return QuickResult(n, span, seed, full, a, a_ci, b, b_ci, change, change_ci,
                       plan.figures.hand)


__all__ = ["QuickResult", "simulate", "standalone"]
