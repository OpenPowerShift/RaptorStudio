"""One element's cost as a metric: `Cost:Crane`, `Cost:spare_pool:Gearboxes`.

The result metrics hold the costs of the whole system. What one resource,
spare pool, block, event or hierarchy cost is a row of the Final Results
report; a run keeps those totals in `cost_lines.json`, and the surfaces that
take metric names (`raptor run --metrics`, sweep, compare, and the MCP tools
of the same names) look them up here when they are asked for by name.
"""
from __future__ import annotations

import difflib
import json
import math
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from raptor.api.results import Metric

PREFIX = "Cost:"

FILE_NAME = "cost_lines.json"

#: The kind in `Cost:<kind>:<name>` -> the `CostRunReport` table it reads.
KINDS = {"resource": "resources", "spare_pool": "spare_pools",
         "block": "blocks", "event": "events", "hierarchy": "hiers"}


class _Stat:
    """A running mean and deviation (Welford), without keeping every run."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.count = 0
        self.mean = 0.0
        self.squares = 0.0
        self.low = math.inf
        self.high = -math.inf

    def add(self, value: float) -> None:
        self.count += 1
        step = value - self.mean
        self.mean += step / self.count
        self.squares += step * (value - self.mean)
        self.low = min(self.low, value)
        self.high = max(self.high, value)

    def to_dict(self) -> dict[str, Any]:
        stdev = (math.sqrt(self.squares / (self.count - 1))
                 if self.count > 1 else None)
        return {"min": self.low, "mean": self.mean, "max": self.high,
                "stdev": stdev,
                "sem": None if stdev is None else stdev / math.sqrt(self.count)}


class Collector:
    """Adds up each element's total cost, a run at a time."""

    def __init__(self) -> None:
        self._stats: dict[tuple[str, Any], _Stat] = {}

    def add(self, cost: Any) -> None:
        if cost is None:
            return
        for kind, table in KINDS.items():
            for key, row in (getattr(cost, table, None) or {}).items():
                stat = self._stats.get((kind, key))
                if stat is None:
                    stat = self._stats[(kind, key)] = _Stat(row.name)
                stat.add(float(row.total))

    def write(self, folder: Path) -> None:
        """Write the run's file; nothing when the run had no cost analysis."""
        if self._stats:
            (folder / FILE_NAME).write_text(json.dumps([
                {"kind": kind, "name": stat.name, **stat.to_dict()}
                for (kind, _key), stat in self._stats.items()]))


def is_cost_line(metric: str) -> bool:
    return metric.strip().lower().startswith(PREFIX.lower())


def read(workspace: Any, run_id: str | None) -> list[dict[str, Any]]:
    """The cost lines a run kept: `kind`, `name` and the statistics. Empty
    without cost analysis, and for a run stored before they were kept."""
    if not run_id:
        return []
    from raptor.api.run import run_dir
    try:
        return json.loads((run_dir(workspace, run_id) / FILE_NAME).read_text())
    except (OSError, ValueError):
        return []


def _parts(metric: str) -> tuple[str | None, str]:
    text = metric.strip()[len(PREFIX):].strip()
    kind, sep, name = text.partition(":")
    if sep and kind.strip().lower() in KINDS:
        return kind.strip().lower(), name.strip()
    return None, text


def find(lines: list[dict[str, Any]], metric: str) -> Metric | None:
    """The line that `metric` names, or None. `ValueError` when the name
    belongs to several elements and the kind is not given."""
    kind, name = _parts(metric)
    found = [line for line in lines if line["name"].lower() == name.lower()
             and kind in (None, line["kind"])]
    if not found:
        return None
    if len(found) > 1:
        kinds = list(dict.fromkeys(line["kind"] for line in found))
        if len(kinds) == 1:
            raise ValueError(f"{metric}: {len(found)} elements of the kind "
                             f"{kinds[0]} have this name")
        raise ValueError(
            f"{metric} could be " + " or ".join(
                f"{PREFIX}{k}:{found[0]['name']}" for k in kinds)
            + "; give the kind")
    line = found[0]
    label = PREFIX + (f"{kind}:" if kind else "") + line["name"]
    return Metric(name=label, **{k: line[k] for k in
                                 ("min", "mean", "max", "stdev", "sem")})


def wanted(metrics: Iterable[str] | None) -> list[str]:
    return [m for m in metrics or () if is_cost_line(m)]


def add_to_summaries(workspace: Any, entries: list[dict[str, Any]],
                     metrics: Iterable[str] | None) -> list[str]:
    """Add the cost lines named in `metrics` to each entry's `summary` (an
    entry has a `run_id` too). Returns a sentence for each one that no entry
    has: which lines there are, or that cost analysis was off."""
    names = wanted(metrics)
    if not names:
        return []
    missing = dict.fromkeys(names)
    have: dict[str, None] = {}
    for entry in entries:
        lines = read(workspace, entry.get("run_id"))
        have.update(dict.fromkeys(line["name"] for line in lines))
        for name in names:
            metric = find(lines, name)
            if metric is not None:
                entry.setdefault("summary", {})[metric.name] = metric.to_dict()
                missing.pop(name, None)
    if not missing:
        return []
    return [_not_found(_parts(name)[1], list(have)) for name in missing]


def _not_found(name: str, have: list[str]) -> str:
    """Why `name` is no cost line, with the nearest names or the first few."""
    if not have:
        return (f"no cost line named {name!r}: the run has none, because "
                "cost analysis was off")
    by_fold = {n.lower(): n for n in have}
    near = [by_fold[n] for n in difflib.get_close_matches(
        name.lower(), by_fold, n=3)]
    if near:
        return f"no cost line named {name!r}; did you mean {' or '.join(near)}?"
    more = len(have) - 8
    return (f"no cost line named {name!r}; this run has {', '.join(have[:8])}"
            + (f" and {more} more" if more > 0 else ""))
