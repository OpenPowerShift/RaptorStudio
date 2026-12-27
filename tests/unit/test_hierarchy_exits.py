"""An element linked straight into a hierarchy that leads to several places.

The first deliberate difference from Raptor 7's numbers. Raptor 7 passes such
an element's failure to the first exit only (`graph.py`, the In-node fix-up).
Drawing a node between the element and the hierarchy changes nothing about the
system, and Raptor 7 is right about that drawing, so each test compares the
two: every block, event and system line of every run must be the same.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from raptor.api.build import build_from_spec
from raptor.core.engine.fev import FevSession
from raptor.core.engine.load import load_model
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd
from raptor.core.fileio.rbds import load_rbds
from raptor.core.rng import Distribution as D

from .log_compare import read_capture_text
from .solver_networks import network

FIXTURES = Path(__file__).parents[1] / "fixtures" / "hierarchy_exits"


def _block(name: str, life: float = 40.0, repair: float = 15.0, **more) -> dict:
    return {"name": name, "fdist": int(D.EXPONENTIAL),
            "fparams": (life, 0.0, 0.0), "rdist": int(D.EXPONENTIAL),
            "rparams": (repair, 0.0, 0.0), **more}


def _station(node: bool) -> dict:
    """Two of three pumps are needed. Two hang on one transformer, through a
    switchboard drawn as a hierarchy; the third has a supply of its own."""
    inlet = ([("Transformer", "J"), ("J", "Switchboard")] if node
             else [("Transformer", "Switchboard")])
    links = [("Start", "Supply"), ("Supply", "Transformer"),
             ("Supply", "Pump_3"), *inlet, ("in1", "Busbar"),
             ("Busbar", "out1"), ("Switchboard", "Split"),
             ("Split", "Pump_1"), ("Split", "Pump_2"),
             ("Pump_1", "Vote"), ("Pump_2", "Vote"), ("Pump_3", "Vote"),
             ("Vote", "End")]
    return {
        "blocks": [_block("Transformer", id=1),
                   _block("Busbar", id=2, parent=21),
                   *(_block(f"Pump_{i}", id=2 + i) for i in (1, 2, 3))],
        "events": [],
        "hierarchies": [{"id": 21, "name": "Switchboard", "in_id": 31,
                         "out_id": 32}],
        "nodes": [{"id": 11, "name": "Start", "type": 1},
                  {"id": 12, "name": "Supply", "type": 2},
                  {"id": 13, "name": "Split", "type": 2},
                  {"id": 14, "name": "Vote", "type": 2, "k": 2},
                  {"id": 16, "name": "End", "type": 3},
                  {"id": 31, "name": "in1", "type": 4, "parent": 21},
                  {"id": 32, "name": "out1", "type": 5, "parent": 21},
                  *([{"id": 15, "name": "J", "type": 2}] if node else [])],
        "links": [{"from": a, "to": b} for a, b in links],
        "system": {"run_length": 600.0, "num_runs": 4},
    }


def _of(spec: dict, name: str) -> dict:
    return next(row for kind in ("blocks", "nodes") for row in spec[kind]
                if row["name"] == name)


def _join(spec: dict, a: str, b: str) -> dict:
    return next(row for row in spec["links"]
                if (row["from"], row["to"]) == (a, b))


def _plain(spec: dict) -> None:
    """The station as it is."""


def _event(spec: dict) -> None:
    """The element is an event, such as a breaker that may not close."""
    spec["blocks"].remove(_of(spec, "Transformer"))
    spec["events"].append({"id": 1, "name": "Transformer", "prob": 0.5})
    spec["system"]["num_runs"] = 12


def _two_in_a_row(spec: dict) -> None:
    """A cable follows the transformer; either one stops both pumps."""
    spec["blocks"].append(_block("Cable", id=6))
    after = spec["links"][3]
    assert after["from"] == "Transformer"
    after["from"] = "Cable"
    spec["links"].append({"from": "Transformer", "to": "Cable"})


def _nested(spec: dict) -> None:
    """The whole arrangement sits inside a site."""
    spec["hierarchies"][0].update(parent=22, level=2)
    spec["hierarchies"].append(
        {"id": 22, "name": "Site", "in_id": 41, "out_id": 42, "level": 1})
    for row in (*spec["blocks"], *spec["nodes"]):
        if "parent" not in row and row["name"] not in ("Start", "End"):
            row["parent"] = 22
    spec["nodes"] += [{"id": 41, "name": "in2", "type": 4, "parent": 22},
                      {"id": 42, "name": "out2", "type": 5, "parent": 22}]
    _join(spec, "Start", "Supply")["from"] = "in2"
    _join(spec, "Vote", "End")["to"] = "out2"
    spec["links"] += [{"from": "Start", "to": "Site"},
                      {"from": "Site", "to": "End"}]


def _follower(spec: dict) -> None:
    """Pump 3 stops while the vote is lost; Pump 1 follows the transformer."""
    _of(spec, "Pump_3").update(dep_type="RBDNode", dep_num=14,
                               dep_idle=100.0)
    _of(spec, "Pump_1").update(dep_type="RBDBlock", dep_num=1,
                               dep_idle=100.0)


def _whole_system(spec: dict) -> None:
    """Every pump stops while the system is down."""
    for name in ("Transformer", "Pump_1", "Pump_2", "Pump_3"):
        _of(spec, name).update(dep_type="RBDNode", dep_num=-2,
                               dep_idle=100.0)


def _own_node(spec: dict) -> None:
    """The transformer and its cable both follow the node they feed, so the
    one stops when the other is down."""
    _two_in_a_row(spec)
    for name in ("Transformer", "Cable"):
        _of(spec, name).update(dep_type="RBDNode", dep_num=-1, dep_idle=100.0)


def _standby_after(spec: dict) -> None:
    """Pump 3 waits in cold standby for the other two."""
    _of(spec, "Vote").update(cold=1, k_star=2)
    for i, pump in enumerate(("Pump_1", "Pump_2", "Pump_3"), 1):
        _join(spec, pump, "Vote").update(cold_pri=i, a_prob=1.0)


def _maintained(spec: dict) -> None:
    """The transformer has planned maintenance and a limited stock of spares,
    so its last failure can be for good."""
    _of(spec, "Transformer").update(
        uses_pm=1, pm_freq=25.0, pm_dist=int(D.FIXED), pm_params=(4.0, 0, 0),
        sp_type="Custom", stock=2)


def _phased(spec: dict) -> None:
    """The transformer is bypassed in the second of two phases."""
    fixed = int(D.FIXED)
    spec["phases"] = [{"name": "Day", "dist": fixed, "params": (30.0, 0, 0)},
                      {"name": "Night", "dist": fixed, "params": (20.0, 0, 0)}]
    spec["phase_states"] = {"Transformer": ["A: 1.000", "L: 1.000"],
                            "Pump_2": ["A: 1.000", "C: 1.000"],
                            "Vote": [2, 1]}


def _capacity(spec: dict) -> None:
    """Flow through the station is analysed."""
    spec["system"].update(capacity=1, flow_generated=90)
    for pump in ("Pump_1", "Pump_2", "Pump_3"):
        _join(spec, pump, "Vote").update(nom_flow=30, max_flow=45)


#: Seeds of random diagrams in which some hierarchy has several exits.
SEEDS = {False: (10, 19, 88), True: (6, 18, 34, 52, 74)}

FEATURES = [_plain, _event, _two_in_a_row, _nested, _follower, _whole_system,
            _own_node, _standby_after, _maintained, _phased, _capacity]


def _run(rbd, runs: int) -> tuple[list, list]:
    """Each run's lines, less those of nodes: the extra node has its own, and
    link numbers differ. And each run's report."""
    reports: list = []
    logs, _, _ = run_simulation_with_reports(rbd, runs, date="x",
                                             report_sink=reports)
    kept = [[line for line in log
             if line.split()[1] in ("Block", "Event", "System")]
            for log in logs]
    assert all(kept)
    return kept, reports


def _pair(feature) -> tuple[dict, dict]:
    specs = _station(False), _station(True)
    for spec in specs:
        feature(spec)
    return specs


@pytest.mark.parametrize("feature", FEATURES, ids=lambda f: f.__name__[1:])
def test_same_as_with_a_node_between(feature):
    straight, with_node = _pair(feature)
    runs = straight["system"]["num_runs"]
    lines, reports = _run(build_from_spec(copy.deepcopy(straight)), runs)
    expected, wanted = _run(build_from_spec(copy.deepcopy(with_node)), runs)
    assert lines == expected
    assert [r.availability for r in reports] == [
        r.availability for r in wanted]
    # The element has to matter, or the comparison proves nothing.
    assert any("Red" in line for log in lines for line in log)


@pytest.mark.parametrize("feature", [_plain, _event, _nested],
                         ids=lambda f: f.__name__[1:])
def test_failure_effects_view_agrees(feature):
    colours = []
    for spec in _pair(feature):
        session = FevSession(build_from_spec(spec))
        seen = [session.system_color]
        if spec["events"]:
            [event] = session.model.events_by_id.values()
            for _ in range(2):
                session.click_event(event.id)
                seen.append(session.system_color)
        else:
            block = session.block_by_name("Transformer")
            for _ in range(3):
                session.click_block(block.id)
                seen.append(session.system_color)
        colours.append([str(c) for c in seen])
    straight, with_node = colours
    assert straight == with_node
    assert len(set(straight)) > 1


def test_one_exit_is_still_raptor_7s_rule():
    """Nothing is lost with one exit, so that wiring is left alone."""
    spec = _station(False)
    spec["links"].remove(_join(spec, "Split", "Pump_2"))
    spec["links"].append({"from": "Supply", "to": "Pump_2"})
    model = load_model(build_from_spec(spec))
    transformer = next(b for b in model.blocks_by_id.values()
                       if b.name == "Transformer")
    out = model.nodes_by_id[32]
    assert [transformer.downstream_link_id] == out.propagates_to_link_ids
    assert model.nodes_by_id[31].propagates_to_node_ids == []


@pytest.mark.parametrize("repaired", [False, True])
def test_random_diagrams_agree(repaired):
    for seed in SEEDS[repaired]:
        straight = build_from_spec(network(seed, repaired=repaired,
                                           direct=True))
        with_node = build_from_spec(network(seed, repaired=repaired))
        assert _run(straight, 3)[0] == _run(with_node, 3)[0], seed
        model = load_model(straight)
        assert any(model.nodes_by_id[h.in_id].propagates_to_node_ids
                   for h in model.hiers_by_id.values())


@pytest.mark.parametrize("suffix", ["rbd", "rbds"])
def test_pump_station_by_hand(suffix):
    """The case in issue 764. The transformer runs 10 days and is down 5, so
    in 30 days the station is down for days 10-15 and 25-30: 20/30 up. Raptor 7
    says 1 for PumpStation and 0.666666667 for PumpStationWithNode (its own
    reports are beside the models)."""
    for name in ("PumpStation", "PumpStationWithNode"):
        rbd = (load_rbds if suffix == "rbds" else load_rbd)(str(FIXTURES / f"{name}.{suffix}"))
        _, [report] = _run(rbd, 1)
        assert report.availability == pytest.approx(20 / 30, abs=1e-12)


def _raptor_7(name: str, report: str) -> list[list[str]]:
    """A report Raptor 7.0.12 wrote for a fixture, as words."""
    text = read_capture_text(FIXTURES / "raptor7" / f"rpt_{report}_{name}.txt")
    return [line.split() for line in text.splitlines() if line.split()]


def test_raptor_7_agrees_once_a_node_is_drawn():
    """Its log of the other drawing is ours, line for line."""
    logs, _, _ = run_simulation_with_reports(
        load_rbd(str(FIXTURES / "PumpStationWithNode.rbd")), 1, date="x")
    theirs = [words for words in _raptor_7("PumpStationWithNode", "events")
              if words[0][0].isdigit() and "Begin_Run_1" not in words]
    assert [line.split() for line in logs[0]
            if line[:1].isdigit() and "Begin_Run" not in line] == theirs


def test_what_raptor_7_says_without_the_node():
    """The recorded evidence: it loses one pump where two have no supply."""
    [availability] = [words[1] for words in _raptor_7(
        "PumpStation", "end_of_run") if words[0] == "Availability"]
    assert float(availability) == 1.0
    at_failure = [words[4] for words in _raptor_7("PumpStation", "events")
                  if words[0] == "10.000000" and words[1] == "Node"]
    assert at_failure == ["2-2/3_df10_ur11_ur12"]
