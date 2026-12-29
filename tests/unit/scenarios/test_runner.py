"""What-if scenarios: paired comparisons, null changes and the base model."""
from __future__ import annotations

from raptor.api import build
from raptor.api.run import model_hash
from raptor.api.scenarios import Scenario, compare
from raptor.api.workspace import Workspace
from raptor.core.fileio.rbds import save_rbds


def _workspace(tmp_path):
    spec = {
        "blocks": [{"name": "Pump", "fail_dist": "Fixed",
                    "fail_params": [20, 0, 0], "repair_dist": "Fixed",
                    "repair_params": [2, 0, 0]}],
        "nodes": [{"name": "Start", "type": 1}, {"name": "End", "type": 3}],
        "links": [{"from": "Start", "to": "Pump"},
                  {"from": "Pump", "to": "End"}],
        "experiment": {"trials": 10, "termination_type": "TimeSim",
                       "term_condition": 200.0},
    }
    rbd = build.build_from_spec(spec)
    path = tmp_path / "m.rbds"
    save_rbds(rbd, str(path))
    ws = Workspace(tmp_path / "ws")
    return ws, ws.open_model(path)["model_id"]


def test_a_slower_repair_is_worse_and_paired(tmp_path):
    ws, mid = _workspace(tmp_path)
    before = model_hash(ws.get(mid).rbd)
    comparison = compare(
        ws, mid, [Scenario("Slow repair",
                           ("block:Pump.repair_params=8,0,0",))],
        trials=10, seed=3)
    row = comparison.rows[0]
    availability = row["metrics"]["availability"]
    assert row["error"] is None and availability["paired"] is True
    assert availability["delta"]["mean"] < 0
    assert availability["p_better"] < 0.5
    assert comparison.variance_reduction["availability"] is not None
    assert model_hash(ws.get(mid).rbd) == before


def test_a_null_change_differs_by_exactly_zero(tmp_path):
    ws, mid = _workspace(tmp_path)
    comparison = compare(ws, mid, [Scenario("Same model")], trials=5, seed=2)
    delta = comparison.rows[0]["metrics"]["availability"]["delta"]
    assert delta["mean"] == 0 and delta["sem"] == 0
    assert comparison.rows[0]["metrics"]["availability"]["p_better"] == 0.5


def test_a_bad_change_is_reported_and_the_rest_still_run(tmp_path):
    ws, mid = _workspace(tmp_path)
    comparison = compare(
        ws, mid, [Scenario("Bad", ("no_such:path=1",)),
                  Scenario("Good", ("block:Pump.repair_params=1,0,0",))],
        trials=3, seed=1)
    assert comparison.rows[0]["error"]
    assert comparison.rows[1]["error"] is None


def test_requirements_are_checked_for_base_and_each_scenario(tmp_path):
    ws, mid = _workspace(tmp_path)
    comparison = compare(
        ws, mid, [Scenario("Same")], trials=3, seed=1,
        requirements=[{"metric": "system.ao", "op": ">=", "value": 0.0,
                       "label": "Any availability"}])
    assert comparison.requirements[0]["base"] == "met"
    assert comparison.requirements[0]["scenarios"]["Same"] == "met"


def test_the_variance_cut_names_every_metric_it_reports():
    """#523: one availability number was read as the reliability cut too."""
    from raptor.api.scenarios.runner import Comparison, comparison_lines
    comparison = Comparison(
        trials=10, seed=1, base={}, rows=[{
            "name": "S", "changes": (),
            "metrics": {
                "availability": {
                    "value": {"mean": 0.9},
                    "delta": {"mean": 0.01, "sem": 0.001}},
                "reliability": {
                    "value": {"mean": 0.8},
                    "delta": {"mean": -0.02, "sem": 0.002}},
            }}], variance_reduction={"availability": 0.972,
                                     "reliability": 0.94})
    text = "\n".join(comparison_lines(comparison))
    assert "97.2 % (availability)" in text
    assert "94 % (reliability)" in text
    one = Comparison(
        trials=10, seed=1, base={}, rows=[{
            "name": "S", "changes": (),
            "metrics": {"availability": {
                "value": {"mean": 0.9},
                "delta": {"mean": 0.01, "sem": 0.001}}}}],
        variance_reduction={"availability": 0.972})
    assert ("Pairing cut the variance by 97.2 % (availability)."
            in "\n".join(comparison_lines(one)))


def test_the_caption_says_when_several_scenarios_were_tried(tmp_path):
    ws, mid = _workspace(tmp_path)
    comparison = compare(
        ws, mid, [Scenario("One"), Scenario("Two")], trials=3, seed=1)
    # two scenarios with no change are identical to Base in every trial
    assert "One and Two had no effect" in comparison.caption
    assert comparison.to_dict()["trials"] == 3


def test_a_fall_in_time_down_is_counted_as_better():
    from raptor.api.scenarios.runner import _paired
    base = [10.0, 12.0, 11.0, 9.0]
    shorter = [8.0, 10.5, 9.0, 8.0]
    _stat, p_up = _paired(base, shorter)
    _stat, p_better = _paired(base, shorter, lower_better=True)
    assert p_up < 0.05 and p_better > 0.95


def test_the_caption_follows_the_direction_of_the_change():
    from raptor.api.scenarios.runner import _caption

    def row(name, delta):
        return {"name": name, "metrics": {"availability": {"delta": {"mean": delta}}}}
    assert "does not change" in _caption([row("S", 0.0)])
    assert "largest gain" in _caption([row("S", 0.01), row("T", -0.01)])
    text = _caption([row("S", -0.02), row("T", -0.01)])
    assert text.startswith("No scenario improves") and "T" in text


def test_p_better_uses_students_t_at_small_counts():
    from raptor.api.scenarios.runner import _paired
    base = [0.0, 0.0, 0.0]
    other = [1.0, 2.0, 3.0]            # mean 2, sem 0.577, t = 3.46 on 2 df
    _stat, p = _paired(base, other)
    assert abs(p - 0.9629) < 1e-3     # the normal said 0.9997


def test_the_caption_says_why_nothing_ran():
    from raptor.api.scenarios.runner import _caption
    text = _caption([{"name": "Bad", "error": "no element named Pmp"}])
    assert text.startswith("No scenario ran: 1 could not be applied or run")
    assert "Pmp" in text
    assert _caption([]).startswith("No scenario to compare")


def test_a_capacity_model_is_judged_on_its_delivered_capacity_fraction():
    """A faster crew response barely moves availability on a wind farm (the
    farm rarely stops) but gives back 37 SE of delivered capacity: the
    caption called it noise, as it read availability alone."""
    from raptor.api.scenarios.runner import _caption, lead_metric
    assert lead_metric({"availability": {"mean": 0.995},
                        "capacity_weighted_availability": {"mean": None}}) == "availability"
    assert lead_metric({"availability": {"mean": 0.995},
                        "capacity_weighted_availability": {"mean": 0.973}}) == \
        "capacity_weighted_availability"
    row = {"name": "Call-out", "metrics": {
        "availability": {"delta": {"mean": 0.00001, "sem": 0.00007}},
        "capacity_weighted_availability": {"delta": {"mean": 0.00451, "sem": 0.000123}}}}
    assert "noise" in _caption([row])
    text = _caption([row], "capacity_weighted_availability")
    assert text.startswith("Call-out raises delivered capacity fraction by")


# ---- the measure a comparison is judged on (#801) ------------------------------

def _entry(name, **deltas):
    """A comparison row: metric=(mean change, its standard error)."""
    return {"name": name, "metrics": {
        key: {"delta": {"mean": mean, "sem": sem}} for key, (mean, sem) in deltas.items()}}


def test_a_model_with_missions_leads_with_reliability():
    from raptor.api.scenarios.runner import counts_missions, lead_metric
    base = {"availability": {"mean": 0.98}, "reliability": {"mean": 0.7},
            "capacity_weighted_availability": {"mean": None}}
    assert lead_metric(base) == "availability"
    assert lead_metric(base, missions=True) == "reliability"
    # delivered capacity first, as in the Story
    assert lead_metric({**base, "capacity_weighted_availability": {"mean": 0.9}},
                       missions=True) == "capacity_weighted_availability"
    plain = build.build_from_spec(build.series(1))
    assert not counts_missions(plain)
    for flag, phased in ((1, True), (0, False)):
        spec = {**build.series(1), "phases": [
            {"name": "P", "dist": 19, "params": (1.0, 0.0, 0.0), "mission": flag}]}
        assert counts_missions(build.build_from_spec(spec)) is phased


def test_the_caption_claims_nothing_that_is_not_clear_of_the_noise():
    from raptor.api.scenarios.runner import _caption
    good = _entry("Sure", availability=(0.003, 0.0005))
    loud = _entry("Loud", availability=(0.005, 0.004))
    bad = _entry("Worse", availability=(-0.01, 0.001))
    text = _caption([good, loud, bad])
    # the larger mean is not the winner while its own error covers zero
    assert text.startswith("Sure gives the largest gain in availability that is "
                           "clear of the noise: +0.300 ± 0.10 points.")
    assert "Loud measured more, +0.500 ± 0.80 points, but more trials" in text
    # nothing clear, whatever the sign
    weak = _entry("S", availability=(-0.001, 0.001))
    assert "No scenario's change in availability is clear" in _caption([weak, weak])
    # a clear loss beside an unclear gain is not "no change is clear"
    assert _caption([loud, bad]).startswith(
        "No scenario improves availability by more than the run-to-run noise; the best, Loud")
    assert "the least harmful, Worse, changes it by -1.00 ± 0.20 points" in _caption([bad, bad])


def test_one_scenario_is_not_spoken_of_as_several():
    """#717/#818: "No scenario improves ...; the least harmful, X" of the
    only scenario there was."""
    from raptor.api.scenarios.runner import _caption
    assert _caption([_entry("X", availability=(-0.01, 0.001))]) == (
        "X lowers availability by 1.00 ± 0.20 points: more than the run-to-run noise.")
    assert _caption([_entry("X", availability=(0.01, 0.001))]).startswith("X raises")
    # no direction is claimed inside the noise
    assert _caption([_entry("X", availability=(-0.001, 0.001))]) == (
        "The change in availability with X, -0.100 ± 0.20 points, is within "
        "the run-to-run noise.")


def test_two_gains_the_trials_cannot_separate_are_not_ranked():
    from raptor.api.scenarios.runner import _caption
    a = _entry("A", availability=(0.0050, 0.0005))
    assert "B is not clearly behind it" in _caption([a, _entry("B", availability=(0.0045, 0.0005))])
    assert "behind it" not in _caption([a, _entry("B", availability=(0.0010, 0.0002))])


def test_a_small_trial_count_needs_the_t_test_too():
    from raptor.api.scenarios.runner import _caption
    row = _entry("S", availability=(0.01, 0.004))      # 2.5 SE, but on 3 trials
    row["metrics"]["availability"]["p_better"] = 0.935
    assert "within the run-to-run noise" in _caption([row])


def test_a_cut_in_time_down_is_the_gain_and_is_not_in_points():
    from raptor.api.scenarios.runner import _caption
    rows = [_entry("Fast", mdt=(-2.0, 0.1)), _entry("Slow", mdt=(3.0, 0.1))]
    assert _caption(rows, "mdt").startswith(
        "Fast gives the largest cut in time down per outage: -2.00 ± 0.20.")


def test_a_measure_some_trials_lack_is_still_paired():
    """Dropping the trials with no outage shifted the others against each
    other; treating the two as independent gave an error far too wide."""
    import random

    import pytest

    from raptor.api.scenarios.runner import _compared, trial_values
    draw = random.Random(4)
    base, other = [], []
    for _ in range(300):
        shared, missing = draw.gauss(20, 6), draw.random()
        base.append({"mdt": shared if missing > 0.3 else None})
        other.append({"mdt": shared + draw.gauss(1, 0.5) if missing > 0.25 else None})
    stat, chance, paired = _compared(base, other, "mdt")

    def mean(rows):
        found = [r["mdt"] for r in rows if r["mdt"] is not None]
        return sum(found) / len(found)
    assert paired and stat["mean"] == pytest.approx(mean(other) - mean(base))
    assert sum(trial_values(base, "mdt")) / 300 == pytest.approx(mean(base))
    # resampling whole trials, which assumes nothing about the pairing
    boot = []
    for _ in range(1500):
        picked = [draw.randrange(300) for _ in range(300)]
        boot.append(mean([other[i] for i in picked]) - mean([base[i] for i in picked]))
    middle = sum(boot) / len(boot)
    spread = (sum((b - middle) ** 2 for b in boot) / (len(boot) - 1)) ** 0.5
    assert stat["sem"] == pytest.approx(spread, rel=0.12)
    assert stat["sem"] < 0.25            # two independent samples: about 0.58
    assert chance < 0.01                 # longer outages are worse
    stat, _chance, paired = _compared(base, [
        {"mdt": r["mdt"] and r["mdt"] - 1} for r in base], "mdt")
    assert paired and stat["mean"] == pytest.approx(-1)
    assert _compared(base, [{"mdt": None}] * 300, "mdt") == (
        {"mean": None, "sem": None, "n": 0}, None, False)


def test_a_rounding_residue_is_no_change():
    """Moving an event by an hour left 1.9e-16 points: "92 % better"."""
    from raptor.api.scenarios.runner import _paired, _unchanged
    base = [0.98 + i * 1e-4 for i in range(20)]
    other = [v * (1 + 2e-16 * (i % 3)) for i, v in enumerate(base)]
    assert other != base
    stat, chance = _paired(base, other)
    assert stat["mean"] == 0 and stat["sem"] == 0 and chance == 0.5
    assert _unchanged([{"x": v} for v in base], [{"x": v} for v in other], "x")
    assert not _unchanged([{"x": 1.0}], [{"x": 1.0 + 1e-9}], "x")


def test_trials_that_pass_or_fail_need_the_exact_test():
    """4 trials of 3,000 that changed, all for the better, are 2 standard
    errors; luck does that, one way or the other, one time in eight."""
    from raptor.api.scenarios.runner import _paired, real_change

    def judged(better, worse=0, n=3000):
        base = [0.0] * better + [1.0] * (n - better)
        other = [1.0] * (n - worse) + [0.0] * worse
        stat, chance = _paired(base, other)
        assert stat["mean"] >= 2 * stat["sem"] or worse
        return real_change(stat["mean"], stat["sem"], chance), chance
    assert judged(4) == (0, 1 - 1 / 16)
    assert judged(5)[0] == 0             # 6.25 % two-sided
    assert judged(6)[0] == 1             # 3.1 %
    assert judged(20, 20) == (0, 0.5)
    # the same counts the other way are a loss
    stat, chance = _paired([1.0] * 100, [0.0] * 6 + [1.0] * 94)
    assert real_change(stat["mean"], stat["sem"], chance) == -1


def test_a_timed_model_of_events_only_counts_missions():
    from pathlib import Path

    from raptor.api.scenarios.runner import counts_missions
    from raptor.core.fileio.rbds import load_rbds
    models = Path(__file__).parents[3] / "new_docs/models"
    assert counts_missions(load_rbds(str(models / "Hospital5Demand.rbds")))
    assert not counts_missions(load_rbds(str(models / "Hospital4.rbds")))


def test_the_text_gives_two_standard_errors_and_says_so():
    from raptor.api.scenarios.runner import Comparison, _caption, caption_for, comparison_lines
    row = {**_entry("S", availability=(0.01, 0.001), reliability=(0.02, 0.05)), "changes": ()}
    for metric in row["metrics"].values():
        metric["value"] = {"mean": 0.9}
    comparison = Comparison(trials=100, seed=1, base={}, rows=[row],
                            caption=_caption([row], "reliability"), metric="reliability")
    text = "\n".join(comparison_lines(comparison))
    assert "± is 2 standard errors" in text
    assert "+1.00 pts ± 0.200" in text and "+2.00 pts ± 10.0" in text
    # the measure judged on comes first, and the sentence is about it
    assert text.index("Reliability") < text.index("Availability")
    assert "The change in reliability with S" in text and "within the run-to-run" in text
    judged = "\n".join(comparison_lines(comparison, "availability"))
    assert judged.index("Availability") < judged.index("Reliability")
    assert caption_for(comparison, "availability") in judged
    assert "S raises availability by" in judged


def test_a_phased_model_is_compared_on_reliability(tmp_path):
    ws, _mid = _workspace(tmp_path)
    spec = {**build.series(1), "phases": [
        {"name": "Ground", "dist": 19, "params": (5.0, 0.0, 0.0), "mission": 0},
        {"name": "Flight", "dist": 19, "params": (20.0, 0.0, 0.0), "mission": 1}]}
    spec["blocks"][0].update(fail_dist="Exponential", fail_params=[60, 0, 0],
                             repair_dist="Fixed", repair_params=[4, 0, 0])
    spec["experiment"] = {"trials": 30, "termination_type": "TimeSim", "term_condition": 500.0}
    mid = ws.register_model(build.build_from_spec(spec), name="phased")["model_id"]
    comparison = compare(ws, mid, [Scenario("Good", ("block:Block1.fail_params=600,0,0",))],
                         trials=30, seed=3)
    assert comparison.metric == "reliability"
    assert "Good raises reliability by" in comparison.caption
    from raptor.api.insight.change_story import read_changes
    assert [c.field for c in read_changes(ws, comparison)] == ["reliability"]


def test_the_text_lines_up_and_has_no_e_notation():
    """#721: the longest label pushed its value out of line, and a cost of
    20 million read 1.99975e+07 ± 7.95e+04."""
    from raptor.api.scenarios.runner import TEXT_METRICS, _metric_line
    lines = [_metric_line({"value": {"mean": 0.5}, "delta": {"mean": 0.1, "sem": 0.01}},
                          label, True) for _key, label, _fraction in TEXT_METRICS]
    assert len({line.index("%") for line in lines}) == 1
    cost = _metric_line({"value": {"mean": 19997500.0},
                         "delta": {"mean": -312218.2, "sem": 39750.0}}, "Grand total", False)
    assert "19,997,500" in cost and "-312,218 ± 79,500" in cost and "e+" not in cost


def test_recommend_text_groups_the_runs_and_rounds_money_one_way():
    from raptor.api.scenarios.recommend import Recommendations, amount_words, text_lines
    text = text_lines(Recommendations(trials=1000, seed=None, base={}, rows=[]))[0]
    assert "1,000 paired runs" in text
    assert [amount_words(v) for v in (-27577.6, 1200.0, 12.5, 0.0)] == [
        "-27,578", "1,200", "12.50", "0"]


def test_the_variance_cut_is_given_for_each_scenario():
    """#717: the first scenario's 8 % was printed as if for all of them."""
    from raptor.api.scenarios.runner import Comparison, variance_cut_line
    rows = [{"name": name, "metrics": {}, "variance_reduction": {"availability": cut}}
            for name, cut in (("Third crew", 0.0805), ("Call-out", 0.0176))]
    line = variance_cut_line(Comparison(trials=9, seed=1, base={}, rows=rows), ["availability"])
    assert "8.05 % (Third crew)" in line and "1.76 % (Call-out)" in line
