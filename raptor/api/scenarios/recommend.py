"""Tested recommendations: a change, what it buys, and what it costs.

A finding such as "waiting for spares causes 40 % of downtime" is an
observation.  A decision needs three more things: the concrete change
(``pool:Pumps.stock=3``), the gain that change measurably gives, and its
cost.  This module turns the run's top downtime drivers into candidate
changes, one lever per driver chosen from the cause that dominates its
outages, and tests each one against Base with paired trials
(`raptor.api.scenarios.runner.compare`, same seed, trial *i* against
trial *i*).

A capacity model is judged on the delivered capacity fraction, and its
drivers are the blocks that lose the most capacity: a farm that loses its
energy one turbine at a time is almost never down, so ranked by system
downtime every such block scored zero (#717).  A model with mission phases
is judged on Reliability, as What If does, and its drivers are the blocks
that start the most outages in those phases: a mission fails by an outage,
however short, and one long outage fails only a few.  By downtime Airliner2's
engine led, and twice the life there gave a fifth of what it gives at the
generator.  Other models are judged on
availability.  `Recommendations.metric` says which.

Each candidate is a guess about which lever matters; the simulation is what
decides.  The verdicts say what was MEASURED, never whether a change is worth
its price (most changes have no price in the model):

* *clearly helps*: the paired gain is real at the confidence below AND
  material: it removes at least `MATERIAL` (5 %) of Base's downtime (failed
  missions, for a model with mission phases; for a capacity model, the lost
  capacity that a change could win back), or the caller's `min_gain`;
* *helps a little*: real, but smaller than that;
* *may help; run more trials*: probably positive, not yet sure;
* *no measurable gain* and *makes it worse*.

"Real" is `runner.real_change`: clear of zero by 2 standard errors, with a
chance of being better of at least 1 − 0.05/k for k changes tested together
(Bonferroni; 97.5 % for one, as in What If), so testing more changes at once
does not let one through by luck.  The size of each
change is a fixed, stated step (repair or delay time halved, one more
spare, one more crew, maintenance half as often, a part that lasts twice as
long), not an optimum: the optimisers (`raptor optimise ...`) size a lever
once this has shown it is the one to pull.

Cost: one more spare or crew carries the unit cost stored in the model,
when there is one.  With cost analysis on, the paired change in the run's
grand total is reported too (it can be negative: fewer outages can cost
less than the spare).  A change to repair times, delays or part life has no
price in the model, so its cost is reported as unknown rather than zero.
"""
from __future__ import annotations
from raptor.api.insight.axes import pct

import math
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from raptor.api.distributions import scale_mean, scales_with_mean
from raptor.api.insight.attribution import CAUSE_LABELS
from raptor.api.limits import DEFAULT_STUDY_TIMEOUT_S
from raptor.api.scenarios.runner import (
    LABELS, SURE, counts_missions, lead_metric, real_change,
)

#: The chance, across ALL the changes tested together, of calling one
#: better by luck; each change needs P(better) >= 1 - FAMILY_ERROR / k.
FAMILY_ERROR = 0.05
#: A gain is material when it removes at least this share of Base's loss
#: (`_loss`).
MATERIAL = 0.05
#: From this chance of being better (below the bar), "may help; run more trials".
UNLIKELY = 0.60

CLEARLY = "clearly helps"
A_LITTLE = "helps a little"
MAYBE = "may help; run more trials"
NO_GAIN = "no measurable gain"
WORSE = "makes it worse"
VERDICTS = (CLEARLY, A_LITTLE, MAYBE, NO_GAIN, WORSE)
#: How many top downtime drivers get a candidate lever by default.
DEFAULT_TOP = 3
#: A second cause is tried too when it holds this share of an element's outages.
SECOND_CAUSE = 0.25

SCHEMA = "raptor-recommend/1"


@dataclass(frozen=True)
class Proposal:
    """One candidate change, before it is tested."""
    name: str                     # "Pump A: halve the repair time"
    element: str                  # the driver it acts on
    lever: str                    # repair | logistics | spare | crew | pm | life
    cause: str | None             # the attribution cause that suggested it
    changes: tuple[str, ...]      # PATH=VALUE, the grammar of `raptor set`
    why: str = ""
    unit_cost: float | None = None
    cost_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["changes"] = list(self.changes)
        return d


@dataclass
class Recommendations:
    trials: int
    seed: int | None
    base: dict[str, Any]
    rows: list[dict[str, Any]]
    untested: list[dict[str, Any]] = field(default_factory=list)
    caption: str = ""
    note: str = ""
    attribution_run_id: str | None = None
    #: The bars the verdicts used: {confidence, min_gain, tested}.
    bars: dict[str, Any] = field(default_factory=dict)
    #: The measure the drivers and the verdicts use (`runner.lead_metric`).
    metric: str = "availability"
    #: Set when the time limit or a cancel stopped the tests early.
    cut_short: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "schema": SCHEMA}


# ---- candidate changes --------------------------------------------------------

def _selector(row: dict[str, Any]) -> str:
    name = str(row.get("blockName") or "").strip()
    if not name or name.lower() == "unnamed":
        return str(row.get("ID"))
    return name


def _float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _scaled(row: dict[str, Any], dist_key: str, param_keys: Sequence[str],
            field_name: str, factor: float) -> str | None:
    """`block:NAME.FIELD=a,b,c` with the law's mean times `factor`."""
    code = int(_float(row.get(dist_key), 18))
    params = [_float(row.get(key)) for key in param_keys]
    if not scales_with_mean(code) or not any(params):
        return None
    try:
        scaled = scale_mean(code, params, factor)
    except ValueError:
        return None
    text = ",".join(f"{value:.10g}" for value in scaled)
    return f"block:{_selector(row)}.{field_name}={text}"


def _repair(row: dict[str, Any]) -> str | None:
    count = int(_float(row.get("#RParam"), 2)) or 2
    return _scaled(row, "RDist", [f"RParam{i + 1}" for i in range(min(3, count))],
                   "repair_params", 0.5)


def _life(row: dict[str, Any]) -> str | None:
    count = int(_float(row.get("#FParam"), 2)) or 2
    return _scaled(row, "FDist", [f"FParam{i + 1}" for i in range(min(3, count))],
                   "fail_params", 2.0)


def _logistics(row: dict[str, Any]) -> tuple[str, ...]:
    out = []
    for dist, slot, field_name in (("Pre-LDTDist", 1, "pre_ldt_params"),
                                   ("Post-LDTDist", 2, "post_ldt_params")):
        change = _scaled(row, dist, [f"Param{i}#{slot}" for i in (1, 2, 3)],
                         field_name, 0.5)
        if change:
            out.append(change)
    return tuple(out)


def _unit_cost(value: Any) -> float | None:
    number = _float(value)
    # 1.00 is the format's "not set" default for every cost column
    return number if number > 0 and abs(number - 1.0) > 1e-12 else None


def _spare(rbd: Any, row: dict[str, Any]) -> tuple[str, float | None] | None:
    kind = str(row.get("SpType") or "")
    stock = int(_float(row.get("Stock")))
    if kind == "Custom":
        return (f"block:{_selector(row)}.stock={stock + 1}",
                _unit_cost(row.get("perSpare")))
    pool = str(row.get("SparePoolName") or "").strip()
    if kind != "Pooled" or not pool or pool.lower() in ("none", "unnamed"):
        return None
    for pool_row in rbd.section("SPARE_POOL_DATA").rows:
        if str(pool_row.get("PoolName") or "") == pool:
            stock = int(_float(pool_row.get("Stock")))
            if stock >= 10_000:        # effectively infinite: nothing to add
                return None
            return (f"pool:{pool}.stock={stock + 1}",
                    _unit_cost(pool_row.get("SpCost")))
    return None


def _crew(rbd: Any, row: dict[str, Any]) -> tuple[str, str, float | None] | None:
    name = str(row.get("Resource1Name") or "").strip()
    if not name or name.lower() == "none" or int(_float(row.get("NumRes"))) <= 0:
        return None
    for res in rbd.section("RESOURCE_DATA").rows:
        if str(res.get("PoolName") or "") == name:
            units = int(_float(res.get("NumIn"), 1))
            return (name, f"resource:{name}.units={units + 1}",
                    _unit_cost(res.get("SpareCost")))
    return None


def _pm(row: dict[str, Any]) -> str | None:
    if str(row.get("usesPM", "0")) in ("0", "0.0", "", "False", "false"):
        return None
    interval = _float(row.get("PMFreq"))
    if interval <= 0:
        return None
    return f"block:{_selector(row)}.pm_freq={2.0 * interval:.10g}"


def presets(rbd: Any, block: str) -> list[tuple[str, tuple[str, ...]]]:
    """The ready-made changes for one block, as (label, PATH=VALUE changes):
    the levers Recommend proposes, offered for any block the user picks.
    Only those that apply to this block's data are listed."""
    row = next((r for r in rbd.section("BLOCK_DATA").rows
                if str(r.get("ID", "0")) != "0"
                and (str(r.get("blockName") or "") == block or str(r.get("ID")) == block)),
               None)
    if row is None:
        raise ValueError(f"no block named {block!r}")
    out: list[tuple[str, tuple[str, ...]]] = []
    repair, life, delays = _repair(row), _life(row), _logistics(row)
    if repair:
        out.append(("half the repair time", (repair,)))
    if life:
        out.append(("lasts twice as long", (life,)))
    if delays:
        out.append(("half the delays", delays))
    spare = _spare(rbd, row)
    if spare:
        out.append(("one more spare", (spare[0],)))
        target, _, more = spare[0].rpartition("=")
        held = int(more) - 1
        if held >= 1:       # U25: for a heavy user, one more is often too few
            out.append((f"double the spares ({held} to {2 * held})", (f"{target}={2 * held}",)))
    crew = _crew(rbd, row)
    if crew:
        # a resource is often named in the plural: "one more Crews"
        out.append((f"one more unit of {crew[0]}", (crew[1],)))
    pm = _pm(row)
    if pm:
        target, _, longer = pm.rpartition("=")
        out.append(("maintenance twice as often",
                    (f"{target}={float(longer) / 4.0:.10g}",)))
        out.append(("maintenance half as often", (pm,)))
        out.append(("no planned maintenance", (f"block:{_selector(row)}.uses_pm=false",)))
    return out


def _for_cause(rbd: Any, row: dict[str, Any], name: str, cause: str,
               share: float, of: str = "outage time") -> Proposal | None:
    part = f"{100 * share:.0f} % of its {of} is {CAUSE_LABELS.get(cause, cause).lower()}"
    if cause == "repair":
        change = _repair(row)
        return None if change is None else Proposal(
            f"{name}: halve the repair time", name, "repair", cause, (change,),
            why=f"{part}; the repair law's mean is halved, its shape kept.",
            cost_note="the cost of faster repairs is not in the model")
    if cause == "logistics":
        changes = _logistics(row)
        return Proposal(
            f"{name}: halve the delays before and after repair", name,
            "logistics", cause, changes,
            why=f"{part}; the delay laws' means are halved.",
            cost_note="the cost of shorter delays is not in the model"
        ) if changes else None
    if cause in ("wait_spare", "done"):
        spare = _spare(rbd, row)
        if spare is None:
            return None
        change, cost = spare
        return Proposal(
            f"{name}: one more spare", name, "spare", cause, (change,),
            why=f"{part}; one more unit on the shelf.", unit_cost=cost,
            cost_note="" if cost is not None else "no spare cost in the model")
    if cause in ("wait_resource", "pm_wait"):
        crew = _crew(rbd, row)
        if crew is None:
            return None
        crew_name, change, cost = crew
        return Proposal(
            f"{name}: one more unit of {crew_name}", name, "crew", cause, (change,),
            why=f"{part}; one more unit of {crew_name}.", unit_cost=cost,
            cost_note="" if cost is not None else "no crew cost in the model")
    if cause == "pm":
        change = _pm(row)
        return None if change is None else Proposal(
            f"{name}: maintenance half as often", name, "pm", cause, (change,),
            why=f"{part}; the PM interval is doubled. Check the failures it "
                "was preventing in the result.",
            cost_note="a longer interval usually costs less; see the cost change")
    return None


def lost_capacity_elements(attribution: dict[str, Any]) -> list[dict[str, Any]]:
    """The elements' shares of the lost capacity, [] when the run had no
    capacity analysis: what the Story ranks a capacity model's drivers by."""
    return (attribution.get("capacity") or {}).get("elements") or []


def _drivers(rbd: Any, attribution: dict[str, Any]
             ) -> tuple[list[dict[str, Any]], tuple[str, ...], str]:
    """(the elements, the shares that rank them, what their causes are
    shares of), on the measure the changes are judged by."""
    capacity = lost_capacity_elements(attribution)
    if capacity:
        return capacity, ("share",), "lost capacity"
    if counts_missions(rbd):
        # The view of the mission phases alone; there is none when every
        # phase is a mission phase, and then all the downtime counts.
        scopes = attribution.get("scopes") or attribution
        rows = (scopes.get("mission") or attribution).get("elements") or []
        return rows, ("deci", "dtci"), "downtime in the mission phases"
    return attribution.get("elements") or [], ("dtci",), "outage time"


def proposals(rbd: Any, attribution: dict[str, Any], *,
              top: int = DEFAULT_TOP) -> list[Proposal]:
    """Candidate changes for the `top` blocks that cause the most downtime
    (start the most outages in the mission phases, when the model has them),
    or lose the most
    capacity when the run measured lost capacity.

    Each block gets the lever for its main cause, and for a second cause
    holding at least `SECOND_CAUSE` of its outage time.  The largest driver
    also gets "a part that lasts twice as long", the value of a more
    reliable part.  Identical changes (two blocks sharing one pool) are
    proposed once."""
    blocks = {str(row.get("ID")): row for row in rbd.section("BLOCK_DATA").rows
              if str(row.get("ID", "0")) != "0"}
    ranked, by, of = _drivers(rbd, attribution)

    def shares(element: dict[str, Any]) -> list[float]:
        return [(element.get(key) or {}).get("mean") or 0.0 for key in by]
    drivers = [element for element in ranked
               if element.get("kind") == "block"
               and any(share > 0 for share in shares(element))
               and str(element.get("id")) in blocks]
    drivers.sort(key=shares, reverse=True)
    out: list[Proposal] = []
    seen: set[tuple[str, ...]] = set()

    def add(proposal: Proposal | None) -> None:
        if proposal is not None and proposal.changes and proposal.changes not in seen:
            seen.add(proposal.changes)
            out.append(proposal)

    for rank, element in enumerate(drivers[:max(0, top)]):
        row = blocks[str(element["id"])]
        name = str(element.get("name") or _selector(row))
        causes = sorted((element.get("causes") or {}).items(),
                        key=lambda item: -item[1])
        for index, (cause, share) in enumerate(causes[:2]):
            if index and share < SECOND_CAUSE:
                break
            add(_for_cause(rbd, row, name, cause, share, of))
        if rank == 0:
            life = _life(row)
            if life:
                add(Proposal(
                    f"{name}: a part that lasts twice as long", name, "life",
                    None, (life,),
                    why="The largest driver; the failure law's mean is doubled, "
                        "its shape kept. This prices a more reliable part or a "
                        "redundant one.",
                    cost_note="the price of a better part is not in the model"))
    return out


# ---- testing them -------------------------------------------------------------

def _per_run(workspace: Any, run_id: str | None) -> list[dict]:
    if not run_id:
        return []
    from raptor.api.run import run_dir
    from raptor.api.run_tables import read_per_run
    try:
        return read_per_run(run_dir(workspace, run_id), run_id) or []
    except Exception:  # noqa: BLE001 - the comparison row carries any error
        return []


def _paired(base: list[dict], other: list[dict], key: str
            ) -> tuple[float | None, float | None]:
    a = [row.get(key) for row in base]
    b = [row.get(key) for row in other]
    deltas = [float(y) - float(x) for x, y in zip(a, b, strict=False)
              if isinstance(x, (int, float)) and isinstance(y, (int, float))]
    n = len(deltas)
    if n < 2:
        return None, None
    mean = sum(deltas) / n
    sem = math.sqrt(sum((d - mean) ** 2 for d in deltas) / (n - 1) / n)
    return mean, sem


def _verdict(gain: float | None, sem: float | None, p_better: float | None, *,
             confidence: float, min_gain: float) -> str:
    if gain is None or p_better is None:
        return "no data"
    real = real_change(gain, sem, p_better, confidence)
    if real > 0:
        return CLEARLY if gain >= min_gain else A_LITTLE
    if real < 0:
        return WORSE
    if p_better < UNLIKELY or gain <= 0:
        return NO_GAIN
    return MAYBE


_ORDER = {CLEARLY: 0, A_LITTLE: 1, MAYBE: 2, NO_GAIN: 3, WORSE: 4, "no data": 5}


def _points(metric: str) -> str:
    """What a gain is in: "availability points"."""
    return f"{LABELS[metric].lower()} points"


def _weigh(gain: float | None, proposal: Proposal, metric: str) -> str:
    """What the user still has to weigh: the gain was measured, not priced."""
    if gain is None or gain <= 0:
        return ""
    if proposal.unit_cost is not None:
        return (f"Weigh {100 * gain:.3g} {_points(metric)} against "
                f"{amount_words(proposal.unit_cost)} a unit; this tool does not.")
    return "Not priced: weigh the gain against what the change would cost you."


def _row(proposal: Proposal, entry: dict[str, Any], base_rows: list[dict],
         workspace: Any, bars: dict[str, Any]) -> dict[str, Any]:
    metrics = entry.get("metrics") or {}
    judged = metrics.get(bars["metric"]) or {}
    delta = judged.get("delta") or {}
    gain, sem = delta.get("mean"), delta.get("sem")
    p_better = judged.get("p_better")
    availability = (metrics.get("availability") or {}).get("delta") or {}
    other = _per_run(workspace, entry.get("run_id"))
    down, down_sem = _paired(base_rows, other, "downtime")
    cost_delta, cost_sem = (_paired(base_rows, other, "grand_total")
                            if any(row.get("grand_total") for row in base_rows)
                            else (None, None))
    lost = (metrics.get("lost_flow") or {}).get("delta") or {}
    per_unit = (gain / proposal.unit_cost
                if gain is not None and gain > 0 and proposal.unit_cost else None)
    return {
        **proposal.to_dict(),
        "run_id": entry.get("run_id"),
        "error": entry.get("error"),
        # `mean`, `sem`, `p_better`, `low` and `high` are of the measure judged
        "gain": {"metric": bars["metric"], "mean": gain,
                 "availability": availability.get("mean"),
                 "availability_sem": availability.get("sem"),
                 "sem": sem, "p_better": p_better,
                 "low": gain - 2 * sem if gain is not None and sem is not None else None,
                 "high": gain + 2 * sem if gain is not None and sem is not None else None,
                 "downtime_avoided": -down if down is not None else None,
                 "downtime_sem": down_sem,
                 "lost_flow_avoided": (-lost["mean"] if lost.get("mean") is not None
                                       else None),
                 "lost_flow_sem": lost.get("sem")},
        "cost": {"unit": proposal.unit_cost, "run_total_change": cost_delta,
                 "run_total_sem": cost_sem, "note": proposal.cost_note},
        "gain_per_cost": per_unit,
        "verdict": "error" if entry.get("error") else _verdict(
            gain, sem, p_better, confidence=bars["confidence"], min_gain=bars["min_gain"]),
        "weigh": _weigh(gain, proposal, bars["metric"]),
    }


def _gain_words(row: dict[str, Any], units: str) -> str:
    gain = row["gain"]
    text = (f"{LABELS[gain['metric']].lower()} {100 * gain['mean']:+.3g} points "
            f"(± {100 * (gain['sem'] or 0):.2g})")
    if gain.get("downtime_avoided") is not None:
        text += f", downtime {downtime_words(gain['downtime_avoided'], units or 'time units')}"
    return text


def _caption(rows: list[dict[str, Any]], units: str, bars: dict[str, Any]) -> str:
    clear = [row for row in rows if row["verdict"] == CLEARLY]
    small = [row for row in rows if row["verdict"] == A_LITTLE]
    maybe = [row for row in rows if row["verdict"] == MAYBE]
    if clear:
        best = clear[0]
        others = len(clear) - 1
        return (f"Clearly helps: {best['name']}, {_gain_words(best, units)}. "
                + (f"{others} more change(s) clearly help. " if others else "")
                + "Measured, not priced: weigh each gain against its cost.")
    if small:
        could = (" that a change could win back" if bars.get("out_of_reach")
                 else "")
        return (f"No change removes {100 * MATERIAL:.0f} % or more of the "
                f"{_loss(bars['metric'])}{could}. "
                f"The largest real gain is small: {small[0]['name']}, "
                f"{_gain_words(small[0], units)}.")
    if maybe:
        return (f"No change is clearly better yet; {maybe[0]['name']} may help. "
                "Run more trials to be sure.")
    return ("None of the tested changes measurably improves "
            f"{LABELS[bars['metric']].lower()}.")


def _loss(metric: str) -> str:
    """What a gain in `metric` removes, and what ranks the drivers."""
    return {"availability": "downtime", "reliability": "failed missions"
            }.get(metric, "lost capacity")


def _basis(metric: str) -> str:
    """What the verdicts and the drivers go by, in words."""
    if metric == "reliability":
        return ("Verdicts are by Reliability, the share of missions completed; "
                "drivers are by the outages that start in the mission phases. ")
    return f"Drivers and verdicts are by {_loss(metric)}. "


def _reach(attribution: dict[str, Any], metric: str) -> float:
    """The share of Base's lost capacity that a change could win back: a
    solar farm's nights are lost with every element up."""
    if metric != "capacity_weighted_availability":
        return 1.0
    capacity = attribution.get("capacity") or {}
    lost, beyond = (float((capacity.get(key) or {}).get("mean") or 0.0)
                    for key in ("lost_energy", "unreachable_energy"))
    return min(1.0, max(0.0, 1.0 - beyond / lost)) if lost > 0 else 1.0


def recommend(
    workspace: Any,
    model_id: str,
    *,
    run_id: str | None = None,
    top: int = DEFAULT_TOP,
    extra: Sequence[Proposal] = (),
    trials: int | None = None,
    seed: int | None = None,
    workers: int = 1,
    timeout_s: float = DEFAULT_STUDY_TIMEOUT_S,
    min_gain: float | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    abort: Any = None,
) -> Recommendations:
    """Propose changes for the top downtime drivers and test each with Base.

    `run_id` names a stored run made with attribution; without it, Base is
    first run with attribution to find the drivers (one more batch).
    `min_gain` is the smallest gain in the measure judged (a fraction: 0.001
    = 0.1 points) called material; by default `MATERIAL` of Base's shortfall.
    `progress` receives `(done, total, label)` over every batch.  The open
    model is never modified."""
    from raptor.api.insight import drivers
    from raptor.api.scenarios.runner import Scenario, compare

    import time

    from raptor.api.batch import Deadline
    from raptor.api.preflight import require_valid
    require_valid(workspace.get(model_id).rbd)
    started = time.monotonic()
    limit = Deadline(abort, timeout_s)
    rbd = workspace.get(model_id).rbd
    attribution_run = run_id
    if run_id is not None:
        attribution = drivers.read(workspace, run_id)
    else:
        from raptor.api.run import run as run_model
        if progress:
            progress(0, 1, "Finding the downtime drivers")
        from raptor.api.run import RunCancelledError, RunTimeoutError
        try:
            result = run_model(workspace, model_id, num_runs=trials, seed=seed,
                               workers=workers, timeout_s=timeout_s,
                               attribution=True, abort=limit,
                               confirm_long_run=True, validated=True)
        except RunCancelledError:
            if limit.cancelled():
                raise
            raise RunTimeoutError(
                f"the time limit (timeout_s={timeout_s:g} s) ran out while "
                "finding the downtime drivers") from None
        attribution_run = result.run_id
        attribution = drivers.read(workspace, result.run_id)
    # What If's rule: lost capacity when it was measured, then missions
    metric = ("capacity_weighted_availability" if lost_capacity_elements(attribution)
              else "reliability" if counts_missions(rbd) else "availability")
    found = proposals(rbd, attribution, top=top) + list(extra)
    units = str(attribution.get("units") or "")
    if not found:
        return Recommendations(
            trials=int(trials or attribution.get("runs") or 0), seed=seed,
            base={}, rows=[], caption=(
                "No system downtime to act on." if not attribution.get("elements")
                else "No lever could be proposed for the top drivers (their "
                     "laws have no scale, or nothing is stocked or crewed)."),
            note=_note({}), attribution_run_id=attribution_run, metric=metric)
    comparison = compare(
        workspace, model_id,
        [Scenario(p.name, p.changes, p.why) for p in found],
        trials=trials, seed=seed, workers=workers,
        timeout_s=max(1e-3, timeout_s - (time.monotonic() - started)),
        progress=(lambda done, total, label: progress(done, total, label))
        if progress else None, abort=limit, validated=True)
    base_rows = _per_run(workspace, comparison.base.get("run_id"))
    base_availability = (comparison.base.get("metrics") or {}).get("availability") or {}
    if metric == "reliability":          # a run that attempted no mission has none
        metric = lead_metric({**(comparison.base.get("metrics") or {}),
                              "capacity_weighted_availability": {}}, missions=True)
    judged = (comparison.base.get("metrics") or {}).get(metric) or {}
    base_mean = judged.get("mean")
    reach = _reach(attribution, metric)
    bars = {"confidence": max(SURE, 1.0 - FAMILY_ERROR / max(1, len(found))),
            "min_gain": (float(min_gain) if min_gain is not None
                         else MATERIAL * reach * (1.0 - float(base_mean))
                         if base_mean is not None else 0.0),
            # Base's loss that no change could win back, as a fraction of it
            "out_of_reach": 1.0 - reach,
            "metric": metric,
            "tested": len(found), "material_share": MATERIAL if min_gain is None else None}
    rows = [_row(p, entry, base_rows, workspace, bars)
            for p, entry in zip(found, comparison.rows, strict=False)]
    # by verdict, then by gain: a known unit cost does not reorder them,
    # since most changes have none to compare with
    rows.sort(key=lambda r: (_ORDER.get(r["verdict"], 6),
                             -(r["gain"]["mean"] or 0.0)))
    base_run = comparison.base.get("run_id")
    return Recommendations(
        trials=comparison.trials, seed=comparison.seed,
        base={"run_id": base_run,
              "availability": base_availability.get("mean"),
              "availability_sem": base_availability.get("sem"),
              "metric": metric, "mean": base_mean, "sem": judged.get("sem"),
              "units": units,
              **_base_provenance(workspace, base_run, attribution_run,
                                 comparison.trials, given=run_id is not None)},
        rows=rows, caption=((comparison.cut_short + " ")
                            if comparison.cut_short else "")
        + _caption(rows, units, bars), note=_note(bars),
        attribution_run_id=attribution_run, bars=bars, metric=metric,
        cut_short=comparison.cut_short)


def _base_provenance(workspace: Any, base_run: str | None,
                     drivers_run: str | None, trials: int, *,
                     given: bool) -> dict[str, Any]:
    """Why `base.run_id` is not the run the drivers came from: Base is
    always run again, beside the changes, so each change is paired with it
    trial for trial. Says so, with that run's trials and seed."""
    seed_used = None
    if base_run:
        from raptor.api.run import run_dir
        from raptor.api.run_tables import read_summary
        try:
            seed_used = read_summary(run_dir(workspace, base_run),
                                     base_run).get("seed")
        except Exception:  # noqa: BLE001 - provenance only
            seed_used = None
    source = (f"the given run {drivers_run}" if given
              else f"a first run with attribution, {drivers_run}")
    return {"rerun": True, "trials": trials, "seed": seed_used,
            "drivers_from": drivers_run,
            "note": (f"Base was run again ({base_run}, {trials:,} trials, seed "
                     f"{seed_used if seed_used is not None else 'unknown'}) so "
                     "each change is compared with it trial for trial; the "
                     f"downtime drivers came from {source}.")}


def _note(bars: dict[str, Any]) -> str:
    text = ("Each change is a fixed step chosen from the cause that dominates the "
            "driver's outages, tested against Base with the same seed and paired runs. ")
    if bars:
        text = "Each ± is 1 standard error. " + _basis(bars["metric"]) + text
        points = f"{100 * bars['min_gain']:.3g} {_points(bars['metric'])}"
        beyond = bars.get("out_of_reach") or 0.0
        loss = (f"the {_loss(bars['metric'])} that a change could win back"
                if beyond > 0 else f"Base's {_loss(bars['metric'])}")
        material = (f"removes at least {100 * MATERIAL:.0f} % of {loss} ({points})"
                    if bars.get("material_share") else f"is at least {points}")
        k = bars["tested"]
        shared = f", the 95 % bar shared across the {k} changes tested" if k > 1 else ""
        text += (f"'Clearly helps' means the gain is real (more than 2 standard "
                 f"errors, and P(better) of at least "
                 f"{100 * bars['confidence']:.4g} %{shared}) and {material}; "
                 "'helps a little' is real but smaller. ")
        if beyond > 0 and bars.get("material_share"):
            text += (f"{pct(beyond)} of the lost capacity is lost with every "
                     "element up, so no change to an element wins it back. ")
    return text + ("No verdict weighs cost: most changes have no price in the model. "
                   "The step is not an optimum: size the lever with 'raptor optimise'.")


def amount_words(value: float) -> str:
    """An amount of money: whole from 100 up, else with any cents. One rule
    for every row, where `,.6g` mixed "-27,577.6" with whole dollars."""
    whole = abs(value) >= 100 or value == round(value)
    return f"{value:,.0f}" if whole else f"{value:,.2f}"


def cost_error(cost: dict[str, Any]) -> str:
    """" ± 85,000" (1 standard error) of the change in the run's cost."""
    sem = cost.get("run_total_sem")
    return f" ± {amount_words(sem)}" if sem else ""


def downtime_words(avoided: float, units: str) -> str:
    """`2.19 hours less a run`, `0.3 hours more a run`, `unchanged`."""
    if abs(avoided) < 5e-5:
        return "unchanged"
    return f"{abs(avoided):.3g} {units} {'less' if avoided > 0 else 'more'} a run"


def text_lines(result: Recommendations) -> list[str]:
    """The recommendations as plain text (the command line)."""
    lines = [f"Tested {len(result.rows)} change(s) against Base, "
             f"{result.trials:,} paired runs each, " + (f"seed {result.seed}." if result.seed else "the default seed.")]
    if result.base.get("mean") is not None:
        lines.append(f"Base {LABELS[result.metric].lower()} "
                     f"{100 * result.base['mean']:.5g} %.")
        lines.append(_basis(result.metric) + "Each ± is 1 standard error.")
    lines.extend(filter(None, [result.base.get("note")]))
    units = result.base.get("units") or "time units"
    for row in result.rows:
        lines.append("")
        lines.append(f"{row['name']}  [{row['verdict']}]")
        lines.append(f"  change: {'; '.join(row['changes'])}")
        if row.get("error"):
            lines.append(f"  error: {row['error']}")
            continue
        gain = row["gain"]
        if gain["mean"] is not None:
            chance = gain["p_better"]
            lines.append(
                f"  gain:   {LABELS[gain['metric']].lower()} {100 * gain['mean']:+.3g} points"
                f" (± {100 * (gain['sem'] or 0):.2g}, P(better) "
                f"{pct(chance if chance is not None else 0.5)})")
        if gain["downtime_avoided"] is not None:
            lines.append(f"          downtime {downtime_words(gain['downtime_avoided'], units)}")
        cost = row["cost"]
        parts: list[str] = []
        if cost["unit"] is not None:
            parts.append(f"{amount_words(cost['unit'])} a unit")
        if cost["run_total_change"] is not None:
            parts.append(f"run cost {'+' if cost['run_total_change'] > 0 else ''}"
                         + amount_words(cost['run_total_change'])
                         + cost_error(cost))
        if cost["note"]:
            parts.append(cost["note"])
        lines.append("  cost:   " + ("; ".join(parts) or "unknown"))
        if row.get("weigh"):
            lines.append(f"  weigh:  {row['weigh']}")
        lines.append(f"  why:    {row['why']}")
    lines.append("")
    lines.append(result.caption)
    # the basis and the ± already stand at the top
    said = "Each ± is 1 standard error. " + _basis(result.metric)
    lines.append(result.note.removeprefix(said))
    return lines
