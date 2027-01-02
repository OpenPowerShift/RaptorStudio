"""Costs paid each year whatever fails: salaries, insurance, a land lease.

The model keeps them as amounts a year by name (`RbdFile.fixed_costs`). Like
the currency they are for reporting: the simulation does not use them, the
Grand total leaves them out, and a change needs no new run. They are counted
for the same time as the Grand total, from where the statistics start to the
end of each run.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from raptor.api.insight.periods import year_length
from raptor.core.fileio.rbds import clean_fixed_costs


@dataclass(frozen=True)
class FixedCosts:
    """The fixed costs of a run, as means over its trials."""
    costs: dict[str, float]
    #: The years that were counted, on average.
    years: float
    #: The mean Grand total.
    grand_total: float

    @property
    def a_year(self) -> float:
        return sum(self.costs.values())

    @property
    def total(self) -> float:
        return self.a_year * self.years

    @property
    def with_grand_total(self) -> float:
        return self.grand_total + self.total


def fixed_costs_of(rbd: Any) -> dict[str, float]:
    """The model's fixed yearly costs, by name."""
    return clean_fixed_costs(getattr(rbd, "fixed_costs", None))


def problem(units: str | None) -> str | None:
    """Why a model that counts `units` cannot have fixed yearly costs."""
    if year_length(units) is not None:
        return None
    return ("Fixed yearly costs need a model that counts time; this model "
            f"counts {units or 'something else'}.")


def for_runs(costs: Mapping[str, float] | None, units: str | None,
             ends: Sequence[float | None], grand_totals: Sequence[float | None],
             start: float = 0.0) -> FixedCosts | None:
    """`costs` over the runs that ended at `ends`, or None when the model has
    none, does not count time or ran without cost analysis."""
    year = year_length(units)
    totals = [v for v in grand_totals if v is not None]
    times = [v for v in ends if v is not None]
    if not costs or year is None or not totals or not times:
        return None
    counted = [max(0.0, end - start) / year for end in times]
    return FixedCosts(dict(costs), sum(counted) / len(counted),
                      sum(totals) / len(totals))


__all__ = ["FixedCosts", "fixed_costs_of", "for_runs", "problem"]
