"""Checks and hand figures for a pattern's answers.

Fault isolation, for a fault in section *i* that takes `iso` to isolate and is
back after `back`::

    lost flow = Σ (iso x full + (back - iso) x (full - flow before i)) / (mean life + back)

Common cause with a beta factor (docs: *Beta factor and unlike units*)::

    cause rate       = beta x geometric mean of the unit rates
    unit rate (new)  = unit rate - cause rate       (exponential lives only)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from raptor.api.patterns.answers import Answers, Law, PatternError
from raptor.core.fileio.rbdlib import D_BERNOULLI, D_EXPO, D_FIXED
from raptor.core.patterns import FAULT_ISOLATION

#: Unit rates further apart than this get no beta factor.
BETA_RATE_RATIO = 10.0
#: The beta factors seen in practice, in per cent.
BETA_USUAL = (0.5, 10.0)
#: The most states the exact sum over the units may need.
_MAX_STATES = 20_000

BETA_PM = ("Beta factor is not available: a unit with planned maintenance has "
           "a life that is not exponential. Its failure rate in service is not "
           "1/mean life. Enter the mean time between common cause events.")
BETA_RATES = ("Beta factor is not available: the unit failure rates are too "
              "different. Enter the mean time between common cause events.")
BETA_LIFE = ("Beta factor is not available: every unit needs a life that "
             "varies and has a mean. Enter the mean time between common cause "
             "events.")
NOTE_UNLIKE = ("Approximate. The units have different failure rates. The common "
               "cause uses β × the geometric mean rate. Each unit keeps its total "
               "failure rate. If the units are of different makes, use a lower β.")
NOTE_LIVES = ("Approximate. Some lives are not exponential. The common cause has "
              "a constant rate, β × the geometric mean of 1/mean life. Unit lives "
              "are not changed, so failures are slightly over-counted. For "
              "wear-out lives, a run shorter than the mean life can show far too "
              "many common cause failures. If you know the time between events, "
              "enter it instead.")
NOTE_RANGE = "β is outside the usual range of 0.5% to 10%. Check its source."


@dataclass
class Figures:
    upstream: float
    flows: list[int]
    #: mean life and repair of each member
    life: list[float]
    repair: list[float]
    #: the flow with everything working
    full: int
    #: fault isolation: the flow left while member i is out
    before: list[int] = field(default_factory=list)
    isolate: float = 0.0
    #: fault isolation: when the loads beyond member i are back
    back: list[float] = field(default_factory=list)
    needed: int = 1
    #: common cause: the mean time between events, and until units run again
    between: float = 0.0
    restore: float = 0.0
    #: beta factor: the exponential lives are split (else left alone)
    split: bool = False
    #: lost flow by hand, in flow units; None when there is no such figure
    hand: float | None = None
    no_hand: str = ""
    #: fault isolation: the flow lost to each member's failures, roughly when
    #: there is no hand figure
    parts: list[float] = field(default_factory=list)
    #: the hand figure is the long-run one: a run from new can differ
    long_run: bool = False
    notes: list[str] = field(default_factory=list)


def value(text: str, rates: list[dict] | None) -> float:
    from raptor.api.rates import resolve_value
    try:
        number = resolve_value(str(text), rates)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        return math.nan
    except Exception:  # noqa: BLE001 - BuildError: not a number
        return math.nan
    return number if math.isfinite(number) else math.nan


def mean_of(law: Law, rates: list[dict] | None) -> float:
    """The law's mean, or nan when it has none or a value is wrong."""
    if law.points:
        return sum(law.points) / len(law.points)
    from raptor.core.distributions import describe_dist
    params = [value(p, rates) for p in law.params]
    if any(math.isnan(p) for p in params):
        return math.nan
    from raptor.core.distro_rules import has_negative
    if has_negative(law.code, params):
        return math.nan
    mean = describe_dist(law.code, params)["mean"]
    return math.nan if mean is None else float(mean)


def _positive(number: float, what: str) -> float:
    if not number > 0:
        raise PatternError(f"{what} must be a number above 0")
    return number


def _not_negative(number: float, what: str) -> float:
    if not number >= 0:
        raise PatternError(f"{what} must be 0 or more")
    return number


def _whole_flows(a: Answers, rates: list[dict] | None, up: float) -> list[int]:
    flows = []
    for m in a.members:
        raw = value(m.flow, rates)
        if a.flow_as == "share" and m.flow_editable:
            raw *= up / 100
        _not_negative(raw, f"{m.name}: the flow")
        if abs(raw - round(raw)) > 1e-6:
            raise PatternError(
                f"{m.name}: a flow must be a whole number, and {raw:g} is not. "
                "Use a smaller flow unit, or change the values")
        flows.append(round(raw))
    return flows


def solve(a: Answers, rates: list[dict] | None = None) -> Figures:  # noqa: C901, PLR0912 - one flat pass
    """The figures for these answers, or `PatternError` for the first answer
    that cannot be used."""
    up = _positive(value(a.upstream, rates), "The upstream flow")
    if abs(up - round(up)) > 1e-6:
        raise PatternError("The upstream flow must be a whole number")
    flows = _whole_flows(a, rates, up)
    life, repair = [], []
    for m in a.members:
        mean = mean_of(m.life, rates)
        if not mean > 0:
            raise PatternError(f"{m.name}: enter a failure law with a mean above 0")
        life.append(mean)
        repair.append(_positive(mean_of(m.repair, rates), f"{m.name}: the repair time"))
        if m.pm and m.pm_editable:
            _positive(value(m.pm_every, rates), f"{m.name}: the maintenance interval")
            _positive(mean_of(m.pm_time, rates), f"{m.name}: the maintenance time")
    f = Figures(up, flows, life, repair, min(round(up), sum(flows)))
    if f.full <= 0:
        raise PatternError("At least one block must carry some flow")
    _positive(value(a.span, rates), "The time to simulate")
    for what in (a.block_prefix or "x", a.node_prefix):
        if not what.strip():
            raise PatternError("Enter a name for the new blocks and nodes")
    for m in a.members:
        if m.pm:
            f.no_hand = f"{m.name} has planned maintenance"
        elif m.extras:
            f.no_hand = f"{m.name} has {m.extras[0]}"
        elif m.life.code == D_BERNOULLI:
            f.no_hand = f"{m.name} has a chance of failure instead of a life"
        if f.no_hand:
            break
    f.long_run = any(m.life.code != D_EXPO for m in a.members)
    (_solve_fault if a.kind == FAULT_ISOLATION else _solve_cause)(a, rates, f)
    if f.no_hand:
        f.hand = None
    return f


def _solve_fault(a: Answers, rates: list[dict] | None, f: Figures) -> None:
    f.isolate = _positive(value(a.isolate, rates), "The time to isolate")
    _not_negative(value(a.isolate_sd, rates), "The ± of the time to isolate")
    running = 0
    for flow in f.flows:
        f.before.append(min(f.full, running))
        running += flow
    if a.second_feed:
        extra = _not_negative(value(a.extra, rates), "The time to the second feed")
        _not_negative(value(a.extra_sd, rates), "The ± of the time to the second feed")
        f.back = [f.isolate + extra] * len(f.flows)
    else:
        f.back = list(f.repair)
        for m, repair in zip(a.members, f.repair):
            if f.isolate >= repair:
                raise PatternError(
                    f"{m.name}: isolation must take less time than the repair")
    f.parts = [(f.isolate * f.full + (back - f.isolate) * (f.full - before))
               / (life + back)
               for life, back, before in zip(f.life, f.back, f.before)]
    f.hand = sum(f.parts)


def _solve_cause(a: Answers, rates: list[dict] | None, f: Figures) -> None:
    n = len(f.flows)
    if n < 2:
        raise PatternError("A common cause needs at least two units")
    needed = value(a.needed, rates)
    if not (1 <= needed <= n and needed == int(needed)):
        raise PatternError(f"The units needed must be a whole number from 1 to {n}")
    f.needed = int(needed)
    f.restore = _positive(value(a.restore, rates), "The time until units run again")
    _not_negative(value(a.restore_sd, rates), "The ± of the time until units run again")
    lives = list(f.life)
    if a.cause == "beta":
        rate = _beta_rate(a, rates, f)
        f.between = 1 / rate
        if f.split:
            lives = [1 / (1 / life - rate) for life in lives]
    else:
        f.between = _positive(value(a.between, rates), "The mean time between events")
    got = _delivered(f, lives)
    if got is None:
        f.no_hand = f.no_hand or "there are too many different flows"
    else:
        f.hand = f.full - f.between / (f.between + f.restore) * got


def _beta_rate(a: Answers, rates: list[dict] | None, f: Figures) -> float:  # noqa: C901 - one flat pass
    """The common cause's rate, by the rules of the reliability review."""
    beta = value(a.beta, rates)
    if not 0 < beta < 100:
        raise PatternError("The beta factor must be between 0 and 100 %")
    for m, life in zip(a.members, f.life):
        if m.life.code in (D_FIXED, D_BERNOULLI) or not life > 0:
            raise PatternError(BETA_LIFE)
        if m.exposure:
            raise PatternError(
                f"Beta factor is not available: {m.name} {m.exposure}, so the "
                "common cause and the unit would not see the same exposure. "
                "Enter the mean time between common cause events.")
    constant = [is_constant_rate(m.life, rates) for m in a.members]
    if any(m.pm and not c for m, c in zip(a.members, constant)):
        raise PatternError(BETA_PM)
    unit_rates = [1 / life for life in f.life]
    rate = beta / 100 * math.exp(sum(map(math.log, unit_rates)) / len(unit_rates))
    f.split = all(constant)
    if (max(unit_rates) / min(unit_rates) > BETA_RATE_RATIO * (1 + 1e-9)
            or rate >= min(unit_rates)):
        raise PatternError(BETA_RATES)
    if not f.split:
        f.notes.append(NOTE_LIVES)
    elif max(unit_rates) / min(unit_rates) > 1 + 1e-6:
        f.notes.append(NOTE_UNLIKE)
    if len(unit_rates) > 2:
        f.notes.append(
            f"One event stops all {len(unit_rates)} units. This is usually "
            "pessimistic if one working unit is enough. It can be optimistic if "
            "most units must work and β came from data for pairs.")
    if not BETA_USUAL[0] <= beta <= BETA_USUAL[1]:
        f.notes.append(NOTE_RANGE)
    return rate


def is_constant_rate(law: Law, rates: list[dict] | None = None) -> bool:
    """An exponential life that starts at 0."""
    return law.code == D_EXPO and (
        len(law.params) < 2 or value(law.params[1] or "0", rates) == 0)


def _delivered(f: Figures, lives: list[float]) -> float | None:
    """The units' mean flow without the common cause: the sum over every
    (units up, flow) state, or None when there are too many."""
    states = {(0, 0): 1.0}
    for life, repair, flow in zip(lives, f.repair, f.flows):
        up = life / (life + repair)
        after: dict[tuple[int, int], float] = {}
        for (count, total), chance in states.items():
            for key, p in (((count, total), 1 - up),
                           ((min(f.needed, count + 1),
                             min(f.full, total + flow)), up)):
                after[key] = after.get(key, 0.0) + chance * p
        states = after
        if len(states) > _MAX_STATES:
            return None
    return sum(p * total for (count, total), p in states.items()
               if count >= f.needed)


def stages(a: Answers, f: Figures, i: int) -> list[dict[str, Any]]:
    """What happens when member `i` fails: one entry per stage, with the
    time it starts and the flow then."""
    if a.kind != FAULT_ISOLATION:
        good = len(f.flows) - 1
        left = min(f.full, sum(f.flows) - f.flows[i]) if good >= f.needed else 0
        return [{"what": "failed", "at": 0.0, "flow": left},
                {"what": "back", "at": f.repair[i], "flow": f.full}]
    out = [{"what": "failed", "at": 0.0, "flow": 0}]
    if f.back[i] > f.isolate:
        out.append({"what": "isolated", "at": f.isolate, "flow": f.before[i]})
    out.append({"what": "second_feed" if a.second_feed else "repaired",
                "at": f.back[i], "flow": f.full})
    return out
