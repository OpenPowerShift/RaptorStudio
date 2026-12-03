"""User-testing round on the chart analysis layer (graphics report C4, C5,
C8, C11, C12, C13 and two minor observations)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from raptor.api.insight import charts, drivers
from raptor.api.insight import hierarchy as hier
from raptor.api.insight.attribution import attribute_logs
from raptor.api.insight.axes import pct_sig, pct_sigs
from tests.unit.insight.test_attribution import _phased_log, _two_block_log


# ---- C12: one precision rule ------------------------------------------------

def test_a_share_beside_its_interval_gets_the_decimals_the_interval_supports():
    assert pct_sig(0.997991, half_width=0.00032) == "99.80 %"


def test_values_printed_together_are_told_apart_and_share_decimals():
    # annual-fan printed "99.7 %, 99.7 %, 99.7 %"
    assert pct_sigs([0.99712, 0.99668, 0.99731]) == ["99.71 %", "99.67 %", "99.73 %"]
    # ensemble ribbon printed "best 100 % up, worst 99 % up"
    assert pct_sigs([1.0, 0.9904]) == ["100.0 %", "99.0 %"]
    assert pct_sigs([0.5, 0.5]) == ["50.0 %", "50.0 %"]       # equal stays equal
    assert pct_sig(1e-7) == "< 0.01 %"


def test_convergence_caption_matches_its_interval():
    rows = [{"availability": 0.9975 + 0.0005 * ((i % 5) - 2) / 2} for i in range(200)]
    caption = charts.convergence(rows).caption
    mean_text = caption.split(" is ")[1].split(" ±")[0]
    half = caption.split("± ")[1].split(" points")[0]
    assert len(mean_text.split(".")[1].split(" ")[0]) == len(half.split(".")[1])


def test_ladder_caption_has_one_precision():
    ladder = {"inherent": {"value": 0.99735}, "achieved": {"value": 0.996085},
              "operational": {"value": 0.996085}}
    caption = charts.availability_ladder(ladder).caption
    assert "Inherent (repair only) 99.7 %; Achieved (+ planned maintenance) 99.6 %" in caption


# ---- C4: a mission-only view ------------------------------------------------

PHASES = [{"name": "Launch", "mission": True}, {"name": "Cruise", "mission": False}]


def _mission_attribution():
    # Launch 0..10 (mission), Cruise 10..30 (not): Pump down 5..15 (5 h in
    # each phase), Valve 20..22 (all in Cruise)
    return attribute_logs([_phased_log(), _phased_log()], phases=PHASES)


def test_mission_scope_counts_mission_phase_time_only():
    attribution = _mission_attribution()
    mission = attribution["mission"]
    assert mission["excluded"] == ["Cruise"]
    assert mission["excluded_share"] == pytest.approx(7 / 12)
    assert mission["availability"] == pytest.approx(0.5)
    rows = {row["name"]: row for row in mission["elements"]}
    assert set(rows) == {"Pump"}                   # Valve was down in Cruise only
    assert rows["Pump"]["dtci"]["mean"] == pytest.approx(1.0)
    assert rows["Pump"]["red_time"]["mean"] == pytest.approx(5.0)
    assert rows["Pump"]["outages"]["mean"] == pytest.approx(1.0)
    assert mission["system"]["red_time"]["mean"] == pytest.approx(5.0)


def test_a_model_with_every_phase_in_the_mission_has_no_mission_view():
    both = [{"name": "Launch", "mission": True}, {"name": "Cruise", "mission": True}]
    attribution = attribute_logs([_phased_log()], phases=both)
    assert "mission" not in attribution
    with pytest.raises(ValueError, match="non-mission phase"):
        drivers.scoped(attribution, "mission")


def test_mission_scope_on_the_driver_charts_states_what_it_leaves_out():
    attribution = _mission_attribution()
    spec = charts.chart_named("downtime-pareto", attribution=attribution,
                              phase_scope="mission")
    assert [row["name"] for row in spec.series] == ["Pump"]
    assert "of mission-phase downtime" in spec.caption
    assert ("Mission phases only: excludes Cruise, a non-mission phase holding "
            "58.3 % of all downtime.") in spec.caption
    waterfall = charts.chart_named("downtime-waterfall", attribution=attribution,
                                   per_run=[], phase_scope="mission")
    assert waterfall.marks[0]["value"] == pytest.approx(0.5)   # mission availability
    # the default is unchanged
    whole = charts.chart_named("downtime-pareto", attribution=attribution)
    assert {row["name"] for row in whole.series} == {"Pump", "Valve"}
    assert "Mission phases only" not in whole.caption


def test_charts_without_a_per_phase_split_refuse_the_mission_scope():
    with pytest.raises(ValueError, match="only available for"):
        charts.chart_named("outage-anatomy", attribution=_mission_attribution(),
                           phase_scope="mission")


def test_drivers_caption_in_mission_scope():
    scoped = drivers.scoped(_mission_attribution(), "mission")
    text = drivers.caption(scoped)
    assert "of mission-phase downtime" in text and "excludes Cruise" in text
    assert "non-mission phase (" not in text


# ---- C11: each caption names its denominator -------------------------------

def test_shares_name_their_denominator():
    attribution = attribute_logs([_two_block_log(), _two_block_log()])
    assert "(83.3 % of system downtime)" in charts.downtime_pareto(attribution).caption
    anatomy = charts.outage_anatomy(attribution).caption
    assert anatomy == ("The commonest start is Pump, hands-on repair: outages "
                       "that began this way hold 83.3 % of system downtime.")


def test_drivers_caption_names_the_leads_own_downtime():
    attribution = attribute_logs([_two_block_log()])
    lead = attribution["elements"][0]
    lead["causes"], lead["main_cause"] = {"repair": 0.66, "wait_spare": 0.34}, "repair"
    assert "(66 % of its own downtime)" in drivers.caption(attribution)


# ---- C5: why the top driver was still down ---------------------------------

def test_the_still_down_reason_follows_the_top_driver():
    from raptor.api.advisor.rules_run.drivers import still_down_reason
    ctx = SimpleNamespace(block_by_id={1: {"sparing_type": "Pooled",
                                           "spare_pool": "PumpSpares"}})
    row = {"kind": "block", "id": 1}
    reason = still_down_reason(ctx, row)
    assert reason.startswith("Its spare pool PumpSpares ran out")
    attribution = attribute_logs([_two_block_log()])
    lead = attribution["elements"][0]
    lead["causes"], lead["main_cause"] = {"done": 1.0}, "done"
    text = drivers.caption(attribution, reason)
    assert ("All of Pump's downtime is time still down when the run ended. "
            "Its spare pool PumpSpares ran out") in text


# ---- C8: one rule for the remainder ----------------------------------------

def _hier_attribution():
    # only Valve (2 of 12 h) is inside a hierarchy: 5/6 is the remainder
    hierarchies = {"names": {10: "Outer"}, "parent": {10: 0},
                   "of": {("block", 2): 10}}
    return attribute_logs([_two_block_log(), _two_block_log()],
                          hierarchies=hierarchies, with_outages=True)


REMAINDER = "83.3 % of system downtime is not inside a hierarchy."


@pytest.mark.parametrize("name", ["hierarchy-scorecard", "hierarchy-pareto",
                                  "hierarchy-anatomy", "hierarchy-heatmap"])
def test_every_hierarchy_chart_states_the_remainder_and_never_ranks_it(name):
    spec = charts.chart_named(name, attribution=_hier_attribution())
    assert REMAINDER in spec.caption
    assert spec.provenance["remainder"]["name"] == hier.REMAINDER
    assert spec.provenance["remainder"]["share"] == pytest.approx(5 / 6)
    assert "(no hierarchy)" not in spec.caption
    assert not spec.caption.startswith(hier.REMAINDER)


def test_anatomy_draws_the_remainder_but_names_a_hierarchy_as_leader():
    spec = charts.chart_named("hierarchy-anatomy", attribution=_hier_attribution())
    assert spec.caption.startswith("Outer starts the largest share (16.7 % of system downtime).")
    assert any(row.get("remainder") and row["label"] == hier.REMAINDER
               for row in spec.series)


def test_heatmap_draws_the_remainder_as_its_last_row():
    spec = charts.chart_named("hierarchy-heatmap", attribution=_hier_attribution())
    assert [row["name"] for row in spec.series] == ["Outer", hier.REMAINDER]
    assert spec.series[-1]["cells"] == {"repair": pytest.approx(1.0)}


def test_ribbon_counts_only_the_named_hierarchies():
    spec = charts.chart_named("hierarchy-ribbon", attribution=_hier_attribution())
    # "3 hierarchies" and "the unassigned row" counted the remainder as one
    assert spec.scope["name"] == "1 hierarchy"
    assert "unassigned" not in spec.caption
    assert "of this run's downtime is not inside a hierarchy." in spec.caption
    assert spec.series[-1]["remainder"] is True
    assert spec.provenance["remainder"]["name"] == hier.REMAINDER


# ---- C13: heatmaps carry a colour key --------------------------------------

def test_heatmaps_carry_a_colour_scale_and_the_svg_draws_it():
    from raptor.render.charts_svg import render
    spec = charts.chart_named("hierarchy-heatmap", attribution=_hier_attribution())
    scale = spec.provenance["colour_scale"]
    assert scale["low"] == 0.0 and scale["high"] == pytest.approx(1.0)
    import html
    assert html.escape("share of the row's downtime") in render(spec)
    phased = charts.phase_cause_heatmap(_mission_attribution())
    assert phased.provenance["colour_scale"]["label"] == "share of the row's downtime"


# ---- minor observations ----------------------------------------------------

def test_annual_dots_counts_one_thing_per_sentence():
    one_each = {"pooled": {"n": 4, "dots": [1.0, 1.0, 1.0, 0.99]}}
    assert charts.annual_dots(one_each).caption == (
        "4 run-years; no target was set. 3 of the 4 run-years are at 100 %.")
    sliced = {"pooled": {"n": 100, "dots": [1.0] * 20}}
    assert charts.annual_dots(sliced).caption == (
        "100 run-years; no target was set. 100 % of the run-years are at 100 %.")
