"""The worked examples of IEC 61078:2016, answered three ways.

1. The standard's own formula, written out here.
2. The exact solver, which must agree to nine decimals.
3. The simulator, which must agree within its sampling error. The limits are those
   of `test_analytical_simulation`: the seeds are fixed, sampling error alone
   practically never fails, and a comparison that is not sharp enough to show a
   small error fails whatever its answer.

These are cross-checks of the diagram's logic, not a claim of certified IEC 61078
compliance.

* Figure 2 / F.2.1: three non-repaired blocks in series.
* Figure 3 / F.3.1: three non-repaired blocks in parallel.
* F.2.2: three repaired blocks in series, availability.
* Figure 8 / 9.4: 2 out of 3 identical repaired blocks.
* 11.8.2 / Figure 39: 2 out of 5 different repaired blocks.
"""
from __future__ import annotations

import math
import statistics
from itertools import combinations

import pytest

from raptor.api.build import build_from_spec, k_of_n, parallel, series
from raptor.core.analytical import build
from raptor.core.engine.load import load_model
from raptor.core.rng import Distribution

from .test_analytical_simulation import T_LIMIT, _check_availability, _check_reliability, _set_run, _simulate


def _model(spec: dict, rates: list[float], repairs: list[float] | None = None):
    """Exponential lives, and exponential repairs if any, from rates an hour."""
    for i, block in enumerate(spec["blocks"]):
        block.update(fdist=int(Distribution.EXPONENTIAL), fparams=(1.0 / rates[i], 0.0, 0.0),
                     rdist=int(Distribution.NONE), rparams=(0.0, 0.0, 0.0))
        if repairs is not None:
            block.update(rdist=int(Distribution.EXPONENTIAL), rparams=(1.0 / repairs[i], 0.0, 0.0))
    return build_from_spec(spec, auto_layout=False)


def _built(rbd, mode: str):
    return build(load_model(rbd), mode=mode)


# F.2.1: R(t) = exp(-(λ1 + λ2 + λ3) t).  F.3.1: R(t) = 1 - Π(1 - exp(-λi t)).
SERIES_RATES, PARALLEL_RATES = [1.0e-3, 5.0e-4, 2.0e-3], [1.0e-2, 5.0e-3, 2.0e-2]
NOT_REPAIRED = {
    "Figure 2, series": (
        lambda: _model(series(3), SERIES_RATES), 1000.0,
        lambda t: math.exp(-sum(SERIES_RATES) * t)),
    "Figure 3, parallel": (
        lambda: _model(parallel(3), PARALLEL_RATES), 100.0,
        lambda t: 1.0 - math.prod(1.0 - math.exp(-rate * t) for rate in PARALLEL_RATES)),
}


@pytest.mark.parametrize("example", NOT_REPAIRED)
def test_the_solver_gives_the_reliability_in_the_standard(example: str) -> None:
    model, mission, formula = NOT_REPAIRED[example]
    built = _built(model(), "reliability")
    for t in (0.1 * mission, mission, 3.0 * mission):
        assert built.bdd.probability(built.root, built.probabilities(t)) == pytest.approx(formula(t), abs=1e-9)


@pytest.mark.long
@pytest.mark.parametrize("example", NOT_REPAIRED)
def test_the_simulator_gives_the_reliability_in_the_standard(example: str) -> None:
    """At the mission time, and where R(t) is 0.9, 0.5 and 0.1."""
    model, mission, _formula = NOT_REPAIRED[example]
    rbd = model()
    _check_reliability(rbd, _built(rbd, "reliability"), mission=mission, seed=61078)


def _k_of_n_available(k: int, up: list[float]) -> float:
    """Every way for at least *k* of the blocks to be up, added together."""
    everything = range(len(up))
    return math.fsum(
        math.prod(up[i] if i in chosen else 1.0 - up[i] for i in everything)
        for count in range(k, len(up) + 1) for chosen in combinations(everything, count))


def _availabilities(rates: list[float], repairs: list[float]) -> list[float]:
    return [repair / (rate + repair) for rate, repair in zip(rates, repairs, strict=True)]


# 11.8.2 gives the five availabilities, not the rates.
FIVE = [0.9, 0.7, 0.5, 0.3, 0.1]
FIVE_RATES = [0.01] * 5
FIVE_REPAIRS = [0.01 * a / (1.0 - a) for a in FIVE]
REPAIRED = {
    "F.2.2, series": (series(3), 3, SERIES_RATES, [0.1] * 3),
    "Figure 8, 2 of 3": (k_of_n(2, 3), 2, [1.0e-3] * 3, [1.0e-2] * 3),
    "Figure 39, 2 of 5": (k_of_n(2, 5), 2, FIVE_RATES, FIVE_REPAIRS),
}


def test_the_formulas_are_the_ones_in_the_standard() -> None:
    """`_k_of_n_available` against each example as the standard writes it."""
    a = _availabilities([1.0e-3], [1.0e-2])[0]
    assert _k_of_n_available(2, [a] * 3) == pytest.approx(3.0 * a**2 - 2.0 * a**3, abs=1e-12)
    down = [1.0 - a for a in FIVE]
    at_most_one = math.prod(down) + sum(
        up * math.prod(d for j, d in enumerate(down) if j != i) for i, up in enumerate(FIVE))
    assert _k_of_n_available(2, FIVE) == pytest.approx(1.0 - at_most_one, abs=1e-12)
    up = _availabilities(SERIES_RATES, [0.1] * 3)
    assert _k_of_n_available(3, up) == pytest.approx(math.prod(up), abs=1e-12)


@pytest.mark.parametrize("example", REPAIRED)
def test_the_solver_gives_the_availability_in_the_standard(example: str) -> None:
    spec, k, rates, repairs = REPAIRED[example]
    built = _built(_model(spec, rates, repairs), "availability")
    assert built.bdd.probability(built.root, built.probabilities(0.0)) == pytest.approx(
        _k_of_n_available(k, _availabilities(rates, repairs)), abs=1e-9)


@pytest.mark.long
@pytest.mark.parametrize("example", REPAIRED)
def test_the_simulator_gives_the_availability_in_the_standard(example: str) -> None:
    spec, _k, rates, repairs = REPAIRED[example]
    rbd = _model(spec, rates, repairs)
    # A seed each: on one seed, all three lean the same way.
    _check_availability(rbd, _built(rbd, "availability"), seed=61078 + list(REPAIRED).index(example), sharpness=0.01)


@pytest.mark.long
@pytest.mark.parametrize("example", REPAIRED)
def test_the_simulator_gives_the_failure_frequency_in_the_standard(example: str) -> None:
    """10.3.4: the system fails when a block fails that it cannot do without at that
    moment, so its frequency is the sum over the blocks of λi Ai (P(system up,
    block i up) - P(system up, block i down))."""
    spec, k, rates, repairs = REPAIRED[example]
    up = _availabilities(rates, repairs)
    frequency = math.fsum(
        rate * a * (_k_of_n_available(k, [*up[:i], 1.0, *up[i + 1:]])
                    - _k_of_n_available(k, [*up[:i], 0.0, *up[i + 1:]]))
        for i, (rate, a) in enumerate(zip(rates, up, strict=True)))
    rbd, runs = _model(spec, rates, repairs), 100
    warm_up, length = 10.0 / min(repairs), 100.0 / frequency
    _set_run(rbd, warm_up + length, warm_up)
    seen = [report.num_system_failures / length for report in _simulate(rbd, runs, 61078)]
    error = statistics.stdev(seen) / math.sqrt(runs)
    assert error < 0.02 * frequency
    assert abs(statistics.mean(seen) - frequency) < T_LIMIT * error
