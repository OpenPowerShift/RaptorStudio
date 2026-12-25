"""Rules that one small model cannot show: about every pair of states, about
every run after the first, and about chance."""
from __future__ import annotations

from itertools import product

import pytest

from raptor.core.engine.nodes import _node_change_state_deltas
from raptor.core.model import ActiveStatus, NodeStatus
from tests.behaviour.harness import run

from .cases import CASES, NEVER, Case, block, standby

#: What a node counts as, to the nodes after it, while it is in use.
COUNTS_AS = {NodeStatus.ALL_UP: "run", NodeStatus.DEGRADED: "run", NodeStatus.DOWN: "fail",
             NodeStatus.IDLE: "idle", NodeStatus.STANDBY: "standby", NodeStatus.PM: "pm"}
#: What it counts as when a phase bypasses it or cuts it, whatever its own state.
BY_PHASE = {ActiveStatus.LINKED: "run", ActiveStatus.CUT: "fail"}


@pytest.mark.parametrize(("used_before", "used_after"), list(product(ActiveStatus, repeat=2)))
def test_a_change_takes_one_from_the_old_count_and_adds_one_to_the_new(used_before, used_after):
    for before, after in product(COUNTS_AS, repeat=2):
        expected = dict.fromkeys(("run", "fail", "idle", "standby", "pm"), 0)
        expected[BY_PHASE.get(used_before, COUNTS_AS[before])] -= 1
        expected[BY_PHASE.get(used_after, COUNTS_AS[after])] += 1
        found = _node_change_state_deltas(before, after, used_before, used_after)
        assert found == tuple(expected.values()), (before, after)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_a_second_run_starts_afresh(case: Case):
    """Every time is fixed, so anything the second run does differently was left
    over from the first."""
    reports = "\n".join(run(case.spec, runs=2).eor).split("***Run_")[1:]
    first, second = (report.split("\n", 1)[1].rstrip() for report in reports)
    assert second == first


@pytest.mark.parametrize("works", [0.3, 0.8])
def test_a_switch_works_as_often_as_its_probability(works):
    """A fails at 1 and only the switch can save the run, so the share of runs
    without a system failure is the switch's probability. The seed is fixed;
    four standard errors allow for chance."""
    runs = 1000
    result = run(standby(block("A", 1, 100), block("B", NEVER), switch={"a_prob": works}, length=2.0),
                 runs=runs, seed=1)
    row = next(line for line in result.final if line.startswith("Reliability"))
    found = float(row.split()[2])
    assert found == pytest.approx(works, abs=4 * (works * (1 - works) / runs) ** 0.5)
