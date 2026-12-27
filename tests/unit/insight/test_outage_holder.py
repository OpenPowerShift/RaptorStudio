"""Who holds the system down, and for what (#699)."""
from __future__ import annotations

import pytest

from raptor.api import build
from raptor.api.insight.attribution import attribute_batch, attribute_trial
from raptor.api.insight.outage_holder import SystemPaths, waits_after_delay
from raptor.core.engine.runner import run_simulation
from tests.unit.insight.test_attribution import _line, fixed, parallel, series


def replay(spec):
    rbd = build.build_from_spec(spec)
    return attribute_trial(run_simulation(rbd, 1)[0], paths=SystemPaths(rbd))


def held(trial):
    return {trial.names[k]: v for k, v in trial.holding.items()}


def series_with_a_pair(length):
    """Start - G - T - (A | B) - End: neither A nor B alone stops it."""
    spec = parallel(fixed("A", 21, 30, pre_ldt_dist=19, pre_ldt_params=[4, 0, 0]),
                    fixed("B", 900, 1), length=length)
    spec["blocks"] += [fixed("G", 10, 5), fixed("T", 12, 20)]
    spec["links"] = [link for link in spec["links"] if link != {"from": "Start", "to": "S"}]
    spec["links"] += [{"from": "Start", "to": "G"}, {"from": "G", "to": "T"},
                      {"from": "T", "to": "S"}]
    return spec


def test_an_element_the_system_can_do_without_never_holds_it_down():
    # G stops the system at 10 and is back at 15; T, down 12..32, holds it
    # from then; A goes down at 21 but B carries on without it.
    trial = replay(series_with_a_pair(33.0))
    got = held(trial)
    assert set(got) == {"G", "T"}
    assert "logistics" not in trial.cause_time
    assert trial.red_time == pytest.approx(sum(got.values()))
    assert trial.cause_time == pytest.approx({"repair": trial.red_time})


def test_the_element_that_completes_the_loss_takes_over_from_the_initiator():
    # A is down 10..40 and B 12..22, so B starts the outage; C goes down at
    # 15. When B is back only A is down of the pair and C stops it by itself.
    spec = parallel(fixed("A", 10, 30), fixed("B", 12, 10), length=39.0)
    spec["blocks"].append(fixed("C", 15, 20))
    spec["links"] = [link for link in spec["links"] if link != {"from": "J", "to": "End"}]
    spec["links"] += [{"from": "J", "to": "C"}, {"from": "C", "to": "End"}]
    got = held(replay(spec))
    assert "A" not in got
    assert got["B"] >= 10.0 and got["C"] >= 13.0


def test_a_phased_or_missing_model_keeps_the_most_recent_element_rule():
    assert SystemPaths(None).completing([("block", 1)]) is None
    spec = series_with_a_pair(33.0)
    trial = attribute_trial(run_simulation(build.build_from_spec(spec), 1)[0])
    assert "A" in held(trial)


def test_the_batch_passes_the_model_on():
    rbd = build.build_from_spec(series_with_a_pair(33.0))
    result = attribute_batch(rbd, run_simulation(rbd, 1))
    assert set(result["causes"]) == {"repair"}


LDT = {"pre_ldt_dist": 19, "pre_ldt_params": [2, 0, 0]}


def test_a_spare_wait_after_a_pre_repair_delay_is_a_spare_wait():
    # A fails at 10, its delay ends at 12, the spare arrives at 15
    a = fixed("A", 10, 3, sparing_type="Custom", stock=0, rso=1, new_spares=1,
              arrive_every=15, eso=0, **LDT)
    causes = replay(series(a, length=20.0)).cause_time
    assert causes == pytest.approx({"logistics": 2.0, "wait_spare": 3.0, "repair": 3.0})


def test_a_spare_that_never_came_before_the_end_is_still_a_spare_wait():
    a = fixed("A", 10, 3, sparing_type="Custom", stock=0, rso=1, new_spares=1,
              arrive_every=50, eso=0, **LDT)
    causes = replay(series(a, length=20.0)).cause_time
    assert causes == pytest.approx({"logistics": 2.0, "wait_spare": 8.0})


@pytest.mark.parametrize("length", [40.0, 15.0])
def test_a_crew_wait_after_a_pre_repair_delay_is_a_crew_wait(length):
    blocks = [fixed(n, 10, 4, num_resources=1, resource_name="Crew", **LDT)
              for n in ("A", "B")]
    trial = replay(series(*blocks, length=length,
                          resources=[{"name": "Crew", "num_in": 1}]))
    waits = sum(own.get("wait_resource", 0.0) for own in trial.own_time.values())
    assert waits >= min(4.0, length - 12.0) - 1e-9


def test_a_spare_then_a_crew_are_two_waits():
    def at(t, action, comment):
        return _line(t, "Block", "A", action, comment, ("block", 1))
    lines = [at(1, "Failed", "x"), at(1, "Sparing", "No_spare_in_stock-P"),
             at(1, "RepHold", "LDT"), at(2, "End_Pre-LDT", "Time=1"),
             at(3, "Sparing", "2_Spare(s)_ordered_(stock=0)"),
             at(5, "Sparing", "Spare_Arrived"),
             at(9, "Sparing", "Obtained_1_Resource(s)"), at(9, "Repairing", "1Crew")]
    assert waits_after_delay(lines) == {3: "wait_spare", 5: "wait_resource"}
    # no gap: the repair starts as soon as the delay ends
    assert waits_after_delay([*lines[2:4], at(2, "Repairing", "1Crew")]) == {}
