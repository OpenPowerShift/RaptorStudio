"""A caption names one item as "the largest" only when the payload's own
numbers justify it (C1): the lead is at least 2 combined standard errors
and the two values differ at the printed precision.  Otherwise it says the
leaders are indistinguishable, and every name it gives is drawn."""
from __future__ import annotations

import math
import random

import pytest

from raptor.api.insight import charts
from raptor.api.insight.axes import pct
from raptor.api.insight.leaders import LEAD_SE, clear_of_noise, tied_with_top

NAMES = ("Chlorine", "Filter", "Intake", "Pump3", "Pump2", "Pump1", "Valve")


def _elements(values, sems=None):
    sems = sems or [None] * len(values)
    return [{"name": name, "kind": "block", "id": i + 1,
             "dtci": {"mean": value, "sem": sem},
             "deci": {"mean": 1.0}, "red_time": {"mean": 10 * value},
             "causes": {"repair": 1.0}}
            for i, (name, value, sem) in enumerate(zip(NAMES, values, sems))]


def _downtime(values, sems=None):
    return charts.downtime_pareto({"runs": 200, "elements": _elements(values, sems)})


def _capacity(values, sems):
    rows = [{"name": name, "share": {"mean": value, "sem": sem},
             "lost_energy": {"mean": 1.0}}
            for name, value, sem in zip(NAMES, values, sems)]
    return charts.lost_capacity_pareto({
        "runs": 300, "elements": _elements([0.1] * len(values)),
        "capacity": {"elements": rows, "rule": "exclusive"}})


def _cost(totals, sems=None):
    sems = sems or [None] * len(totals)
    return charts.cost_pareto([{"name": name, "total": total, "total_sem": sem}
                               for name, total, sem in zip(NAMES, totals, sems)])


def _hierarchy_rows(values, sems):
    return [{"kind": "hier", "id": 10 * (i + 1), "name": name, "path": [name],
             "depth": 1, "parent": 0, "members": [], "member_count": 2,
             "starter_count": 1, "elements": 1,
             "dtci": {"mean": value, "sem": sem}, "red_time": {"mean": value},
             "causes": {"repair": 1.0}, "main_cause": "repair",
             "trials": [{"red_time": value, "dtci": value}] * 4}
            for i, (name, value, sem) in enumerate(zip(NAMES, values, sems))]


def _scorecard(values, sems):
    return charts.hierarchy_scorecard(
        {"runs": 4, "elements": [], "hierarchies": _hierarchy_rows(values, sems)})


def _hierarchy_pareto(values, sems):
    return charts.hierarchy_pareto(
        {"runs": 4, "elements": [], "hierarchies": _hierarchy_rows(values, sems)})


def _failures(means, runs=300, seed=7):
    """Per-run rows whose components fail about `means` times a run."""
    rng = random.Random(seed)
    rows = []
    for _ in range(runs):
        counts = [max(0, round(rng.gauss(mean, math.sqrt(mean)))) for mean in means]
        total = sum(counts) or 1
        rows.append({"num_component_failures": total,
                     "criticality": {str(i): {"name": NAMES[i], "failure": c / total}
                                     for i, c in enumerate(counts)}})
    return charts.component_failure_pareto(rows)


#: (label, build) -> chart spec; each case names whether a single leader
#: is justified by the payload.
CASES = {
    # exact tie: five shares of 20 %
    "downtime tie": (lambda: _downtime([0.2] * 5, [0.01] * 5), False),
    "cost tie": (lambda: _cost([26_300.0] * 5), False),
    "hierarchy tie": (lambda: _scorecard([0.2] * 5, [0.01] * 5), False),
    # within 2 standard errors (UT_Cooling's pumps, UT_Cooling's downtime)
    "capacity within 2 SE": (lambda: _capacity(
        [0.3218, 0.3181, 0.3170], [0.0015, 0.0017, 0.0017]), False),
    "downtime within 2 SE": (lambda: _downtime(
        [0.3477, 0.3108, 0.2950], [0.0277, 0.0272, 0.0269]), False),
    "hierarchy pareto within 2 SE": (lambda: _hierarchy_pareto(
        [0.40, 0.37], [0.02, 0.02]), False),
    "cost within 2 SE": (lambda: _cost([4_020.0, 4_000.0, 4_000.0],
                                       [30.0, 30.0, 30.0]), False),
    # identical components: the ranking is noise
    "failures noise": (lambda: _failures([5.0, 5.0, 5.0, 5.0]), False),
    # clear leaders
    "downtime clear": (lambda: _downtime([0.6, 0.3, 0.1], [0.01, 0.01, 0.01]), True),
    "capacity clear": (lambda: _capacity([0.5, 0.3, 0.2], [0.01, 0.01, 0.01]), True),
    "cost clear": (lambda: _cost([50_000.0, 30_000.0, 20_000.0]), True),
    "hierarchy clear": (lambda: _scorecard([0.6, 0.2], [0.01, 0.01]), True),
    "failures clear": (lambda: _failures([12.0, 5.0, 5.0]), True),
}

_SINGLE = ("causes the largest share", "loses the largest share",
           "carries the largest cost", "holds the largest share",
           "fails most often", "occupies the largest area",
           "starts the largest share")


def _drawn(spec):
    return [str(row["name"]) for row in spec.series]


def _payload_justifies_leader(spec) -> bool:
    """The rule restated from the drawn numbers, independently of the code."""
    rows = sorted(spec.series, key=lambda row: -float(row["value"]))
    top, second = rows[0], rows[1]
    if spec.provenance.get("format") == "money":
        grand = spec.provenance["grand_total"]
        a, b = top["value"] / grand, second["value"] / grand
        printed_a, printed_b = pct(a), pct(b)
    elif spec.provenance.get("format") == "count":
        a, b = top["value"], second["value"]
        printed_a, printed_b = f"{a:,.3g}", f"{b:,.3g}"
    else:
        a, b = top["value"], second["value"]
        printed_a, printed_b = pct(a), pct(b)
    if printed_a == printed_b:
        return False
    sem_a, sem_b = top.get("sem"), second.get("sem")
    if spec.provenance.get("format") == "money" and None not in (sem_a, sem_b):
        sem_a, sem_b = sem_a / grand, sem_b / grand
    if sem_a is None or sem_b is None:
        return True
    return a - b >= 2 * math.sqrt(sem_a ** 2 + sem_b ** 2)


@pytest.mark.parametrize("label", sorted(CASES))
def test_caption_names_a_single_leader_only_when_the_payload_justifies_it(label):
    build, clear = CASES[label]
    spec = build()
    caption = spec.caption
    single = any(phrase in caption for phrase in _SINGLE)
    assert _payload_justifies_leader(spec) is clear, label
    assert single is clear, caption
    if not clear:
        assert ("indistinguishable" in caption or "same share" in caption
                or "equally often" in caption), caption


@pytest.mark.parametrize("label", sorted(CASES))
def test_every_name_in_the_caption_is_drawn(label):
    spec = CASES[label][0]()
    lead = spec.caption.split(". ")[0]
    named = [name for name in NAMES if name in lead]
    assert named or lead.startswith("All "), lead
    assert set(named) <= set(_drawn(spec)), (named, _drawn(spec))


def test_the_exact_tie_says_all_five_carry_the_same_share():
    assert _downtime([0.2] * 5, [0.01] * 5).caption == \
        "All 5 carry the same share (20 % each)."
    assert _cost([26_300.0] * 5).caption == "All 5 carry the same share (20 % each)."


def test_the_group_holds_every_item_within_the_rule_of_the_top_one():
    # 0.37 points < 2 x 0.227 combined SE; 0.48 points >= 2 x 0.227
    spec = _capacity([0.3218, 0.3181, 0.3170], [0.0015, 0.0017, 0.0017])
    assert spec.caption.startswith(
        "Chlorine and Filter are indistinguishable (about 32 % each).")
    spec = _downtime([0.3477, 0.3108, 0.2950], [0.0277, 0.0272, 0.0269])
    assert spec.caption == "All 3 are indistinguishable (about 32 % each)."


def test_a_clear_leader_keeps_the_old_sentence():
    assert _downtime([0.6, 0.3, 0.1], [0.01] * 3).caption == \
        "Chlorine causes the largest share (60 % of system downtime)."
    assert _cost([50_000.0, 30_000.0, 20_000.0]).caption == \
        "Chlorine carries the largest cost (50 %)."


def test_a_cut_list_never_says_all():
    spec = charts.downtime_pareto({"runs": 9, "elements": _elements([0.2] * 5, [0.01] * 5)},
                                  top=3)
    assert spec.caption == ("Chlorine, Filter and Intake carry the same share "
                            "(20 % each).")


def test_the_rule_helpers():
    assert LEAD_SE == 2.0
    assert clear_of_noise(2.0, 1.0) and not clear_of_noise(1.99, 1.0)
    assert clear_of_noise(0.1, None)
    assert tied_with_top([(0.6, 0.01), (0.3, 0.01)], pct) == [0]
    assert tied_with_top([(0.201, None), (0.2, None)], pct) == [0]   # 20.1 % vs 20 %
    assert tied_with_top([(0.2004, None), (0.2, None)], pct) == [0, 1]  # both 20 %
