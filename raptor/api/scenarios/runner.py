"""What-if scenarios compared on shared seeds (WP-3.1).

A scenario is the open model plus a short list of `PATH=VALUE` changes
(`raptor.api.paths`), never a second file.  Base and every scenario run with
the same seed, and the comparison is on paired differences.

The streams run on from one trial into the next (as in Raptor 7), so the
two runs stay in step only until the change first moves an event; after
that they draw different numbers. Measured on the book's models the pairing
removes a few per cent of the variance, often none. The comparison stays
unbiased and its standard error is from the paired differences, so it is
honest; `variance_reduction` reports what pairing actually bought. True
per-trial common random numbers would need the engine to re-seed each
trial, which Raptor 7 does not do.
"""
from __future__ import annotations
from raptor.api.insight.axes import pct

import math
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from raptor.api.batch import Deadline, cut_short, run_variants
from raptor.api.limits import DEFAULT_STUDY_TIMEOUT_S
from raptor.api.run import run_dir
from raptor.api.run_tables import read_per_run

#: The metrics a comparison reports.
METRICS: tuple[str, ...] = (
    "availability", "reliability", "mtbde", "mdt",
    "capacity_weighted_availability", "lost_flow", "grand_total",
)
LABELS = {
    "availability": "Availability",
    "reliability": "Reliability",
    "mtbde": "Time between outages",
    "mdt": "Time down per outage",
    "capacity_weighted_availability": "Delivered capacity fraction",
    "lost_flow": "Lost flow",
    "grand_total": "Grand total",
}
UNITS = {"mtbde": "time", "mdt": "time", "lost_flow": "flow",
         "grand_total": "cost"}
FRACTIONS = {"availability", "reliability",
             "capacity_weighted_availability"}
#: Metrics where a smaller value is the better one.
LOWER_IS_BETTER = frozenset({"mdt", "lost_flow", "grand_total"})


@dataclass(frozen=True)
class Scenario:
    name: str
    changes: tuple[str, ...] = ()
    note: str = ""

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> Scenario:
        return cls(str(row.get("name") or "Scenario"),
                   tuple(str(change) for change in row.get("changes") or ()),
                   str(row.get("note") or ""))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Comparison:
    trials: int
    seed: int | None
    base: dict[str, Any]
    rows: list[dict[str, Any]]
    #: the first scenario's; each row carries its own `variance_reduction`
    variance_reduction: dict[str, float | None] = field(default_factory=dict)
    requirements: list[dict[str, Any]] = field(default_factory=list)
    caption: str = ""
    note: str = ""
    #: Set when the time limit or a cancel stopped the study before every
    #: run finished: say so wherever the numbers are shown.
    cut_short: str | None = None
    #: Worker processes: the numbers depend on it (one core and several give
    #: different streams), so the header says it.
    workers: int = 1
    #: The measure the caption and the GUI table lead with (`lead_metric`).
    metric: str = "availability"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _values(rows: list[dict], key: str) -> list[float]:
    out: list[float] = []
    for row in rows:
        value = row.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            number = float(value)
            if math.isfinite(number):
                out.append(number)
    return out


def lead_metric(base_metrics: dict[str, Any], missions: bool = False) -> str:
    """The measure a comparison is judged on, in the results Story's order.

    A capacity model loses most of its energy without stopping the system,
    so availability alone called a 37-SE gain in delivered capacity "noise".
    A model with `missions` (`counts_missions`) asks how many missions
    succeed; its availability also counts the time between them (#801)."""
    capacity = base_metrics.get("capacity_weighted_availability") or {}
    if capacity.get("mean") is not None:
        return "capacity_weighted_availability"
    if missions and (base_metrics.get("reliability") or {}).get("mean") is not None:
        return "reliability"
    return "availability"


def counts_missions(rbd: Any) -> bool:
    """Whether the model's question is "does the mission succeed?": it has a
    mission phase, or it is made of events only. Such a model has nothing
    that fails in time, whatever length its run is given."""
    from raptor.api.insight.attribution import model_phases
    if any(phase["mission"] for phase in model_phases(rbd) or ()):
        return True

    def filled(section: str) -> bool:
        found = getattr(rbd, "sections", {}).get(section)
        return any(str(row.get("ID", "0")) != "0"
                   for row in getattr(found, "rows", None) or ())
    return filled("EVENT_DATA") and not filled("BLOCK_DATA")


def shown_metrics(comparison: Any) -> list[str]:
    """The measures the comparison has a number for, in the usual order."""
    base = (comparison.base or {}).get("metrics") or {}
    return [key for key in METRICS
            if (base.get(key) or {}).get("mean") is not None]


def _stat(values: list[float]) -> dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"mean": None, "sem": None, "n": 0}
    mean = sum(values) / n
    sem = (math.sqrt(sum((value - mean) ** 2 for value in values)
                     / (n - 1) / n) if n > 1 else None)
    return {"mean": mean, "sem": sem, "n": n}


#: A smaller relative difference is the rounding of two sums, not a change.
RESIDUE = 1e-12
#: Above this many trials that differ, the t test is as good as the exact one.
_EXACT_TRIALS = 1000


def _differences(base: Sequence[float], other: Sequence[float]) -> list[float]:
    """other - base, trial by trial. The rounding residue of a trial whose
    events only moved (1.9e-16 points) is no difference."""
    return [0.0 if abs(b - a) <= RESIDUE * max(abs(a), abs(b)) else b - a
            for a, b in zip(base, other, strict=False)]


def trial_values(rows: Sequence[dict], key: str) -> list[float]:
    """One number per trial whose average is the measure's mean; [] when
    fewer than two trials have the measure.

    A trial can lack a measure (time down per outage, when it had none).
    Dropping it would shift the later trials against Base's, so it stays, as
    the influence its absence has on the mean of the others: the average is
    unchanged, and trial i can still be paired with trial i. With every
    value there, these are the values themselves."""
    found = [_values([row], key) for row in rows]
    present = [value[0] for value in found if value]
    if len(present) < 2:
        return []
    if len(present) == len(found):
        return present
    mean = sum(present) / len(present)
    weight = len(found) / len(present)
    return [mean + weight * (value[0] - mean) if value else mean
            for value in found]


def _sign_chance(deltas: Sequence[float]) -> float:
    """The exact chance that luck alone gives a lead this large or larger, for
    the direction that leads, when each trial only passes or fails."""
    up = sum(1 for d in deltas if d > 0)
    down = sum(1 for d in deltas if d < 0)
    n = up + down
    return sum(math.comb(n, k) for k in range(max(up, down), n + 1)) / 2 ** n


def _paired(base: list[float], other: list[float], lower_better: bool = False,
            freedom: int | None = None) -> tuple[dict[str, Any], float | None]:
    """Mean paired difference (other - base) and the chance it is better.

    "Better" is an increase, or a decrease for a metric in
    `LOWER_IS_BETTER` such as time down or cost. `freedom` is the degrees of
    freedom, when fewer trials than these have the measure.
    """
    n = min(len(base), len(other))
    if n < 2:
        return _stat([]), None
    base, other = base[:n], other[:n]
    deltas = _differences(base, other)
    stat = _stat(deltas)
    mean, sem = stat["mean"], stat["sem"]
    if mean is None:
        return stat, None
    gain = -mean if lower_better else mean
    if not gain:
        return stat, 0.5
    # Student's t on n - 1 degrees of freedom, not the normal: at the small
    # trial counts a what-if often has, the normal overstates the certainty
    from raptor.api.advisor.stats import t_cdf
    chance = (t_cdf(abs(gain) / sem, freedom or n - 1) if sem else 1.0)
    if (set(base) | set(other) <= {0.0, 1.0}
            and sum(1 for d in deltas if d) <= _EXACT_TRIALS):
        # Trials that pass or fail: 4 that changed, all for the better, are
        # 2 standard errors and still one toss-up in eight.
        chance = max(0.5, min(chance, 1.0 - _sign_chance(deltas)))
    return stat, chance if gain > 0 else 1.0 - chance


def _compared(base_rows: list[dict], other_rows: list[dict], key: str
              ) -> tuple[dict[str, Any], float | None, bool]:
    """(change, chance better, whether it is paired) of one measure.

    Trial i is paired with trial i, also for a measure that some trials do
    not have (`trial_values`). Its standard error was that of two independent
    samples, up to five times too wide."""
    n = min(len(base_rows), len(other_rows))
    base = trial_values(base_rows[:n], key)
    other = trial_values(other_rows[:n], key)
    if not base or not other:
        return _stat([]), None, False
    fewest = min(len(_values(rows[:n], key)) for rows in (base_rows, other_rows))
    stat, chance = _paired(base, other, key in LOWER_IS_BETTER, fewest - 1)
    return {**stat, "n": fewest}, chance, len(base_rows) == len(other_rows)


def _unchanged(base_rows: list[dict], other_rows: list[dict], key: str) -> bool:
    base, other = _values(base_rows, key), _values(other_rows, key)
    return len(base) == len(other) and not any(_differences(base, other))


def _variance_reduction(base: list[float], other: list[float]) -> float | None:
    n = min(len(base), len(other))
    if n < 2:
        return None
    deltas = _differences(base, other)

    def variance(values: list[float]) -> float:
        mean = sum(values[:n]) / n
        return sum((value - mean) ** 2 for value in values[:n]) / (n - 1)

    denominator = variance(base) + variance(other)
    if denominator <= 0:
        return None
    return max(0.0, min(1.0, 1.0 - variance(deltas) / denominator))


def _field(requirement: dict[str, Any]) -> str:
    from raptor.api.advisor.context import REQUIREMENT_FIELDS
    return REQUIREMENT_FIELDS.get(str(requirement.get("metric") or ""),
                                  str(requirement.get("metric") or "")
                                  .split(".", 1)[-1])


def _verdict(value: float | None, requirement: dict[str, Any]) -> str:
    if value is None:
        return "no data"
    try:
        target = float(str(requirement.get("value")))
    except (TypeError, ValueError):
        return "not comparable"
    op = str(requirement.get("op") or ">=")
    ok = {">=": value >= target, ">": value > target,
          "<=": value <= target, "<": value < target,
          "==": abs(value - target) < 1e-12,
          "!=": abs(value - target) >= 1e-12}.get(op)
    return "met" if ok else "missed" if ok is False else "unknown"


def _per_run(workspace: Any, row: dict[str, Any]) -> list[dict]:
    run_id = row.get("run_id")
    if not run_id:
        return []
    try:
        return read_per_run(run_dir(workspace, run_id), run_id) or []
    except Exception:  # noqa: BLE001 - the variant row already carries an error
        return []


def compare(
    workspace: Any,
    model_id: str,
    scenarios: Sequence[Scenario | dict[str, Any]],
    *,
    trials: int | None = None,
    precision: Any = None,
    workers: int = 1,
    seed: int | None = None,
    timeout_s: float = DEFAULT_STUDY_TIMEOUT_S,
    requirements: list[dict[str, Any]] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    abort: Any = None,
    validated: bool = False,
) -> Comparison:
    """Run Base and each scenario with paired seeds and compare the metrics.

    `trials` sets the fixed count. `precision` (a
    `raptor.api.scenarios.stopping.Precision`) first sizes Base with
    `run_to_precision`, then runs everyone at that count. `progress` receives
    `(done, total, label)`. A base model with validation errors is refused
    (`raptor.api.preflight`); `validated` says the caller has checked it.
    """
    if not validated:
        from raptor.api.preflight import require_valid
        require_valid(workspace.get(model_id).rbd)
    parsed = [scenario if isinstance(scenario, Scenario)
              else Scenario.from_dict(scenario) for scenario in scenarios]
    started = time.monotonic()
    limit = Deadline(abort, timeout_s)
    if precision is not None:
        from raptor.api.scenarios.stopping import run_to_precision
        sized = run_to_precision(workspace, model_id, precision,
                                 workers=workers, seed=seed,
                                 progress=None, abort=limit,
                                 timeout_s=timeout_s, validated=True)
        trials = sized.trials
    variants = [{"label": "Base", "assignments": []}]
    variants += [{"label": scenario.name,
                  "assignments": list(scenario.changes)}
                 for scenario in parsed]
    results = run_variants(
        workspace, model_id, variants, num_runs=trials, workers=workers,
        timeout_s=max(1e-3, timeout_s - (time.monotonic() - started)),
        seed=seed, progress=progress, abort=limit, validated=True)
    short = cut_short(results, timeout_s)
    base_row = results[0] if results else {}
    base_data = _per_run(workspace, base_row)
    base_metrics = {key: _stat(_values(base_data, key)) for key in METRICS}
    rows: list[dict[str, Any]] = []
    variance: dict[str, float | None] = {}
    for scenario, row in zip(parsed, results[1:], strict=False):
        entry: dict[str, Any] = {
            "name": scenario.name, "changes": list(scenario.changes),
            "note": scenario.note, "run_id": row.get("run_id"),
            "error": row.get("error"), "skipped": row.get("skipped"),
            "truncated": bool(row.get("truncated")), "metrics": {},
        }
        if not entry["error"]:
            other = _per_run(workspace, row)
            for key in METRICS:
                base_values = _values(base_data, key)
                other_values = _values(other, key)
                delta, p_better, paired = _compared(base_data, other, key)
                entry["metrics"][key] = {
                    "label": LABELS.get(key, key),
                    "units": UNITS.get(key, ""),
                    "fraction": key in FRACTIONS,
                    "base": _stat(base_values),
                    "value": _stat(other_values),
                    "delta": delta,
                    "p_better": p_better,
                    "paired": paired,
                }
            # identical in every trial: the change touched nothing (a repair
            # time on a block that is never repaired). It read as noise,
            # "+0 pts, 50 %", and "pairing cut the variance by 100 %".
            entry["no_effect"] = bool(base_data) and all(
                _unchanged(base_data, other, key) for key in METRICS)
            entry["variance_reduction"] = {
                key: (_variance_reduction(trial_values(base_data, key),
                                          trial_values(other, key))
                      if entry["metrics"][key]["paired"] else None)
                for key in METRICS}
            if not variance and not entry["no_effect"]:
                variance = entry["variance_reduction"]
        rows.append(entry)
    ran = len(base_data)
    metric = lead_metric(base_metrics,
                         counts_missions(workspace.get(model_id).rbd))
    if seed is None:
        # The seed saved with the model is what the runs used; the caption
        # called it "the default seed".
        seed = _seed_used(workspace, base_row)
    comparison = Comparison(
        # "Base: 100000 paired runs" was said when 58 ran
        trials=ran if ran and (not trials or ran < int(trials)) else int(trials or ran),
        seed=seed, workers=workers,
        base={"run_id": base_row.get("run_id"), "metrics": base_metrics},
        rows=rows, variance_reduction=variance,
        requirements=_requirements(requirements or (), base_metrics, rows),
        caption=(short + " " if short else "") + _caption(rows, metric),
        metric=metric,
        cut_short=short,
        note=("Each scenario is compared with Base using the same seed and "
              "paired trials. The two stay in step only until the change first "
              "moves an event, so pairing usually removes little noise; the "
              "standard error is from the paired differences, so it is honest."))
    return comparison


def _seed_used(workspace: Any, row: dict[str, Any]) -> int | None:
    """The seed a stored run was made with; None for Raptor 7's own."""
    from raptor.api.run import run_dir
    from raptor.api.run_tables import read_summary
    run_id = str(row.get("run_id") or "")
    if not run_id:
        return None
    try:
        return int(read_summary(run_dir(workspace, run_id), run_id).get("seed")
                   or 0) or None
    except Exception:  # noqa: BLE001 - a caption is not worth failing for
        return None


def _requirements(requirements: Any, base_metrics: dict[str, Any],
                  rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for requirement in requirements:
        field_name = _field(requirement)
        entry = {**requirement, "field": field_name,
                 "base": _verdict((base_metrics.get(field_name) or {})
                                  .get("mean"), requirement),
                 "scenarios": {}}
        for row in rows:
            if row.get("error"):
                continue
            metric = (row.get("metrics", {}).get(field_name) or {})
            entry["scenarios"][row["name"]] = _verdict(
                (metric.get("value") or {}).get("mean"), requirement)
        out.append(entry)
    return out


def caption_for(comparison: Any, metric: str) -> str:
    """The verdict sentence judged on `metric`, one of `shown_metrics`."""
    if metric == getattr(comparison, "metric", "availability"):
        return str(comparison.caption)
    short = getattr(comparison, "cut_short", None)
    return (f"{short} " if short else "") + _caption(comparison.rows, metric)


def _caption(rows: list[dict[str, Any]], metric: str = "availability") -> str:
    failed = [row for row in rows if row.get("error")]
    idle = [row for row in rows if row.get("no_effect")]
    tail = ""
    if idle:
        tail += (f" {_names(idle)} had no effect: every trial was identical to "
                 "Base, so the change does not touch any measure here.")
    if failed and len(failed) < len(rows):
        tail += f" {_names(failed)} could not be run (see the error)."
    active = [row for row in rows if not row.get("no_effect")]
    if not active and idle:
        return tail.strip()
    return _lead(active, metric) + tail


def _names(rows: list[dict[str, Any]]) -> str:
    names = [str(row["name"]) for row in rows]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _lead(rows: list[dict[str, Any]], metric: str = "availability") -> str:
    usable = [row for row in rows
              if not row.get("error") and row.get("metrics")]
    if not usable:
        failed = [row for row in rows if row.get("error")]
        if failed:
            first = failed[0]
            return (f"No scenario ran: {len(failed)} could not be applied or run "
                    f"(\"{first['name']}\": {first['error']}).")
        return "No scenario to compare: add one with a change to the model."
    name = LABELS.get(metric, metric).lower()
    measured = [row for row in usable if _gain(row, metric) is not None]
    if not measured:
        return f"{len(usable)} scenario(s) compared with Base."
    note = (" With several scenarios, each is compared with Base; the "
            "largest is not a league table of noise."
            if len(usable) > 1 else "")

    def gain(row: dict[str, Any]) -> float:
        return _gain(row, metric) or 0.0
    best = max(measured, key=gain)
    if all(abs(gain(row)) < 1e-12 for row in measured):
        lead = (f"No scenario changes {name} against Base"
                if len(usable) > 1 else f"{best['name']} does not change {name}")
        return lead + " at this run count." + note
    if len(usable) == 1:
        return _only(best, metric, name)
    clear = [row for row in measured if _is_clear(row, metric)]
    better = [row for row in clear if gain(row) > 0]
    if better:
        return _winner(better, best, metric, name) + note
    if not clear:
        # "+0.00161 points" was called the largest gain at ± 0.00586
        return (f"No scenario's change in {name} is clear of the run-to-run "
                f"noise; the largest, {best['name']}, is "
                f"{change_text(best, metric)}." + note)
    if best not in clear:
        return (f"No scenario improves {name} by more than the run-to-run "
                f"noise; the best, {best['name']}, is "
                f"{change_text(best, metric)}." + note)
    return (f"No scenario improves {name}; the least harmful, "
            f"{best['name']}, changes it by {change_text(best, metric)}." + note)


def _only(row: dict[str, Any], metric: str, name: str) -> str:
    """The sentence for a single scenario: "the least harmful" of one read
    as a choice of several."""
    change = change_text(row, metric)
    if not _is_clear(row, metric):
        return (f"The change in {name} with {row['name']}, {change}, is "
                "within the run-to-run noise.")
    return (f"{row['name']} {'lowers' if change.startswith('-') else 'raises'} "
            f"{name} by {change.lstrip('+-')}: more than the run-to-run noise.")


def _winner(better: list[dict[str, Any]], best: dict[str, Any], metric: str,
            name: str) -> str:
    """The sentence for the largest gain that is clear of the noise, with
    what stops it from being called the largest outright."""
    better = sorted(better, key=lambda row: -(_gain(row, metric) or 0.0))
    top = better[0]
    word = "cut" if metric in LOWER_IS_BETTER else "gain"
    out = (f"{top['name']} gives the largest {word} in {name}"
           f"{' that is clear of the noise' if best is not top else ''}: "
           f"{change_text(top, metric)}.")
    if best is not top:
        out += (f" {best['name']} measured more, {change_text(best, metric)}, "
                "but more trials are needed to call it real.")
    elif len(better) > 1:
        # both are measured against the same Base, so adding the two
        # variances overstates the noise of their difference: it is safe
        second = better[1]
        gap = (_gain(top, metric) or 0.0) - (_gain(second, metric) or 0.0)
        if gap <= 2 * math.hypot(_sem(top, metric), _sem(second, metric)):
            out += f" {second['name']} is not clearly behind it."
    return out


def _delta(row: dict[str, Any], metric: str) -> dict[str, Any]:
    return (((row.get("metrics") or {}).get(metric) or {}).get("delta")) or {}


def _gain(row: dict[str, Any], metric: str) -> float | None:
    """The change, positive when it is for the better."""
    mean = _delta(row, metric).get("mean")
    return None if mean is None else -mean if metric in LOWER_IS_BETTER else mean


def _sem(row: dict[str, Any], metric: str) -> float:
    return _delta(row, metric).get("sem") or 0.0


def _is_clear(row: dict[str, Any], metric: str) -> bool:
    """Whether the change is real: zero is outside the ± shown (2 standard
    errors) and, at a small trial count, the t test agrees."""
    return bool(real_change(
        _gain(row, metric), _sem(row, metric),
        ((row.get("metrics") or {}).get(metric) or {}).get("p_better")))


#: The chance of being better (or worse) that one change on its own needs.
SURE = 0.975


def real_change(gain: float | None, sem: float | None, chance: float | None,
                confidence: float = SURE) -> int:
    """1 for a real gain, -1 for a real loss, 0 when the trials cannot tell.

    The one rule of What If, Recommend and Before and After: zero is outside
    the band of 2 standard errors, and the chance of being better (`_paired`)
    clears `confidence`."""
    if not gain or abs(gain) < 2 * (sem or 0.0):
        return 0
    if chance is not None and max(chance, 1.0 - chance) < confidence:
        return 0
    return 1 if gain > 0 else -1


def plain(value: float, digits: int = 3, sign: bool = True) -> str:
    """`digits` significant figures, never in e-notation ("-4.27e-05 pts")."""
    if value == 0 or not math.isfinite(value):
        return "0" if value == 0 else str(value)
    places = max(0, digits - 1 - math.floor(math.log10(abs(value))))
    return f"{value:{'+' if sign else ''},.{places}f}"


#: What every ± beside a change means, wherever a comparison is shown.
ERROR_NOTE = "± is 2 standard errors of the change, about 95 %."


def change_text(row: dict[str, Any], metric: str, unit: str = " points") -> str:
    """A change with its error: "+0.451 ± 0.025 points" (± 2 SE)."""
    scale, unit = (100.0, unit) if metric in FRACTIONS else (1.0, "")
    mean, sem = _delta(row, metric).get("mean"), _sem(row, metric)
    if mean is None:
        return "—"
    error = f" ± {plain(2 * scale * sem, 2, sign=False)}" if sem else ""
    return plain(scale * mean) + error + unit


#: (metric, label, is a fraction) in the order the text shows them.
TEXT_METRICS = (("availability", "Availability", True),
                ("reliability", "Reliability", True),
                ("mtbde", "MTBDE", False),
                ("mdt", "MDT", False),
                ("capacity_weighted_availability", "Delivered capacity fraction", True),
                ("lost_flow", "Lost flow", False),
                ("grand_total", "Grand total", False))
_LABEL_WIDTH = max(len(label) for _key, label, _fraction in TEXT_METRICS)


def _metric_line(metric: dict[str, Any], label: str, fraction: bool) -> str:
    """One metric of one scenario: value, paired change, error, chance."""
    value = (metric.get("value") or {}).get("mean")
    delta = (metric.get("delta") or {}).get("mean")
    # 2 SE, as in the caption and the window's table: the copied text gave
    # 1 SE beside their 2, unsaid (#801)
    sem = 2 * ((metric.get("delta") or {}).get("sem") or 0.0)
    if value is None:
        return ""
    scale = 100 if fraction else 1
    shown = f"{100 * value:.5g} %" if fraction else plain(value, 6, sign=False)
    change = ("—" if delta is None else
              plain(scale * delta) + (" pts" if fraction else ""))
    error = f" ± {plain(scale * sem, sign=False)}" if sem else ""
    chance = metric.get("p_better")
    chance_text = f"  P(better) {pct(chance)}" if chance is not None else ""
    return f"  {label:<{_LABEL_WIDTH}} {shown:>14}   {change}{error}{chance_text}"


def variance_cut_line(comparison: Any, keys: Sequence[str],
                      lead: str | None = None) -> str:
    """The pairing cut for the metrics shown, each named: one number read as
    every metric's answer when it was availability's alone.

    With several scenarios it is each scenario's cut in the measure judged
    (`lead`): the first scenario's 8 % read as the answer for all (#717)."""
    lead = lead or str(getattr(comparison, "metric", "availability"))
    each = [(row["name"], cut) for row in getattr(comparison, "rows", None) or []
            if (cut := (row.get("variance_reduction") or {}).get(lead)) is not None]
    if len(each) > 1:
        label = LABELS.get(lead, lead)
        return (f"Pairing cut the variance of the change in "
                f"{label if label.isupper() else label.lower()} by "
                + ", ".join(f"{pct(cut)} ({name})" for name, cut in each) + ".")
    cuts = getattr(comparison, "variance_reduction", None) or {}
    parts: list[str] = []
    for key in keys:
        cut = cuts.get(key)
        if cut is None:
            continue
        label = LABELS.get(key, key)
        parts.append(f"{pct(cut)} "
                     f"({label if label.isupper() else label.lower()})")
    if not parts:
        return ""
    joined = parts[0] if len(parts) == 1 else (
        ", ".join(parts[:-1]) + " and " + parts[-1])
    return f"Pairing cut the variance by {joined}."


def comparison_lines(comparison: Any, metric: str | None = None) -> list[str]:
    """A comparison as text lines: each scenario's metrics with the paired
    change, ± 2 standard errors and the chance it is better; the requirement
    verdicts; the caption. `raptor whatif` prints it; the GUI copies it.
    `metric` is the measure to judge on, first in each list (default: the
    comparison's own)."""
    lead = str(metric or getattr(comparison, "metric", "availability"))
    ordered = sorted(TEXT_METRICS, key=lambda item: item[0] != lead)
    lines: list[str] = []
    workers = getattr(comparison, "workers", 1) or 1
    lines.append(f"Base: {comparison.trials:,} paired runs, "
                 + (f"seed {comparison.seed}" if comparison.seed else "the default seed")
                 + (", 1 core" if workers == 1 else f", {workers} cores")
                 + " (the numbers depend on the seed and the number of cores)")
    lines.append(ERROR_NOTE)
    for row in comparison.rows:
        lines.append(f"\n{row['name']}  ({'; '.join(row['changes']) or 'no changes'})")
        if row.get("note"):
            lines.append(f"  {row['note']}")
        if row.get("error"):
            lines.append(f"  error: {row['error']}")
            continue
        if row.get("no_effect"):
            lines.append("  identical to Base in every trial: the change had no effect")
            continue
        lines += [line for key, label, fraction in ordered
                  if (line := _metric_line(row["metrics"].get(key) or {}, label, fraction))]
    shown = [key for key, _label, _fraction in TEXT_METRICS
             if any((((row.get("metrics") or {}).get(key) or {})
                     .get("value") or {}).get("mean") is not None
                    for row in comparison.rows)]
    cut_line = variance_cut_line(comparison, shown, lead)
    if cut_line:
        lines.append(f"\n{cut_line}")
    for requirement in comparison.requirements:
        lines.append(f"\nRequirement {requirement.get('label')}: "
              f"Base {requirement['base']}")
        for name, verdict in (requirement.get("scenarios") or {}).items():
            lines.append(f"  {name}: {verdict}")
    if any(not row.get("error") for row in comparison.rows):
        # when nothing ran, the caption only repeats the errors listed above
        lines.append(f"\n{caption_for(comparison, lead)}")
    return lines
