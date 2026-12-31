"""Outages that cross a phase change, phases no run reached and a run that
runs out of spares: what the Mission and Non-mission views then say."""
from __future__ import annotations

import json

import pytest

from raptor.api import phase_scope
from raptor.api.insight import charts, drivers, measures
from raptor.api.insight.attribution import attribute_batch
from raptor.api.insight.capacity_attribution import CapacityRun, CapacityTracker
from raptor.api.phase_scope import MISSION, NON_MISSION
from raptor.api.run import _rd_to_dict
from raptor.cli.main import main
from raptor.core.engine.phase_split import PhaseSplit
from raptor.core.engine.system_status import SystemState
from tests.unit.phase_edge_models import ROOT, model, run

DEMO = str(ROOT / "tests/golden/PhasingDemo/input.rbd")


@pytest.fixture(scope="module")
def crossing(tmp_path_factory):
    """One outage, 10 h to 15 h: two hours of it by day, three by night."""
    return run(model(tmp_path_factory.mktemp("crossing"), end=24))


@pytest.fixture(scope="module")
def day_only(tmp_path_factory):
    """Every run ends at 11 h, before the first night."""
    return run(model(tmp_path_factory.mktemp("day"), end=11))


def _attribution(ran, scope):
    return drivers.scoped(attribute_batch(ran.rbd, ran.logs), scope)


# -- a run that ends when the spares run out -------------------------------

@pytest.mark.parametrize("stock", (3, 4, 5))
def test_running_out_of_spares_ends_one_kinds_outage_only(tmp_path, stock):
    """The last outage has no end, so it is not in the mean of its own kind;
    the other kind's count is whole."""
    ran = run(model(tmp_path, end=50, ends_by="FailSim", stock=stock), runs=1)
    split = ran.report[0].phase_split
    assert ran.report[0].out_of_spares
    # outage k starts at 15 k + 10 h and the last one is number `stock`
    last_by_day = (15 * stock + 10) % 24 < 12
    assert split[MISSION].auto_stopped is last_by_day
    assert split[NON_MISSION].auto_stopped is not last_by_day
    for kind in (MISSION, NON_MISSION):
        part = split[kind]
        ended = part.outages - part.auto_stopped
        assert phase_scope.scoped_report(ran.report[0], kind).mdt == \
            pytest.approx(part.red_time / ended)


@pytest.mark.parametrize("given, mission, non_mission", (
    # repairs begin at 10, 25, 40 and 55 h: three by day; the last is by day,
    # and the outage the run ends in (70 h) by night
    ({"stock": 4}, 15 / 2, 5.0),
    # repairs begin at 11, 25 and 39 h, all but the second by night, and the
    # outage the run ends in (53 h) by day
    ({"stock": 3, "fail": 11, "repair": 3, "day": 9, "night": 6}, None, 4.5)))
def test_running_out_of_spares_ends_the_last_repair_where_it_began(
        tmp_path, given, mission, non_mission):
    ran = run(model(tmp_path, end=50, ends_by="FailSim", **given), runs=1)
    row = ran.report[0]
    assert row.out_of_spares
    if mission is not None:
        assert phase_scope.scoped_report(row, MISSION).mmt == pytest.approx(mission)
    assert phase_scope.scoped_report(row, NON_MISSION).mmt == pytest.approx(non_mission)


def test_running_out_of_spares_ends_the_last_maintenance_where_it_began():
    split = PhaseSplit(True)
    state = SystemState()
    split.maintained(4.0, 2.0)
    split.enter(False, state, 10.0)
    split.maintained(14.0, 3.0)
    split.maintained(18.0, 1.0)
    split.stopped_early()
    by_day, by_night = split.figures[MISSION], split.figures[NON_MISSION]
    assert (by_day.auto_stopped_pms, by_night.auto_stopped_pms) == (False, True)
    assert not (by_day.auto_stopped_repairs or by_night.auto_stopped_repairs)
    assert phase_scope.run_figures(by_day)["mmts"] == 2.0
    assert phase_scope.run_figures(by_night)["mmts"] == 4.0    # 4 h over 2 - 1


# -- what starts at the very instant of a change ---------------------------

@pytest.mark.parametrize("given, starts", (
    ({"end": 24, "fail": 12}, (0, 1)),              # at 12 h, as Night begins
    ({"end": 40, "fail": 24, "repair": 6}, (1, 0)),     # at 24 h, as Day begins
    ({"end": 30, "fail": 1e13, "pm": (12, 2)}, None)))     # maintenance
def test_what_starts_at_a_change_belongs_to_the_phase_that_begins(
        tmp_path, given, starts):
    ran = run(model(tmp_path, **given), runs=1)
    row = ran.report[0]
    scopes = attribute_batch(ran.rbd, ran.logs)["scopes"]
    split = row.phase_split
    assert row.red_stat.count > 0
    for kind in (MISSION, NON_MISSION):
        system = scopes[kind]["system"]
        assert split[kind].outages == split[kind].failures \
            == system["outages"]["mean"], kind
        assert split[kind].red_time == pytest.approx(system["red_time"]["mean"])
        assert scopes[kind]["phase_scope"]["carried_share"] == 0.0
    if starts is not None:
        assert (split[MISSION].outages, split[NON_MISSION].outages) == starts
        assert (split[MISSION].component_failures,
                split[NON_MISSION].component_failures) == starts
        assert [len(scopes[kind]["elements"])
                for kind in (MISSION, NON_MISSION)] == list(starts)
    assert sum(split[kind].outages for kind in split) == row.red_stat.count


# -- outages that cross into the other kind --------------------------------

def test_the_share_that_ran_on_is_of_the_outages_whole_length(crossing):
    for found in (_attribution(crossing, MISSION),
                  attribute_batch(crossing.rbd, crossing.logs)["scopes"][MISSION]):
        facts = found["phase_scope"]
        assert facts["ran_on_share"] == pytest.approx(3 / 5)
        assert facts["carried_share"] == 0.0
    night = _attribution(crossing, NON_MISSION)["phase_scope"]
    assert night["carried_share"] == 1.0 and night["ran_on_share"] == 0.0


def test_a_length_cut_at_the_phase_change_is_explained(crossing):
    facts = _attribution(crossing, MISSION)["phase_scope"]
    for about in ("paths", "lengths", "means"):
        note = drivers.carried_note(facts, about)
        assert note.startswith("60 % of the time in the outages that began here "
                               "ran on into a non-mission phase"), about
    for name in ("outage-histogram", "frequency-duration", "outage-anatomy"):
        spec = charts.chart_named(
            name, attribution=attribute_batch(crossing.rbd, crossing.logs),
            phase_scope=MISSION)
        assert "ran on into a non-mission phase" in spec.caption, name


def test_no_outage_started_is_not_never_down(crossing):
    found = _attribution(crossing, NON_MISSION)
    assert found["system"]["red_time"]["mean"] == pytest.approx(3.0)
    text = charts.nothing_down(found)
    assert text == ("No outage started in the non-mission phases in 2 runs: the "
                    "downtime there is in outages that began in a mission phase.")
    assert "never went down" in charts.nothing_down(
        {"runs": 2, "phase_scope": {"scope": MISSION},
         "system": {"red_time": {"mean": 0.0}, "span": {"mean": 5.0}}})


# -- phases no run reached --------------------------------------------------

def test_phases_no_run_reached_are_named_as_such(day_only):
    night = _attribution(day_only, NON_MISSION)
    assert drivers.not_reached(night)
    assert not drivers.not_reached(_attribution(day_only, MISSION))
    assert drivers.caption(night).startswith("No run reached the non-mission phases.")
    assert charts.nothing_down(night) == (
        "No run reached the non-mission phases, so there is nothing to show.")


# -- a share that is not the whole -----------------------------------------

def test_nearly_all_is_not_shown_as_all():
    assert phase_scope.part_text(1.0) == "100 %"
    assert phase_scope.part_text(0.99999) == "> 99.9 %"
    assert phase_scope.part_text(0.598) == "59.8 %"


# -- caveats on the lost capacity -------------------------------------------

def test_a_capacity_caveat_stays_with_the_phases_it_is_about():
    tracker = CapacityTracker(CapacityRun(
        flow_points=[(0.0, 10.0)], generated=10.0, rule="proportional",
        standalone={}, notes=["of every phase"]))
    tracker.enter_scope(MISSION)
    tracker._note("by day")
    tracker.enter_scope(NON_MISSION)
    tracker._note("by night")
    assert tracker.out.notes == ["of every phase", "by day", "by night"]
    assert tracker.scopes[MISSION].notes == ["of every phase", "by day"]
    assert tracker.scopes[NON_MISSION].notes == ["of every phase", "by night"]


def _lost_to_no_element() -> dict:
    lost = {"key": ["system", "0"], "name": "(no single element)",
            "share": {"mean": 1.0, "sem": 0.0}, "energy": {"mean": 5.0}}
    return {"runs": 2, "elements": [], "system": {"red_time": {"mean": 0.0}},
            "capacity": {"lost_energy": {"mean": 5.0}, "elements": [lost]}}


def test_capacity_lost_to_no_element_is_not_no_capacity_lost():
    spec = charts.capacity_vs_downtime(_lost_to_no_element())
    assert spec.caption.startswith("No single element is behind the lost capacity")
    assert "No capacity was lost" not in spec.caption


def test_a_chart_without_a_subtitle_gets_the_bare_scope_note():
    spec = charts.ChartSpec("bar", "Lost capacity", "", "", "", caption="None.")
    noted = charts.with_scope_note(spec, {"scope": MISSION}, "lost-capacity-pareto")
    assert noted.subtitle == noted.subtitle.strip()
    assert "mission phases only" in noted.subtitle.lower()


# -- targets and baselines --------------------------------------------------

def test_a_target_is_not_judged_over_some_phases(crossing):
    given = {"attribution": attribute_batch(crossing.rbd, crossing.logs),
             "per_run": [_rd_to_dict(rd) for rd in crossing.report],
             "target": 0.95}
    for name in ("trial-outcome", "ecdf", "convergence", "availability-ladder",
                 "downtime-waterfall"):
        with_target = charts.chart_named(name, phase_scope=MISSION, **given)
        without = charts.chart_named(name, phase_scope=MISSION,
                                     **{**given, "target": None})
        assert with_target.to_dict() == without.to_dict(), name
        assert charts.chart_named(name, **given).to_dict() != charts.chart_named(
            name, **{**given, "target": None}).to_dict(), name


def test_the_waterfall_ends_without_the_runs_rows(crossing):
    found = attribute_batch(crossing.rbd, crossing.logs)
    spec = charts.chart_named("downtime-waterfall", attribution=found,
                              phase_scope=MISSION)
    rows = [_rd_to_dict(rd) for rd in crossing.report]
    whole = charts.chart_named("downtime-waterfall", attribution=found,
                               per_run=rows, phase_scope=MISSION)
    assert spec.marks == whole.marks and spec.series[-1] == whole.series[-1]
    assert "pass the run" not in spec.caption


def test_a_scorecard_is_compared_over_the_same_phases():
    from raptor.core.fileio.rbd import load_rbd
    ran = run(load_rbd(DEMO), runs=4)
    found = attribute_batch(ran.rbd, ran.logs)
    for scope in (MISSION, NON_MISSION):
        spec = charts.chart_named("hierarchy-scorecard", attribution=found,
                                  baseline=found, phase_scope=scope)
        assert spec.series and all(
            row["baseline"]["delta"] == 0 for row in spec.series)
        with pytest.raises(ValueError, match="whole attribution"):
            charts.chart_named("hierarchy-scorecard", attribution=found,
                               baseline=found["hierarchies"], phase_scope=scope)


# -- the command line -------------------------------------------------------

def test_explain_compares_and_labels_by_phase(capsys, tmp_path):
    base = ["--no-config", "explain", DEMO, "-n", "3", "--seed", "4",
            "--workspace", str(tmp_path / "w"), "--scope", MISSION]
    assert main([*base, "--story"]) == 0
    out = capsys.readouterr()
    assert out.out.startswith("The Story, over all phases:\n")
    run_id = out.err.split("run id: ")[1].split()[0]
    assert main([*base, "--story", "-f", "json", "--chart", "hierarchy-scorecard",
                 "--compare-to", run_id]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["story"]["phase_scope"] == {"scope": "all"}
    assert isinstance(doc["story"]["phases"], list)      # its own table
    assert doc["phase_scope"]["scope"] == MISSION
    # the same seed, so the same runs: nothing changed in any phase
    assert [row["baseline"]["delta"] for row in doc["chart"]["series"]] == [0, 0]


def test_explain_over_all_phases_carries_no_label(capsys):
    assert main(["--no-config", "explain", DEMO, "-n", "2", "--story"]) == 0
    assert "over all phases" not in capsys.readouterr().out


# -- the explainer ----------------------------------------------------------

def test_a_measure_is_defined_over_the_phases_shown():
    whole = measures.explainer_text("availability")
    scoped = measures.explainer_text("availability", scope=MISSION)
    assert "simulated time" in whole
    assert "simulated time" not in scoped
    assert "time in the mission phases" in scoped
