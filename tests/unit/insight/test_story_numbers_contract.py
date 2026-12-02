"""The Story's key numbers say what they are (C3) and a standalone
Reliability says it counts planned maintenance (C2)."""
from __future__ import annotations

import pytest

from raptor.api import metric_definitions
from raptor.api.insight import charts
from raptor.api.insight.story import build, text_lines


def _runs(n=200, pm_at=None, pm_share=0.51, **fields):
    """`n` runs; with `pm_at`, a `pm_share` of them first went down at
    exactly that time and every run did planned maintenance."""
    rows = []
    for i in range(n):
        row = {"availability": 0.998, "reliability": 0.0, "mtbde": 4000.0,
               "mdt": 5.9, "total_time": 8760.0, "ending_sim_time": 8760.0,
               "capacity_weighted_availability": 0.29, "grand_total": 131527.0,
               "red_percent": 0.2, "num_system_failures": 3,
               "num_component_pms": 2 if pm_at else 0,
               "mttff": 1000.0 + 7 * i, "mttff_censored": False}
        if pm_at is not None and i < int(pm_share * n):
            row["mttff"] = float(pm_at)
        rows.append({**row, **fields})
    return rows


def test_every_story_number_has_the_units_and_kind_describe_metrics_gives():
    story = build(_runs(), units="hours", cost_on=True, has_capacity=True,
                  currency="€")
    described = {row["key"]: row for row in metric_definitions.definitions()}
    fields = {chip.field for chip in story.numbers}
    assert {"availability", "reliability", "grand_total",
            "capacity_weighted_availability", "mtbde", "mdt"} <= fields
    for chip in story.numbers:
        row = described[chip.field]
        assert chip.kind == row["kind"], chip
        assert chip.kind in ("fraction", "duration", "money", "count")
        if row["units"] == "time":
            assert chip.units == "hours", chip
        elif row["units"] == "cost":
            assert chip.units == "€", chip          # the model's currency
        else:
            assert chip.units == row["units"] == "", chip
    kinds = {chip.field: chip.kind for chip in story.numbers}
    assert kinds["availability"] == kinds["reliability"] == "fraction"
    assert kinds["capacity_weighted_availability"] == "fraction"
    assert kinds["grand_total"] == "money" and kinds["mtbde"] == "duration"
    # the payload says it too, and the plain text is unchanged in form
    numbers = story.to_dict()["numbers"]
    assert {n["field"]: n["units"] for n in numbers}["availability"] == ""
    lines = text_lines(story)
    assert any(line.strip().startswith("Availability") and line.endswith("99.8 %")
               for line in lines)
    assert any("€131,527" in line for line in lines)
    assert not any("hours" in line for line in lines
                   if "Availability" in line or "cost" in line)


def test_describe_metrics_declares_a_kind_for_every_metric():
    for row in metric_definitions.definitions():
        assert row["kind"] in ("fraction", "duration", "money", "count",
                               "percent", "quantity"), row
    rel = next(row for row in metric_definitions.definitions()
               if row["key"] == "reliability")
    assert rel["note"] == "any outage counts, planned maintenance included"
    row = metric_definitions.from_summary(
        {"Reliability": {"mean": 0.0, "min": 0.0, "max": 0.0}},
        units="hours")["metrics"][1]
    assert row["key"] == "reliability" and row["kind"] == "fraction"
    assert row["note"] == rel["note"]


def test_reliability_note_says_planned_maintenance_counts():
    story = build(_runs(), units="hours")
    chip = next(c for c in story.numbers if c.field == "reliability")
    assert chip.note == ("Chance of no outage of any kind, planned maintenance "
                         "included.")
    assert all(not c.note for c in story.numbers if c.field != "reliability")
    assert f"({chip.note})" in "\n".join(text_lines(story))


def test_reliability_note_gives_the_pm_reason_from_the_curve_data():
    story = build(_runs(pm_at=4000.0), units="hours")
    chip = next(c for c in story.numbers if c.field == "reliability")
    assert chip.note == (
        "Chance of no outage of any kind, planned maintenance included; 102 "
        "of 200 runs first went down at exactly 4,000 hours, a scheduled "
        "outage such as planned maintenance.")
    # the reliability curve reads the same count off the same rows
    curve = charts.reliability_curve(_runs(pm_at=4000.0), units="hours")
    assert "102 runs first went down at exactly 4,000 hours" in curve.caption


def test_no_pm_reason_without_planned_maintenance_in_the_runs():
    # a cluster at one instant without any PM (a phase boundary): no reason
    rows = _runs(pm_at=4380.0)
    for row in rows:
        row["num_component_pms"] = 0
    assert charts.reliability_note(rows, "hours") == charts.RELIABILITY_QUALIFIER
    assert charts.reliability_curve(rows, units="hours").marks == []


def test_the_reliability_curve_marks_the_first_pm():
    spec = charts.reliability_curve(_runs(pm_at=4000.0), units="hours")
    assert spec.marks == [{"kind": "event", "axis": "x", "value": 4000.0,
                           "label": "first PM"}]
    from raptor.render.charts_svg import render
    svg = render(spec)
    assert "first PM" in svg


@pytest.mark.parametrize("note, expected", [
    ("Chance of no outage of any kind, planned maintenance included; 102 of "
     "200 runs first went down at exactly 4,000 hours, a scheduled outage "
     "such as planned maintenance.",
     "mean; chance of no outage of any kind, planned maintenance included; "
     "102 of 200 runs first went down at exactly 4,000 hours, a scheduled "
     "outage such as planned maintenance"),
    (None, "mean; chance of no outage of any kind, planned maintenance "
           "included"),
])
def test_the_report_cover_card_qualifies_reliability(note, expected):
    from types import SimpleNamespace

    from raptor.api.report_html import ReportContent, _key_figures
    from raptor.api.tables import Table
    summary = Table("results.summary", "Summary", "results",
                    ["Measure", "Mean"],
                    [["Availability", "0.998"], ["Reliability", "0.0"]])
    story = ({"numbers": [{"field": "reliability", "note": note}]}
             if note else {})
    content = ReportContent(title="t", summary=summary,
                            insight=SimpleNamespace(story=story))
    html = _key_figures(content)
    assert f'<div class="u">{expected}</div>' in html
