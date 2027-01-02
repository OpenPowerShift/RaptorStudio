"""Yearly costs by category: the chart of the Yearly costs table (#904)."""
from __future__ import annotations

from pathlib import Path

import pytest

from raptor.api.insight import charts, cost_series
from raptor.api.insight.axes import stack, stack_range
from raptor.api.insight.cash_flow import cash_flow, mean_years
from raptor.render.charts_svg import render

ROOT = Path(__file__).resolve().parents[3]
FACTORY = ROOT / "tests" / "golden" / "ReleaseProbe27" / "legacy" / (
    "rpt_interim_cost_ReleaseProbe27.txt")
YEAR = 720.0


def _run(years, purchase=0.0, repair=100.0):
    """One run that pays `repair` in each year."""
    row = dict.fromkeys(cost_series._snapshot(0.0), 0.0)
    times = [YEAR * n for n in range(1, years + 1)]
    out = {key: [0.0] * years for key in row}
    return {**out, "t": times, "purchase": [purchase] * years,
            "repair": [repair * n for n in range(1, years + 1)]}


def test_the_bars_are_the_rows_of_the_table():
    runs = cost_series.parse_cost_file(str(FACTORY))
    rows = mean_years(cash_flow(runs, YEAR))
    spec = charts.cost_yearly(runs, YEAR)
    hidden = "year_0" in spec.provenance
    want = [row["total"] for row in rows if row["year"] or not hidden]
    assert [bar["value"] for bar in spec.series] == pytest.approx(want)
    for bar in spec.series:
        assert sum(bar["parts"].values()) == pytest.approx(bar["value"])


def test_fixed_costs_are_a_part_of_each_year_but_not_year_0():
    spec = charts.cost_yearly([_run(3, purchase=50.0)], YEAR, fixed={"Rent": 30.0, "Pay": 10.0})
    assert [bar["parts"]["fixed"] for bar in spec.series] == [0.0, 40.0, 40.0, 40.0]
    assert [bar["value"] for bar in spec.series] == [50.0, 140.0, 140.0, 140.0]
    assert "Fixed costs" in render(spec)


def test_a_large_year_0_is_stated_and_not_drawn():
    spec = charts.cost_yearly([_run(3, purchase=5000.0)], YEAR)
    assert [bar["name"] for bar in spec.series] == ["1", "2", "3"]
    assert "Year 0 is not drawn: $5.00k" in spec.caption
    assert [p["key"] for p in spec.provenance["parts"]] == ["repair"]


def test_a_long_run_has_several_years_to_a_bar():
    spec = charts.cost_yearly([_run(32, purchase=200.0)], YEAR)
    assert [bar["name"] for bar in spec.series] == [
        "0", "1-5", "6-10", "11-15", "16-20", "21-25", "26-30", "31-32"]
    assert spec.series[1]["value"] == pytest.approx(500.0)
    assert spec.series[-1]["value"] == pytest.approx(200.0)
    assert "5 years together" in spec.caption
    assert len(charts.cost_yearly([_run(30)], YEAR).series) == 30


def test_years_count_from_the_statistics_start():
    spec = charts.cost_yearly([_run(5)], YEAR, start=2 * YEAR)
    assert len(spec.series) == 3
    assert "Year 1 starts where the statistics start." in spec.caption


def test_an_income_goes_below_zero():
    parts = [{"key": "a"}, {"key": "b"}, {"key": "c"}]
    row = {"parts": {"a": 3.0, "b": -2.0, "c": 4.0}}
    assert [(p["key"], lo, hi) for p, lo, hi in stack(row, parts)] == [
        ("a", 0.0, 3.0), ("b", -2.0, 0.0), ("c", 3.0, 7.0)]
    low, high = stack_range([row])
    assert low <= -2.0 and high >= 7.0


def test_the_numbers_as_text_and_as_a_file():
    spec = charts.cost_yearly([_run(2, purchase=50.0)], YEAR)
    assert any("year 1: $100.00 (Repair and repair hold $100.00)" in line
               for line in charts.text_lines(spec))
    header, rows = charts.csv_table(spec)
    assert header == ["year", "length (years)", "Capital (purchase)",
                      "Repair and repair hold", "total"]
    assert rows[1] == ["1", 1.0, 0.0, 100.0, 100.0]


def test_without_the_interim_cost_it_says_what_to_switch_on():
    assert "Interim cost" in charts.cost_yearly(None).caption
    with pytest.raises(ValueError, match="counts time"):
        charts.chart_named("cost-yearly", units="miles", cost_runs=[_run(2)])
