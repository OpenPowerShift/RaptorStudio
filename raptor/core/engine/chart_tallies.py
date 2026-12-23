"""Running totals of the per-element figures some charts need.

The cost and component-failure charts read every run's per-element figures,
which a `RunBatch` keeps on disk: at 10,000 runs of a 340-block model that is
minutes of reading for each chart, each time it is drawn. These totals take
each run once, as it lands, so those charts cost the same after 10,000 runs
as after 10. The charts use the same classes to add up a plain list of runs.
"""
from __future__ import annotations

import math
from typing import Any

COST_PARTS = ("purchase", "operating", "sparing", "disposal")
#: The names of the two system-wide cost rows, as the Cost page's totals
#: line says them.
SYSTEM_DOWN_COST = "System down cost"
LOST_FLOW_COST = "Lost flow cost"


class Spread:
    """A per-run figure's sum and spread. A run it is absent from counts as
    0, so an element that first appears late needs no back-filling."""

    __slots__ = ("_m2", "count", "mean", "total")

    def __init__(self) -> None:
        self.total = 0.0
        self.count = 0
        self.mean = 0.0
        self._m2 = 0.0

    def add(self, value: float) -> None:
        self.total += value
        self.count += 1
        step = value - self.mean
        self.mean += step / self.count
        self._m2 += step * (value - self.mean)

    def sem(self, runs: int) -> float | None:
        """Standard error of the mean over `runs` runs (None under two runs
        or with no spread at all)."""
        if runs < 2:
            return None
        absent = max(0, runs - self.count)
        m2 = self._m2 + (self.mean ** 2 * self.count * absent / runs
                         if absent else 0.0)
        return math.sqrt(max(0.0, m2) / (runs - 1) / runs) or None


def _unique(name: str, taken: dict[str, Any], kind: str) -> str:
    """`name`, or "name (kind)" when a block already uses it."""
    return name if name not in taken else f"{name} ({kind})"


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class ElementCosts:
    """Mean cost a run of every part of the Grand total."""

    def __init__(self) -> None:
        self.runs = 0
        self._parts: dict[str, dict[str, float]] = {}
        self._spread: dict[str, Spread] = {}
        #: the name each (kind, key) row was given, so a pool that shares a
        #: block's name keeps the same suffix in every run
        self._named: dict[tuple[str, Any], str] = {}
        self._blocks: set[str] = set()

    def add(self, report: Any) -> None:
        cost = getattr(report, "cost", None)
        if cost is None:
            return
        self.runs += 1
        run: dict[str, float] = {}

        def add(kind: str, key: Any, name: str, part: str, amount: float) -> None:
            name = self._named.get((kind, key)) or self._named.setdefault(
                (kind, key),
                _unique(name, self._parts, kind) if kind != "block" else name)
            parts = self._parts.setdefault(name, {})
            parts[part] = parts.get(part, 0.0) + amount
            run[name] = run.get(name, 0.0) + amount

        for block_id, row in (getattr(cost, "blocks", {}) or {}).items():
            name = str(getattr(row, "name", block_id))
            self._blocks.add(name)
            split = {k: float(getattr(row, k, 0.0) or 0.0) for k in COST_PARTS}
            if not any(split.values()):          # only a total is known
                split["other"] = float(getattr(row, "total", 0.0) or 0.0)
            for key, value in split.items():
                add("block", block_id, name, key, value)
        for kind, part, rows in (
                ("pool", "spare_pool", getattr(cost, "spare_pools", {})),
                ("resource", "resource", getattr(cost, "resources", {})),
                ("event", "event", getattr(cost, "events", {}))):
            for key, row in (rows or {}).items():
                add(kind, key, str(getattr(row, "name", key)), part,
                    float(getattr(row, "total", 0.0) or 0.0))
        add("system", "red", SYSTEM_DOWN_COST, "downtime",
            float(getattr(cost, "system_down_cost", 0.0) or 0.0))
        add("system", "lost", LOST_FLOW_COST, "lost_flow",
            float(getattr(cost, "system_lost_flow_cost", 0.0) or 0.0))
        for name, amount in run.items():
            self._spread.setdefault(name, Spread()).add(amount)

    def rows(self) -> list[dict[str, Any]]:
        # A part that is 0 in every run (no red cost, no events) is no row;
        # a block is kept even at $0.
        return [{"name": name,
                 **{k: v / self.runs for k, v in parts.items()},
                 "total": sum(parts.values()) / self.runs,
                 "total_sem": self._spread[name].sem(self.runs)}
                for name, parts in self._parts.items()
                if any(parts.values()) or name in self._blocks]


class CostCategories:
    """Life-cycle cost in each category, summed over the runs."""

    def __init__(self) -> None:
        self.runs = 0
        self.totals = dict.fromkeys(
            ("capital", "operating", "repair", "pm", "spares", "resources",
             "downtime", "lost_flow"), 0.0)

    def add(self, report: Any) -> None:
        cost = getattr(report, "cost", None)
        if cost is None:
            return
        self.runs += 1
        totals = self.totals

        def value(row: Any, name: str) -> float:
            return float(getattr(row, name, 0.0) or 0.0)

        for row in (getattr(cost, "blocks", {}) or {}).values():
            totals["capital"] += value(row, "purchase")
            totals["operating"] += (value(row, "op_cost") + value(row, "idle_cost")
                                    + value(row, "sb_cost") + value(row, "done_cost")
                                    + value(row, "disposal"))
            totals["repair"] += value(row, "rep_cost") + value(row, "hold_cost")
            totals["pm"] += value(row, "pm_cost") + value(row, "pm_hold_cost")
            totals["spares"] += value(row, "sparing")
        for row in (getattr(cost, "events", {}) or {}).values():
            totals["operating"] += value(row, "total")
        for row in (getattr(cost, "spare_pools", {}) or {}).values():
            totals["spares"] += value(row, "total")
        for row in (getattr(cost, "resources", {}) or {}).values():
            totals["resources"] += value(row, "total")
        totals["downtime"] += value(cost, "system_down_cost")
        totals["lost_flow"] += value(cost, "system_lost_flow_cost")

    def means(self) -> dict[str, float] | None:
        """Mean cost in each category; None when no run has cost analysis."""
        if not self.runs:
            return None
        return {key: amount / self.runs for key, amount in self.totals.items()}


class ComponentFailures:
    """Each component's failures a run: its share of the run's component
    failures times their number."""

    def __init__(self) -> None:
        self.runs = 0
        self.failures = 0.0
        self.components: dict[str, Spread] = {}

    def add(self, count: Any, criticality: Any) -> None:
        if not _number(count):
            return
        self.runs += 1
        count = float(count)
        self.failures += count
        run: dict[str, float] = {}
        for item in (criticality or {}).values():
            name, share = str(item.get("name") or ""), item.get("failure")
            if name and _number(share):
                run[name] = run.get(name, 0.0) + float(share) * count
        for name, value in run.items():
            self.components.setdefault(name, Spread()).add(value)


class ChartTallies:
    """The totals above, for one batch: `RunBatch` adds each run once."""

    def __init__(self) -> None:
        self.count = 0
        self.costs = ElementCosts()
        self.categories = CostCategories()
        self.failures = ComponentFailures()

    def add(self, row: Any) -> None:
        self.count += 1
        self.costs.add(row)
        self.categories.add(row)
        self.failures.add(row.num_component_failures, row.criticality)


def tallies_of(rows: Any) -> ChartTallies | None:
    """The totals kept for `rows` (a `RunBatch`, or `RunRows` over one), or
    None when there are none for exactly these runs."""
    batch = getattr(rows, "batch", rows)
    kept = getattr(batch, "tallies", None)
    if isinstance(kept, ChartTallies) and kept.count == len(batch):
        return kept
    return None
