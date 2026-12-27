"""Rules that one small model cannot show: about every pair of states, every
run after the first, every way to share out flow, and chance."""
from __future__ import annotations

import random
from itertools import product

import pytest

from raptor.api.build import build_from_spec
from raptor.core.analytical.survival import sf
from raptor.core.engine.dependency import distro_mean, draw_dependency_action
from raptor.core.engine.load import load_model
from raptor.core.engine.nodes import (
    NodeStatistics,
    _node_change_state_deltas,
    change_node_state,
    set_link_status_mirrored,
)
from raptor.core.engine.runner import run_simulation
from raptor.core.model import ActiveStatus, Link, LinkStatus, NodeStatus, RBDHier, RBDNode
from raptor.core.rng import Distribution
from tests.behaviour.harness import run

from .cases import CASES, NEVER, SHARES, Case, block, depends, flow, model, node, parallel, series, standby, two_feeds
from .check import figure
from .cases import CASES, NEVER, SHARES, Case, block, depends, flow, model, node, series, standby, standby_in_standby, two_feeds
from .check import availability, figure, history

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


def test_the_capacity_plot_file_has_a_line_for_each_change_of_flow():
    """Two feeds of 50. A is down 50-60, so 100 falls to 50 and comes back. The
    columns are time, flow and capacity, 22 and 11 characters wide."""
    lines: list[str] = []
    spec = two_feeds(1, 50, block("A", 50, 10), block("B", NEVER))
    run_simulation(build_from_spec(spec, auto_layout=False), _capacity_sink=lines)
    header, *rows = lines[:lines.index("")]
    assert header.split() == ["SimulationTime", "Flow", "Capacity"]
    assert rows == [f"{time:<22}{amount:<11}{amount:<9}"
                    for time, amount in (("0.000000", 100), ("50.000000", 50), ("60.000000", 100))]


def test_a_hierarchy_shows_the_state_of_its_out_node_while_the_run_is_live():
    """Its own colour is the last state, and its dot counts what is wrong now.
    A node of any other type changes neither."""
    hierarchy = RBDHier(id=1, name="H")

    def settle(kind: int, state: NodeStatus) -> tuple:
        out.type_node = kind
        change_node_state(out, NodeStatistics(), state, ActiveStatus.ACTIVE, 0.0, hiers_by_id={1: hierarchy})
        return hierarchy.status, hierarchy.dsi_state, hierarchy.dsi_reds, hierarchy.dsi_oranges

    out = RBDNode(id=12, node_name="Out", parent_id=1)
    up, down, maintained = NodeStatus.ALL_UP, NodeStatus.DOWN, NodeStatus.PM
    assert settle(5, down) == (down, down, 1, 0)
    assert settle(5, down) == (down, down, 1, 0)
    assert settle(5, maintained) == (maintained, maintained, 0, 1)
    assert settle(5, up) == (up, up, 0, 0)
    assert settle(2, down) == (up, up, 0, 0)


def test_the_draw_log_names_the_link_a_switch_was_drawn_for(tmp_path):
    """B's link into the group is the fourth drawn, and only its switch is a
    matter of chance."""
    spec = standby(block("A", 1, 100), block("B", NEVER), switch={"a_prob": 0.5}, length=2.0)
    run_simulation(build_from_spec(spec, auto_layout=False), sim_details_path=str(tmp_path / "draws.txt"))
    text = (tmp_path / "draws.txt").read_text()
    assert "link 4" in text, text


def test_the_lines_on_both_sides_of_a_block_take_the_same_colour():
    """A block's output line has the status; its input lines are its siblings and
    follow it. A line that belongs to another block does not."""
    after, before, other = links = [Link(object_num=number, status=LinkStatus.UP) for number in (1, 2, 3)]
    after.siblings_group = [2]
    changes: list[int] = []
    for status in (LinkStatus.DOWN, LinkStatus.PM, LinkStatus.UP):
        set_link_status_mirrored(after, status, {link.object_num: link for link in links},
                                 on_link_status_change=lambda: changes.append(1))
        assert (after.status, before.status, other.status) == (status, status, LinkStatus.UP)
    assert len(changes) == 4, "both lines, on leaving Up and on coming back, but not from Down to PM"


class _Draws:
    """A random source that gives one chosen number."""

    def __init__(self, number: float) -> None:
        self.number = number

    def draw_number(self, _distribution, limits) -> float:
        low, high = limits
        return low + self.number * (high - low)


@pytest.mark.parametrize(("number", "action"), [
    (0.0, "DoNothing"), (0.199, "DoNothing"), (0.201, "GoIdle"), (0.499, "GoIdle"),
    (0.501, "GoToPM"), (0.599, "GoToPM"), (0.601, "InducedFailure"), (0.999, "InducedFailure")])
def test_a_shared_out_dependency_goes_by_its_percentages(number, action):
    """20% nothing, 30% idle, 10% maintenance, 40% failure: one number decides."""
    spec = series(block("A", 50), block("B", NEVER, 10, **depends(
        "RBDBlock", 1, nothing=20, idle=30, maintain=10, fail=40)))
    follower = load_model(build_from_spec(spec, auto_layout=False)).blocks_by_id[2]
    assert draw_dependency_action(follower, _Draws(number), 50.0) == action


@pytest.mark.parametrize(("counted_from", "lives"), [(0.0, [50, 50, 50]), (100.0, [10, 50])])
def test_each_time_to_failure_runs_from_the_last_recovery(counted_from, lives):
    """A runs 50 and is repaired in 10, so it fails at 50, 110 and 170. When
    counting starts at 100, the first life is only the 10 since then."""
    reports: list = []
    spec = series(block("A", 50, 10), length=200, system={"start_stats": counted_from})
    run_simulation(build_from_spec(spec, auto_layout=False), _report_sink=reports)
    assert reports[0].sys_fail_times == lives


@pytest.mark.parametrize(("backed_up", "rows"), [
    (False, ["0.8 0.8 0 0.2 0.8", "0.6 0.6 0 0.4 0.4", "0.533333 0.533333 0 0.466667 0.4", "0.555556 0.555556 0 0.444444"]),
    (True, ["1 0.8 0.2 0 1", "1 0.6 0.4 0 1", "1 0.533333 0.466667 0 1", "1 0.555556 0.444444 0"]),
])
def test_the_availability_plot_file_adds_up_the_time_in_each_colour(backed_up, rows):
    """A is down 20-40 and 60-80: 5 of the first 25, 20 of 50, 35 of 75 and 40 of
    90. The columns are availability, Green, Yellow, Red, and availability since
    the row before, which the last row leaves out. With B beside it, the time
    A is down is Yellow and the system is never down."""
    spec = parallel(1, block("A", 20, 20), block("B", NEVER), length=90) if backed_up else series(
        block("A", 20, 20), length=90)
    lines: list[str] = []
    run_simulation(build_from_spec(spec, auto_layout=False), _ao_sink=lines, ao_plot_interval=25.0)
    found = [line.split() for line in lines if line[:1].isdigit()]
    expected = list(zip((25, 50, 75, 90), rows))
    assert [[float(word) for word in row] for row in found] == [
        [time, *map(float, row.split())] for time, row in expected]


@pytest.mark.parametrize(("law", "params"), [
    ("BETA", [2.0, 3.0]), ("CHI_SQUARE", [4.0]), ("EXPONENTIAL", [10.0, 5.0]), ("ERLANG", [3.0, 2.0]),
    ("GAMMA", [2.5, 4.0, 3.0]), ("LOGNORMAL", [10.0, 3.0]), ("NORMAL", [50.0, 5.0]),
    ("UNIFORM_REAL", [10.0, 30.0]), ("PEARSON5", [6.0, 20.0, 2.0]), ("PEARSON6", [3.0, 6.0, 4.0]),
    ("TRIANGULAR", [5.0, 10.0, 30.0]), ("WEIBULL", [2.0, 10.0, 5.0]),
])
def test_the_average_life_is_the_area_under_the_survival_curve(law, params):
    """True of any life that cannot be negative. The engine uses the average to
    start a block part-used, and for maintenance that waits for a share of it."""
    code, step = int(Distribution[law]), 0.01
    area = step * sum(sf(code, params, (i + 0.5) * step) for i in range(30_000))
    assert distro_mean(code, params) == pytest.approx(area, rel=1e-3)
@pytest.mark.parametrize("seed", range(40))
def test_a_plain_node_between_two_standby_groups_changes_nothing(seed):
    """It has one way in and one way out, so it can only pass on what it is told.
    With it Raptor 7 gives these answers too; without it Raptor 7 is wrong, or
    stops (issue 821)."""
    rng = random.Random(seed)
    units = [(rng.randint(5, 60), rng.randint(5, 60)) for _ in range(3)]
    joined, apart = (run(standby_in_standby(*units, between=between)) for between in (False, True))
    for name in ("Main", "Backup", "Spare", "G", "J", "System"):
        assert history(joined.events, name) == history(apart.events, name), (name, units)
    assert availability(joined) == availability(apart)
