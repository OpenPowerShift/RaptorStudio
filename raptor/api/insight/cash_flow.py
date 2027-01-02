"""What each year costs, in each category: the cash flow of a run.

It is for an economic study outside the program, such as a net present value
(NPV). Nothing here is discounted.

* **Year 0** is what was bought before the first year: purchases, and the
  first stock of spares and resources.
* **Years 1 to N** start where the statistics start, as the Grand total does.
  The last one can be shorter than a year.
* The years of a run add up to its Grand total.

The interim cost report has running totals at the times it was sampled. Where
a year ends between two samples, its cost is read off the line between them,
and a bill can fall in the wrong year. `interval` is the sampling interval at
which every year ends on a sample.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from raptor.api.insight.cost_series import CATEGORIES, _interp, _quantile, cumulative

#: A year end and a sample are the same moment within this part of a year...
_SAME = 1e-9
#: ...or within the six decimals that the report gives its times.
_PRINTED = 1e-6


@dataclass
class Year:
    """One year of one run."""
    run: int
    year: int
    #: In years: 0 for year 0, less than 1 for a part-year at the end.
    length: float
    costs: dict[str, float]

    @property
    def total(self) -> float:
        return sum(self.costs.values())


@dataclass
class CashFlow:
    runs: int
    years: list[Year]
    #: Every year of every run ends on a sample.
    exact: bool


def interval(year: float, start: float) -> float:
    """The longest sampling interval, a year or an even part of it, that has
    a sample at each year end after `start`; a twelfth of a year if none has."""
    for parts in range(1, 13):
        step = year / parts
        if abs(start / step - round(start / step)) * step <= _SAME * year:
            return step
    return year / 12


def _bought_first(row: dict[str, list[float]]) -> dict[str, float]:
    """Year 0: the amounts that are in every sample from the first one on."""
    return {"capital": row["purchase"][0],
            "spares": row["block_first"][0] + row["pool_first"][0],
            "resources": row["resource_first"][0]}


def cash_flow(runs: list[dict[str, list[float]]], year: float,
              start: float = 0.0) -> CashFlow:
    """The years of `runs` (`cost_series.load_runs`), counted from `start`."""
    out: list[Year] = []
    exact = True
    near = max(_SAME * year, _PRINTED)
    for number, row in enumerate(runs, 1):
        # The totals start again at `start`: an earlier sample is not counted.
        keep = [i for i, t in enumerate(row.get("t") or []) if t > start + near]
        if not keep:
            continue
        kept = {key: [values[i] for i in keep] for key, values in row.items()}
        first = _bought_first(kept)
        times = [start, *kept["t"]]
        totals = {key: [first.get(key, 0.0), *values]
                  for key, values in cumulative(kept).items()}
        out.append(Year(number, 0, 0.0,
                        {key: first.get(key, 0.0) for key in CATEGORIES}))
        end, index, low = times[-1], 1, start
        while low < end - near:
            high = min(start + index * year, end)
            if end - high <= near:
                high = end
            exact = exact and any(abs(t - high) <= near for t in times)
            out.append(Year(number, index, (high - low) / year, {
                key: _interp(times, values, high) - _interp(times, values, low)
                for key, values in totals.items()}))
            index, low = index + 1, high
    return CashFlow(len(runs), out, exact)


def mean_years(flow: CashFlow) -> list[dict[str, Any]]:
    """Each year over the runs. A run that ended before a year counts as 0 in
    it, so that the means add up to the mean Grand total."""
    found: dict[int, list[Year]] = {}
    for item in flow.years:
        found.setdefault(item.year, []).append(item)
    rows = []
    for index, items in sorted(found.items()):
        none = flow.runs - len(items)
        totals = sorted([0.0] * none + [item.total for item in items])
        rows.append({
            "year": index, "runs": len(items),
            "length": sum(item.length for item in items) / len(items),
            "costs": {key: sum(item.costs[key] for item in items) / flow.runs
                      for key in CATEGORIES},
            "total": sum(totals) / flow.runs,
            "p10": _quantile(totals, 0.10), "p90": _quantile(totals, 0.90)})
    return rows


__all__ = ["CashFlow", "Year", "cash_flow", "interval", "mean_years"]
