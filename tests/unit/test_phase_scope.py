"""Each run's figures split between its mission and non-mission phases.

The engine records the split (`raptor.core.engine.phase_split`) and
`raptor.api.phase_scope` works the figures out from it. The check on every
one of them: put the two parts together again and the whole run's own
figure comes out."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from raptor.api import phase_scope
from raptor.api.insight.attribution import attribute_batch
from raptor.api.phase_scope import MISSION, NON_MISSION
from raptor.api.run import _rd_to_dict
from raptor.core.engine.phase_split import FIGURE_FIELDS, PhaseFigures
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.builder import load

GOLDEN = Path(__file__).resolve().parents[1] / "golden"

#: Several mission phases round a non-mission one, outages that cross a
#: phase change, statistics that start late, and the three run types.
MODELS = ("Phasing3", "PhasingDemo", "PhasedWeakAnalysisMultiMissionProbe",
          "LadL6Time", "LadL8CEvents", "CycleSimStartStatsCapacityProbe",
          "PmMisDeferTimerProbe")


def _runs(name: str, runs: int = 5, workers: int = 1):
    rbd = load(GOLDEN / name / "input.rbd")
    rows: list = []
    logs, _eor, _fr = run_simulation_with_reports(
        rbd, date="2026-01-01", num_runs=runs, num_workers=workers, report_sink=rows)
    return rbd, logs, rows


def _together(split: dict[str, PhaseFigures]) -> PhaseFigures:
    a, b = split[MISSION], split[NON_MISSION]
    values = {}
    for name in FIGURE_FIELDS:
        x, y = getattr(a, name), getattr(b, name)
        values[name] = (x or y if name.startswith("auto_stopped") else
                        x if x is None else x + y)
    return PhaseFigures(**values)


@pytest.mark.parametrize("name", MODELS)
def test_the_two_parts_together_give_the_whole_runs_figures(name):
    _rbd, _logs, rows = _runs(name)
    for rd in rows:
        whole = _rd_to_dict(rd)
        generated = float(rd.capacity.flow_generated) if rd.capacity else None
        got = phase_scope.run_figures(_together(rd.phase_split), generated)
        # the engine measures the units from the statistics' start setting,
        # which for a CycleSim is a count of cycles and not a time
        skip = {"units_produced"} if name.startswith("CycleSim") else set()
        # 0 in the report for "no maintenance"; no figure here
        skip |= {"mtbms", "mmts"} if not whole["num_component_pms"] else set()
        for key, value in got.items():
            if key in skip:
                continue
            assert (value is None and whole[key] is None) or value == pytest.approx(
                whole[key], rel=1e-9, abs=1e-7), key


@pytest.mark.parametrize("name", MODELS)
def test_mission_availability_is_the_engines_dependability(name):
    _rbd, _logs, rows = _runs(name)
    for rd in rows:
        got = phase_scope.scoped_report(rd, MISSION)
        assert got.availability == pytest.approx(rd.dependability, abs=1e-9)
        assert got.reliability == rd.reliability


def test_the_split_agrees_with_the_event_logs_attribution():
    rbd, logs, rows = _runs("LadL6Time")
    scopes = attribute_batch(rbd, logs)["scopes"]
    for kind in (MISSION, NON_MISSION):
        parts = [rd.phase_split[kind] for rd in rows]
        system = scopes[kind]["system"]
        assert sum(p.failures for p in parts) == pytest.approx(
            system["outages"]["mean"] * len(rows))
        assert sum(p.red_time for p in parts) == pytest.approx(
            system["red_time"]["mean"] * len(rows), abs=1e-2)


def test_a_model_with_one_kind_of_phase_records_no_split():
    _rbd, _logs, rows = _runs("Phasing1", runs=1)
    assert rows[0].phase_split is None
    assert "phase_split" not in _rd_to_dict(rows[0])
    with pytest.raises(ValueError, match="run it again"):
        phase_scope.scoped_report(rows[0], MISSION)


def test_a_scoped_row_never_carries_a_whole_run_figure():
    _rbd, _logs, rows = _runs("Phasing3", runs=1)
    whole = json.loads(json.dumps(_rd_to_dict(rows[0])))      # as stored
    scoped = phase_scope.scoped_row(whole, NON_MISSION)
    own = set(phase_scope.run_figures(PhaseFigures(delivered=0.0, capacity=0.0)))
    context = {"run_number", "ending_sim_time", "stats_start_time", "has_phases",
               "phase_scope", "mtbde_censored", "mtbm_censored", "mtbmu_censored"}
    for key, value in scoped.items():
        assert value is None or key in own | context, key
    assert scoped["reliability"] is None
    assert phase_scope.scoped_row(whole, MISSION)["reliability"] == whole["reliability"]
    report = phase_scope.scoped_report(rows[0], NON_MISSION)
    for key, value in vars(report).items():
        assert value is None or key in own | context | {
            "capacity", "mtbde_suspected", "mtbm_suspected", "mtbmu_suspected"}, key


def test_parallel_workers_bring_the_split_back(monkeypatch):
    from raptor.core.engine import runner
    monkeypatch.setattr(runner, "_PARALLEL_CHUNKS", 2)
    _rbd, _logs, rows = _runs("Phasing3", runs=4, workers=2)
    for rd in rows:
        whole = phase_scope.run_figures(_together(rd.phase_split))
        assert whole["availability"] == pytest.approx(rd.availability, abs=1e-9)


def _leaves(value, where="") -> dict:
    """Every leaf of nested results by its place."""
    items = (value.items() if isinstance(value, dict)
             else enumerate(value) if isinstance(value, (list, tuple)) else None)
    if items is None:
        return {where: value}
    return {place: leaf for key, item in items
            for place, leaf in _leaves(item, f"{where}/{key}").items()}


def test_the_reduction_in_one_pass_agrees_with_the_fold():
    from raptor.api.insight.attribution import (
        aggregate, attribute_trial, model_hierarchies, model_phases)
    from raptor.api.insight.drivers import compact
    from raptor.api.insight.outage_holder import SystemPaths
    rbd, logs, _rows = _runs("Phasing3", runs=3)
    phases, hierarchies = model_phases(rbd), model_hierarchies(rbd)
    trials = [attribute_trial(log, phases=phases, paths=SystemPaths(rbd))
              for log in logs]
    at_once = aggregate(trials, phases, hierarchies)["scopes"]
    folded = attribute_batch(rbd, logs)["scopes"]
    for kind in (MISSION, NON_MISSION):
        for part in (at_once[kind], folded[kind]):
            for row in part["elements"]:
                # a short list, whose ties the two ways break differently
                row.pop("alongside")
                # differs over all phases too: the fold leaves out a run in
                # which the element was down but started no outage
                row.pop("own_unavailability")
        for key in ("system", "elements", "sequences", "outage_durations",
                    "phases"):
            # the same to rounding: the fold keeps running sums
            one = _leaves(compact(at_once[kind][key], 99))
            two = _leaves(compact(folded[kind][key], 99))
            assert one.keys() == two.keys()
            for place, value in one.items():
                assert two[place] == (
                    pytest.approx(value, rel=1e-4) if isinstance(value, float)
                    else value), (kind, key, place)
        for key, value in at_once[kind]["phase_scope"].items():
            assert folded[kind]["phase_scope"][key] == (
                pytest.approx(value) if isinstance(value, float) else value)


def test_means_follow_the_engines_rules():
    figures = PhaseFigures(green_time=90.0, red_time=10.0)
    row = phase_scope.run_figures(figures)
    assert row["mtbde"] == 90.0 and row["num_system_failures"] == 0
    # ten hours down in an outage that began in the other kind of phase
    assert row["mdt"] is None
    figures = PhaseFigures(green_time=90.0, red_time=10.0, failures=2, outages=2,
                           repairs=3, repair_time=6.0, pms=1, pm_time=2.0)
    row = phase_scope.run_figures(figures)
    assert row["mtbde"] == 45.0 and row["mdt"] == 5.0
    assert row["mmt"] == pytest.approx((3 * 2.0 + 1 * 2.0) / 4)


def test_scope_names():
    assert phase_scope.normalise(None) == "all"
    assert phase_scope.normalise("Non_Mission") == "non-mission"
    with pytest.raises(ValueError, match="all, mission, non-mission"):
        phase_scope.normalise("day")


def test_reword_names_the_scope_once():
    text = "area = share of downtime; system outages started per run"
    once = phase_scope.reword(text, MISSION)
    assert once == ("area = share of mission-phase downtime; "
                    "mission-phase outages started per run")
    assert phase_scope.reword(once, MISSION) == once
    assert phase_scope.reword(text, "all") == text
