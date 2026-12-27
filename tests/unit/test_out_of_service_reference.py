"""Cut and Linked, checked by working the answer out separately.

Raptor 7 has no Out of Service, so no golden model can say whether it is right.
Here every block has a fixed life and a fixed repair, so when it is up needs no
simulation: up for its life, down for its repair, and so on. `availability` puts
those times through the diagram's own logic. A cut block is never up and a
linked block always is. It shares no code with the engine, and there is no
chance involved, so the two must agree exactly.
"""
from __future__ import annotations

import random
from itertools import pairwise
from typing import Any

import pytest

from raptor.api.build import build_from_spec
from raptor.core.engine.runner import run_simulation
from tests.behaviour.harness import FIXED
from tests.unit.solver_networks import network

END = 1000.0


def diagram(seed: int) -> tuple[dict[str, Any], dict[str, str]]:
    """A random diagram with fixed times, and what is out of service in it:
    `{"block:3": "cut", "hier:7": "linked", ...}`."""
    spec, rng = network(seed, repaired=True), random.Random(seed)
    states = {f"{kind}:{row['id']}": rng.choice(["cut", "linked"])
              for kind, rows in (("hier", spec["hierarchies"]), ("block", spec["blocks"]))
              for row in rows if rng.random() < (0.5 if kind == "hier" else 0.25)}
    for block in spec["blocks"]:
        for name in ("pre_dist", "pre_params", "post_dist", "post_params", "duty_cycle"):
            block.pop(name, None)
        block.update(fdist=FIXED, fparams=(rng.uniform(40.0, 160.0), 0.0, 0.0),
                     rdist=FIXED, rparams=(rng.uniform(5.0, 40.0), 0.0, 0.0))
        if f"block:{block['id']}" in states:    # out of service, so none of this may count
            block.update(uses_pm=1, pm_freq=30.0, pm_dist=FIXED, pm_params=[9.0], start_age=20.0)
    return spec, states


def state_of(row: dict[str, Any], spec: dict[str, Any], states: dict[str, str]) -> str | None:
    """The block's own state, or that of the nearest hierarchy around it."""
    parents = {hier["id"]: hier.get("parent", 0) for hier in spec["hierarchies"]}
    found, around = states.get(f"block:{row['id']}"), row.get("parent", 0)
    while found is None and around:
        found, around = states.get(f"hier:{around}"), parents[around]
    return found


def availability(spec: dict[str, Any], states: dict[str, str]) -> float:
    changes, always = {0.0, END}, {}
    for block in spec["blocks"]:
        always[block["name"]] = state_of(block, spec, states)
        life, repair = block["fparams"][0], block["rparams"][0]
        for cycle in range(int(END / (life + repair)) + 1):
            changes |= {cycle * (life + repair), cycle * (life + repair) + life}
    names = {node["id"]: node["name"] for node in spec["nodes"]}
    way_in = {hier["name"]: names[hier["in_id"]] for hier in spec["hierarchies"]}
    way_out = {hier["name"]: names[hier["out_id"]] for hier in spec["hierarchies"]}
    before: dict[str, list[str]] = {}
    for link in spec["links"]:
        before.setdefault(way_in.get(link["to"], link["to"]), []).append(way_out.get(link["from"], link["from"]))
    needed = {node["name"]: node.get("k", 1) for node in spec["nodes"]}
    blocks = {block["name"]: block for block in spec["blocks"]}
    start, end = (next(node["name"] for node in spec["nodes"] if node["type"] == kind) for kind in (1, 3))

    def works(name: str, now: float, known: dict[str, bool]) -> bool:
        """Is there a good path from the start up to and through *name*?"""
        if name not in known:
            fed = [works(source, now, known) for source in before.get(name, [])]
            if name == start:
                known[name] = True
            elif name in blocks:
                life, repair = blocks[name]["fparams"][0], blocks[name]["rparams"][0]
                up = {"cut": False, "linked": True, None: now % (life + repair) < life}[always[name]]
                known[name] = up and any(fed)
            else:
                known[name] = sum(fed) >= needed[name]
        return known[name]

    times = sorted(time for time in changes if time <= END)
    return sum(later - earlier for earlier, later in pairwise(times)
               if works(end, (earlier + later) / 2.0, {})) / END


def simulated(spec: dict[str, Any], states: dict[str, str]) -> float:
    rbd = build_from_spec(spec, auto_layout=False)
    rbd.out_of_service = dict(states)
    reports: list = []
    run_simulation(rbd, 1, _report_sink=reports, collect_logs=False)
    return reports[0].availability


@pytest.mark.parametrize("batch", range(4))
def test_cut_and_linked_give_the_availability_worked_out_separately(batch: int) -> None:
    for seed in range(50 * batch, 50 * batch + 50):
        spec, states = diagram(seed)
        assert simulated(spec, states) == pytest.approx(availability(spec, states), abs=1e-6), (seed, states)


@pytest.mark.parametrize("states, answer", [
    ({}, 0.8),
    ({"hier:2": "linked"}, 1.0),
    ({"hier:2": "cut"}, 0.0),
    ({"hier:2": "cut", "hier:3": "linked"}, 1.0),
    ({"hier:2": "cut", "hier:3": "cut", "block:1": "linked"}, 1.0),
], ids=str)
def test_the_nearest_state_counts(states: dict[str, str], answer: float) -> None:
    """Block 1 is in hierarchy 3, which is in hierarchy 2. In service it is up for
    80 of every 100. The random diagrams nest too, but there it never decides."""
    spec = {
        "system": {"run_length": END, "num_runs": 1},
        "blocks": [{"id": 1, "name": "A", "fdist": FIXED, "fparams": (80.0, 0.0, 0.0),
                    "rdist": FIXED, "rparams": (20.0, 0.0, 0.0), "parent": 3}],
        "hierarchies": [{"id": 2, "name": "Outer", "in_id": 12, "out_id": 13, "level": 1},
                        {"id": 3, "name": "Inner", "in_id": 14, "out_id": 15, "level": 2, "parent": 2}],
        "nodes": [{"id": 10, "name": "Start", "type": 1}, {"id": 11, "name": "End", "type": 3},
                  {"id": 12, "name": "In2", "type": 4, "parent": 2}, {"id": 13, "name": "Out2", "type": 5, "parent": 2},
                  {"id": 14, "name": "In3", "type": 4, "parent": 3}, {"id": 15, "name": "Out3", "type": 5, "parent": 3}],
        "links": [{"from": a, "to": b} for a, b in (("Start", "Outer"), ("Outer", "End"), ("In2", "Inner"),
                                                    ("Inner", "Out2"), ("In3", "A"), ("A", "Out3"))],
    }
    assert simulated(spec, states) == pytest.approx(answer, abs=1e-6)
    assert availability(spec, states) == pytest.approx(answer)


def test_the_diagrams_cover_what_they_claim() -> None:
    """Both states on blocks and on hierarchies, a block whose own state differs
    from the hierarchy around it, and answers that are not all 0 or 1."""
    drawn = [diagram(seed) for seed in range(200)]
    kinds = {(key.split(":")[0], state) for _, states in drawn for key, state in states.items()}
    assert kinds == {(kind, state) for kind in ("block", "hier") for state in ("cut", "linked")}
    assert any(states.get(f"block:{row['id']}") not in (None, states.get(f"hier:{row['parent']}"))
               and f"hier:{row['parent']}" in states
               for spec, states in drawn for row in spec["blocks"] if row.get("parent"))
    answers = [availability(spec, states) for spec, states in drawn]
    assert sum(0.0 < answer < 1.0 for answer in answers) > 60

