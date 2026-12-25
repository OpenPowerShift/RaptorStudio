"""Rules that one small model cannot show: about every pair of states, every
run after the first, every way to share out flow, and chance."""
from __future__ import annotations

import random
from itertools import product

import pytest

from raptor.core.engine.nodes import _node_change_state_deltas
from raptor.core.model import ActiveStatus, NodeStatus
from tests.behaviour.harness import run

from .cases import CASES, NEVER, SHARES, Case, block, flow, model, node, standby
from .check import figure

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


def _layout(rng: random.Random) -> tuple[dict, dict[str, int]]:
    """Two or three feeds into one or more nodes, some with a second limit after
    them. Returns the model and the most that each node can pass."""
    def limit() -> dict[str, int]:
        most = rng.choice([10, 20, 35, 50, 80, 100])
        return {"nom_flow": rng.randint(5, most), "max_flow": most}

    feeds = "ABC"[:rng.randint(2, 3)]
    blocks, nodes, links, room = [], [], [], {}
    for feed in feeds:
        into = f"J{rng.randrange(len(feeds))}"
        blocks.append(block(feed, NEVER))
        links += [{"from": "Start", "to": feed, "cap_pri": rng.choice([1, 1, 2])},
                  {"from": feed, "to": into, **(feed_limit := limit())}]
        room[into] = room.get(into, 0) + feed_limit["max_flow"]
    for name in room:
        nodes.append(node(name, full_flow=0))
        if rng.random() < 0.5:
            blocks.append(block(f"Z{name}", NEVER))
            nodes.append(node(f"K{name}", full_flow=0))
            links += [f"{name}>Z{name}", {"from": f"Z{name}", "to": f"K{name}", **(after := limit())},
                      f"K{name}>End"]
            room[name] = min(room[name], after["max_flow"])
        else:
            links.append(f"{name}>End")
    return model(blocks, nodes, links, length=1.0, system=flow(100), start=SHARES), room


@pytest.mark.parametrize("seed", range(60))
def test_flow_fills_every_path_that_has_room(seed):
    """With nothing failed, the system delivers the smaller of what is offered
    and what its paths can carry, however the limits are arranged."""
    spec, room = _layout(random.Random(seed))
    result = run(spec)
    assert float(figure(result, "UnitsProduced")) == min(100, sum(room.values()))
    for name, most in room.items():
        assert int(figure(result, f"NodeCapacity {name}").split()[2]) <= most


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
