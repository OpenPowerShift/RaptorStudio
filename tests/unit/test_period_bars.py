"""How much downtime each part of a run has, in whatever unit the model counts:
years for time, equal round lengths for miles, cycles or anything else."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from raptor.api.insight import charts
from raptor.api.insight.periods import (
    PeriodSpec, default_spec, downtime_bands, period_summary, year_length,
)
from raptor.gui.ui.drivers_page import DriversPage

from tests.unit.test_partial_results_gui import qapp  # noqa: F401 - fixture


def _runs(*reds, end):
    return {"runs": [{"start": 0.0, "end": end, "red": list(red)} for red in reds]}


@pytest.mark.parametrize("units,year", [
    ("hours", 8760), ("Hours", 8760), ("days", 365), ("day", 365), ("years", 1),
    ("minutes", 525600), ("seconds", 31536000), ("kilo-hrs", 8.76),
    ("miles", None), ("cycles", None), ("flight hours", None), ("", None), (None, None)])
def test_a_year_in_the_models_own_unit(units, year):
    assert year_length(units) == (None if year is None else pytest.approx(year))


def test_a_run_that_is_not_time_is_cut_into_round_lengths():
    assert default_spec("miles", _runs([], end=10000.0)) == PeriodSpec(1000.0)
    assert default_spec("cycles", _runs([], end=40.0)) == PeriodSpec(5.0)
    # one very long run does not set the scale for the others
    mixed = {"runs": [{"start": 0.0, "end": e, "red": []} for e in (100.0, 100.0, 1e6)]}
    assert default_spec("cycles", mixed) == PeriodSpec(10.0)
    assert default_spec("days", _runs([], end=730.0)) == PeriodSpec(365.0)
    assert default_spec("", _runs([], end=10.0)) is None
    assert default_spec("miles", {"runs": []}) is None


def test_bands_by_hand():
    # availabilities of one year with 0 h, 24 h, 25 h, 8 days and 60 days down
    down = [0.0, 24.0, 25.0, 8 * 24.0, 60 * 24.0]
    got = downtime_bands([[1 - d / 8760] for d in down], PeriodSpec(8760.0), "hours")
    assert got["edges"] == [24.0, 168.0, 672.0]
    assert got["by_index"] == [{"index": 1, "n": 5, "shares": [0.2] * 5}]
    # a run that stopped early is not counted in the later periods
    got = downtime_bands([[1.0, 0.5], [1.0]], PeriodSpec(1000.0), "miles")
    assert got["edges"] == [2.0, 20.0, 100.0]
    assert got["by_index"][1] == {"index": 2, "n": 1, "shares": [0, 0, 0, 0, 1]}


def test_the_same_run_in_hours_and_in_days_gives_the_same_bars():
    hours = _runs([100.0, 150.0, 9000.0, 9010.0], [], end=17520.0)
    days = _runs([v / 24 for v in (100.0, 150.0, 9000.0, 9010.0)], [], end=730.0)
    a = period_summary(hours, default_spec("hours", hours), units="hours")
    b = period_summary(days, default_spec("days", days), units="days")
    assert a["yearly"] and b["yearly"]
    assert a["downtime"]["by_index"] == b["downtime"]["by_index"]
    assert a["sentence"] == b["sentence"] and "A typical year" in b["sentence"]


def _page(qapp, outages, units, target=None):               # noqa: F811
    page = DriversPage()
    page.set_target(target)
    page.set_periods(period_summary(outages, default_spec(units, outages),
                                    rows=True, units=units))
    qapp.processEvents()
    return page


def test_the_page_names_years_and_counts_who_misses_the_target(qapp):  # noqa: F811
    page = _page(qapp, _runs([100.0, 300.0], [], end=17520.0), "hours", target=0.98)
    chart = page.chart
    assert chart.period_name(2) == "Year 2"
    assert chart.missed() == [0.5, 0.0]               # 200 h of 8,760 is 2.3 %
    tip = chart.period_tip(chart._bars()[0])
    assert "Year 1: 2 runs" in tip and "1 to 4 weeks: 50 %" in tip
    assert "Below the 98 % target: 50 %" in tip
    page.set_target(None)
    assert chart.missed() == [] and "target" not in chart.period_tip(chart._bars()[0])


def test_the_page_counts_miles_and_never_calls_them_years(qapp):       # noqa: F811
    page = _page(qapp, _runs([1200.0, 1250.0], [], end=10000.0), "miles")
    chart = page.chart
    assert len(chart._bars()) == 10
    tip = chart.period_tip(chart._bars()[1])
    assert tip.startswith("1,000 to 2,000 miles: 2 runs")
    assert "20 to 100 miles: 50 %" in tip
    text = tip + page.years.text() + " ".join(chart._key_entries())
    assert not any(word in text.lower() for word in ("year", "day", "week", "hour"))
    assert "1,000-mile period" in page.years.text()
    # drawing it works in every theme state
    page.chart.set_attribution({"runs": 2, "causes": {}, "elements": []})
    page.resize(700, 500)
    assert not page.chart.grab().isNull()


def test_periods_few_runs_reached_are_not_drawn(qapp):                 # noqa: F811
    outages = {"runs": [{"start": 0.0, "end": 100.0, "red": []}] * 19
               + [{"start": 0.0, "end": 500.0, "red": []}]}
    page = _page(qapp, outages, "cycles")
    assert page.periods()["periods_per_run"] == 50
    assert len(page.chart._bars()) == 10


def test_cost_per_year_uses_the_models_unit():
    run = {"t": [0.0, 730.0], "capital": [0.0, 0.0]}
    with pytest.raises(ValueError, match="this one counts miles"):
        charts.chart_named("cost-annual", units="miles", cost_runs=[run])
