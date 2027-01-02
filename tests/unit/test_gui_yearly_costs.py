"""Yearly costs in the window: the Each year button and the table (#904)."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from raptor.api.tables import ResultsBundle, catalogue
from raptor.core import run_experiment as rx
from raptor.core.fileio.rbds import load_rbds


MODEL = Path(__file__).resolve().parents[2] / "new_docs" / "models" / "WindFarm7.rbds"


@pytest.fixture
def panel():
    from raptor.gui.ui.run_panel import RunPanel
    QApplication.instance() or QApplication([])
    made = RunPanel()
    yield made
    made.close()


def _load(panel, units, start=0.0):
    exp = rx.defaults()
    exp["start_stats"] = start
    exp["recording"]["cost_plot"] = True
    panel.set_experiment(exp)
    panel.set_units(units, None)


@pytest.mark.parametrize(("units", "start", "want"), [
    ("hours", 0.0, 8760.0), ("hours", 4380.0, 4380.0), ("days", 0.0, 365.0),
    ("weeks", 0.0, 8760.0 / 168)])
def test_each_year_sets_the_interval(panel, units, start, want):
    _load(panel, units, start)
    panel._cost_yearly.click()
    assert panel.experiment()["recording"]["cost_interval"] == want


def test_leaving_the_box_keeps_the_exact_interval(panel):
    _load(panel, "weeks")
    panel._cost_yearly.click()
    seen = []
    panel.experiment_changed.connect(seen.append)
    panel._cost_interval.editingFinished.emit()
    assert not seen
    panel._cost_interval.setValue(10.0)
    panel._cost_interval.editingFinished.emit()
    assert seen[-1]["recording"]["cost_interval"] == 10.0


def test_a_model_in_miles_has_no_years(panel):
    _load(panel, "miles")
    assert panel._cost_yearly.isHidden()
    _load(panel, "hours")
    assert not panel._cost_yearly.isHidden()


def _yearly(units="hours", **bundle):
    infos = catalogue(load_rbds(MODEL), ResultsBundle(
        units=units, per_run=[{"grand_total": 5.0}], **bundle))
    return [i for i in infos if i.key == "results.yearly_costs"]


def test_the_list_says_what_the_table_needs():
    found = _yearly()
    assert [(i.available, i.reason) for i in found] \
        == [(False, "record Interim cost and run again")]
    assert _yearly("miles") == []


def test_the_window_hands_its_cost_runs_to_the_tables():
    from raptor.gui.ui.results import ResultsDock
    QApplication.instance() or QApplication([])
    page = ResultsDock()
    try:
        page._report_data = [None]
        page._manifest = {"start_stats": 8760.0}
        page._charts_page._cost_runs = [{"t": [8760.0]}]
        bundle = page.results_bundle(units="hours", long_reports=False)
        assert bundle.cost_runs == [{"t": [8760.0]}]
        assert bundle.start_stats == 8760.0
    finally:
        page.close()
