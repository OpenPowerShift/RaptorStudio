"""Start age, duty cycle and restoration, checked against a second simulator.

Raptor 7 has none of these, so no golden model can say whether they are right.
`reference` below is a separate simulator of one block, about 25 lines, written
from `docs/formulas.adoc` ("Duty cycle, start age and restoration"). It shares no
code with the engine.

* With a fixed life there is no chance involved: every failure and every PM must
  fall at the same time in both, over many random combinations of the settings.
* With a random life the two draw different numbers, so their averages are
  compared, allowing for the standard error.
"""
from __future__ import annotations

import math
import random
import statistics
from collections.abc import Callable
from dataclasses import dataclass

import pytest

from raptor.core.rng import Distribution
from tests.behaviour import harness

LIFE, PM_TIME = 101.3, 7.0
OFF, TYPE_I, TYPE_II = 0, 1, 2


@dataclass(frozen=True)
class Settings:
    restore: int = OFF
    factor: float = 0.0
    start_age: float = 0.0
    duty: float = 1.0
    repair: float = 3.0
    pm_every: float = 0.0       # hours of running; 0 is no PM
    pm_renews: bool = False     # "PM refresh"
    failure_restarts_pm: bool = False


def reference(s: Settings, end: float, life_beyond: Callable[[float], float]) -> list[tuple[float, str]]:
    """When the block fails and has its PMs. `life_beyond(age)` is a whole life,
    measured from new, of a block that has reached *age*."""
    now = since_pm = last_age = 0.0
    age, life, log = s.start_age, life_beyond(s.start_age), []
    while True:
        to_failure = max(life - age, 1e-6) / s.duty
        to_pm = s.pm_every - since_pm if s.pm_every else math.inf
        ran = min(to_failure, to_pm)
        failed = to_failure <= to_pm
        now += ran
        if now >= end:
            return log
        log.append((now, "Failed" if failed else "PM"))
        age += ran * s.duty
        since_pm = 0.0 if not failed or s.failure_restarts_pm else since_pm + ran
        now += s.repair if failed else PM_TIME
        if now >= end:
            return log
        if (s.restore == OFF) if failed else s.pm_renews:
            age = last_age = 0.0
        elif s.restore == TYPE_I and (failed or s.factor):
            age = last_age = age - s.factor * (age - last_age)
        elif s.restore == TYPE_II and (failed or s.factor):
            age = last_age = (1.0 - s.factor) * age
        else:
            continue    # a PM that changes nothing: the same life goes on
        life = life_beyond(age)


def engine(s: Settings, end: float, life: dict, runs: int = 1, seed: int | None = None) -> list[list[tuple[float, str]]]:
    block = harness.block("A", LIFE, s.repair, duty_cycle=s.duty, start_age=s.start_age,
                          restoration_type=s.restore, restoration_factor=s.factor, **life)
    if s.pm_every:
        block.update(uses_pm=1, pm_freq=s.pm_every, pm_dist=harness.FIXED, pm_params=[PM_TIME],
                     pm_refresh=int(s.pm_renews), pm_fail_reset=int(s.failure_restarts_pm), pm_mis_defer=0)
    nodes, links = harness.chain("A")
    ran = harness.run({"system": {"run_length": end, "termination": "TimeSim"},
                       "blocks": [block], "nodes": nodes, "links": links}, runs=runs, seed=seed)
    return [[(event.time, event.new) for event in run if event.obj == "Block:A" and event.new in ("Failed", "PM")]
            for run in ran.per_run]


def any_settings(rng: random.Random) -> Settings:
    restore = rng.choice([OFF, TYPE_I, TYPE_II])
    return Settings(restore=restore, factor=rng.choice([0.0, 0.25, 0.5, 0.7, 1.0]) if restore else 0.0,
                    start_age=rng.choice([0.0, 20.0, 55.0]), duty=rng.choice([1.0, 0.5, 1.5]),
                    repair=rng.choice([3.0, 10.0]), pm_every=rng.choice([0.0, 23.0, 41.0, 70.0]),
                    pm_renews=rng.random() < 0.3, failure_restarts_pm=rng.random() < 0.5)


@pytest.mark.parametrize("batch", range(4))
def test_a_fixed_life_gives_the_same_events_at_the_same_times(batch: int) -> None:
    for seed in range(100 * batch, 100 * batch + 100):
        settings = any_settings(random.Random(seed))
        want = reference(settings, 700.0, lambda age: LIFE)
        got = engine(settings, 700.0, {})[0]
        assert [what for _, what in got] == [what for _, what in want], settings
        assert [when for when, _ in got] == pytest.approx([when for when, _ in want], abs=1e-3), settings


def weibull(shape: float) -> tuple[dict, Callable[[random.Random, float], float]]:
    """The engine's setting for a Weibull life of scale 100, and the reference's
    own draw. Shape 1 is the exponential, which does not age."""
    life = {"fail_dist": Distribution.WEIBULL.value, "fail_params": [shape, 100.0, 0.0]}
    if shape == 1.0:
        life = {"fail_dist": Distribution.EXPONENTIAL.value, "fail_params": [100.0, 0.0]}
    return life, lambda rng, age: 100.0 * ((age / 100.0) ** shape - math.log(1.0 - rng.random())) ** (1.0 / shape)


@pytest.mark.parametrize("shape", [1.0, 3.0])
@pytest.mark.parametrize("settings", [
    Settings(TYPE_I, 0.5), Settings(TYPE_II, 0.5), Settings(TYPE_II, 0.0),
    Settings(TYPE_I, 0.5, start_age=55.0, duty=1.5),
    Settings(TYPE_II, 0.7, pm_every=41.0), Settings(TYPE_I, 0.7, pm_every=41.0, duty=0.5),
], ids=str)
def test_a_random_life_gives_the_same_average_number_of_failures(settings: Settings, shape: float) -> None:
    """The seeds are fixed, so this passes or fails every time. 4 standard errors
    is about 1 chance in 16,000 for each of the 12 cases."""
    runs, end = 200, 1500.0 if shape == 1.0 else 500.0    # a worn block fails very often
    life, draw = weibull(shape)
    rng = random.Random(1)

    def failures(logs: list[list[tuple[float, str]]]) -> list[int]:
        return [sum(what == "Failed" for _, what in log) for log in logs]

    got = failures(engine(settings, end, life, runs, seed=1))
    want = failures([reference(settings, end, lambda age: draw(rng, age)) for _ in range(4 * runs)])
    error = math.sqrt(statistics.variance(got) / len(got) + statistics.variance(want) / len(want))
    assert abs(statistics.mean(got) - statistics.mean(want)) < 4.0 * error
