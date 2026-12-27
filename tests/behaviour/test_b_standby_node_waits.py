"""Two rarely used routes: a standby node that waits for another node, and a
run with no blocks that counts missions.

Fixed times, and answers worked out by hand.
"""
from __future__ import annotations

from tests.behaviour.harness import details, run

FIXED = 19


def _block(name: str, life: float, repair: float) -> dict:
    return {"name": name, "fail_dist": FIXED, "fail_params": [life],
            "repair_dist": FIXED, "repair_params": [repair]}


def _switched(name: str, priority: int) -> dict:
    return {"from": name, "to": "J", "cold_pri": priority, "a_prob": 1.0, "auto_time": 0.0, "man_time": -1.0}


def test_a_standby_node_that_waits_for_another_node_still_counts_its_paths() -> None:
    """Why: while the node it depends on is down, a standby node must not
    switch, but it must still notice its own paths failing.

    Setup: J runs A, B and C, needs one of them, and depends on node N. N is
    down until 30, because M is cut in the first phase. A fails at 15 and B at
    20, and neither is repaired in the run. C never fails.

    Expected: J is short of a path from 15, then of two from 20, and C keeps
    the system up. The second failure changes the count but not the state. At
    30 J goes back to its own way of counting, with one path of three.

    Source: raptor/core/engine/cascade_cold.py (`apply_cold_logic`), whose
    `RunColdLogic` counts paths the ordinary way while `higherCold` is set.
    """
    joins = {"cold": 1, "k_star": 3, "pr": 0, "autos": 0}
    result = run({
        "system": {"run_length": 40, "num_runs": 1, "termination": "TimeSim"},
        "blocks": [_block("M", 999, 99), _block("A", 15, 99), _block("B", 20, 99), _block("C", 999, 99)],
        "phases": [{"name": "One", "mission": 1, "dist": FIXED, "params": [30]},
                   {"name": "Two", "mission": 1, "dist": FIXED, "params": [10]}],
        "phase_states": {"M": ["C: 1.000", "A: 1.000"]},
        "nodes": [{"name": "Start", "type": 1, "n": 0, "out": 1}, {"name": "N", "type": 2, "k": 1, "id": 50},
                  {"name": "J", "type": 2, "k": 1, **joins, "dep_type": "RBDNode", "dep_num": 50},
                  {"name": "K", "type": 2, "k": 1}, {"name": "End", "type": 3, "n": 1, "out": 0}],
        "links": [{"from": "Start", "to": n} for n in "MABC"] + [{"from": "M", "to": "N"}, {"from": "N", "to": "K"}]
        + [_switched(n, 10 * i) for i, n in enumerate("ABC", 1)]
        + [{"from": "J", "to": "K"}, {"from": "K", "to": "End"}]})
    states = [(e.time, e.new) for e in result.events if e.kind == "Node" and e.name == "J"]
    assert states == [(0.0, "Good"), (15.0, "Degraded"), (20.0, "Degraded"), (30.0, "Degraded")]
    assert [d.split("/")[0] for d in details(result, "Node", "J")] == ["3-1", "2-1", "1-1", "1"]
    assert not any(e.new == "Red" for e in result.events)


def test_a_run_of_events_alone_ends_after_its_last_mission() -> None:
    """Why: a model may have events and no blocks. A run that counts missions
    must still end when the last one does.

    Setup: one event that never fails, in series. A mission is two phases of 5,
    and the run is two missions.

    Expected: the run ends at 20. The event is reset once, and the mission has
    succeeded.

    Source: raptor/core/engine/cascade_status.py (`_end_simulation_now`), a
    port of `EndSimulation`.
    """
    result = run({
        "system": {"run_length": 2, "num_runs": 1, "termination": "CycleSim"},
        "blocks": [], "events": [{"name": "E", "dist": FIXED, "failVal": 1.0}],
        "phases": [{"name": name, "mission": 1, "dist": FIXED, "params": [5]} for name in ("One", "Two")],
        "nodes": [{"name": "Start", "type": 1, "n": 0, "out": 1}, {"name": "End", "type": 3, "n": 1, "out": 0}],
        "links": [{"from": "Start", "to": "E"}, {"from": "E", "to": "End"}]})
    rows = [" ".join(line.split()) for line in result.log]
    assert rows[-3:] == ["20.000000 Event E Armed End_sim",
                         "20.000000 System Phase_change Mission_success Finished_a_mission",
                         "20.000000 System Simulation_Terminate -- --"]
    assert sum("End_sim" in row for row in rows) == 1
