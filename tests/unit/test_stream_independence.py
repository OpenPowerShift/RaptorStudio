"""Do blocks and runs draw numbers that have nothing to do with each other?

Raptor 7 has neither separate block streams nor parallel runs, so no golden model
can say. Here equal blocks run for one mission with no repair. If their lives are
independent, the number that fail in a run follows the binomial distribution. Its
average shows wrong lives. Its spread shows blocks that fail together: two blocks
on one stream (#719) leave the average alone and widen the spread.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter
from itertools import pairwise

import pytest

from raptor.api.build import build_from_spec, parallel
from raptor.core.engine.runner import run_simulation
from raptor.core.rng import Distribution

MISSION, MEAN_LIFE, RUNS = 50.0, 100.0, 800


def failure_times(blocks: int, streams: str, workers: int) -> list[list[str]]:
    """For each run, when each block that failed did so."""
    spec = parallel(blocks)
    for block in spec["blocks"]:
        block.update(fdist=int(Distribution.EXPONENTIAL), fparams=(MEAN_LIFE, 0.0, 0.0),
                     rdist=int(Distribution.NONE), rparams=(0.0, 0.0, 0.0))
    spec["system"] = {"run_length": MISSION, "num_runs": RUNS, "termination": "TimeSim"}
    rbd = build_from_spec(spec, auto_layout=False)
    rbd.experiment = {**(rbd.experiment or {}), "streams": streams}
    rows = [[line.split("\t") for line in log] for log in run_simulation(rbd, RUNS, num_workers=workers)]
    return [[row[0].strip() for row in run if len(row) > 3 and row[1].strip() == "Block" and row[3].strip() == "Failed"]
            for run in rows]


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("blocks, streams", [(40, "model"), (40, "separate"), (60, "separate")])
def test_the_number_of_failures_is_binomial(blocks: int, streams: str, workers: int) -> None:
    """60 is more blocks than there are streams to give out (49). The seeds are
    fixed. 4 standard errors is about 1 chance in 16,000 for each comparison."""
    runs = failure_times(blocks, streams, workers)
    counts = [len(run) for run in runs]
    chance = 1.0 - math.exp(-MISSION / MEAN_LIFE)
    spread = blocks * chance * (1.0 - chance)
    assert abs(statistics.mean(counts) - blocks * chance) < 4.0 * math.sqrt(spread / RUNS)
    assert abs(statistics.variance(counts) / spread - 1.0) < 4.0 * math.sqrt(2.0 / (RUNS - 1))
    # Neighbouring runs: how one run went says nothing about the next.
    average = statistics.mean(counts)
    together = statistics.mean((a - average) * (b - average) for a, b in pairwise(counts))
    assert abs(together / spread) < 4.0 / math.sqrt(RUNS)


@pytest.mark.parametrize("streams", ["model", "separate"])
def test_no_two_parallel_runs_are_the_same(streams: str) -> None:
    """Each worker has its own part of every stream. If two parts were the same
    or overlapped, the same life would turn up again in another run."""
    seen = Counter(time for run in failure_times(40, streams, 2) for time in run)
    assert sum(seen.values()) > 10_000
    # Times have six decimals: a few of 12,000 agree by chance, not hundreds.
    assert sum(count - 1 for count in seen.values()) < 20
