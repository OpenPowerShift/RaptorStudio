"""The Fixed Yearly Costs dialog, its undo step and the Cost page (#904)."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel

from raptor.core import run_experiment as rx
from raptor.gui.ui import fixed_costs_dialog as fcd

MODEL = Path(__file__).resolve().parents[2] / "new_docs" / "models" / "WindFarm7.rbds"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def _ok(dialog):
    return dialog._buttons.button(QDialogButtonBox.StandardButton.Ok)


def test_the_dialog_adds_removes_and_totals(qapp):
    dialog = fcd.FixedCostsDialog(None, {"Insurance": 40000.0}, "€")
    dialog._add("Lease", 90000.0)
    assert dialog.costs() == {"Insurance": 40000.0, "Lease": 90000.0}
    assert "130,000" in dialog._total.text() and "€" in dialog._total.text()
    dialog._table.setCurrentCell(0, 0)
    dialog._remove_current()
    assert dialog.costs() == {"Lease": 90000.0}


def test_a_cost_needs_its_own_name(qapp):
    dialog = fcd.FixedCostsDialog(None, {}, "$")
    assert _ok(dialog).isEnabled() and dialog.costs() == {}
    dialog._table.cellWidget(0, 1).setValue(5.0)
    assert not _ok(dialog).isEnabled()
    dialog._table.cellWidget(0, 0).setText("Lease")
    assert _ok(dialog).isEnabled()
    dialog._add("Lease", 1.0)
    assert not _ok(dialog).isEnabled()


def test_the_panel_row_follows_cost_and_the_time_unit(qapp):
    from raptor.gui.ui.run_panel import RunPanel
    panel = RunPanel()
    exp = rx.defaults()
    exp["analyses"] = ["cost"]
    panel.set_experiment(exp)
    panel.set_units("hours", None)
    row = panel._system_rows["fixed"]
    assert not row.isHidden()
    panel.set_fixed_costs(130000.0)
    assert "130,000" in panel._fixed_costs_button.text()
    panel.set_units("miles", None)
    assert row.isHidden()
    panel.close()


def test_ok_is_one_undo_step(qapp, monkeypatch):
    from raptor.gui.ui.main_window import MainWindow
    win = MainWindow()
    try:
        win._open_path(str(MODEL)) if hasattr(win, "_open_path") \
            else win._load_file(str(MODEL))
        monkeypatch.setattr(fcd.FixedCostsDialog, "exec",
                            lambda self: QDialog.DialogCode.Accepted)
        monkeypatch.setattr(fcd.FixedCostsDialog, "costs",
                            lambda self: {"Lease": 90000.0})
        win._run_panel._fixed_costs_button.click()
        assert win._rbd.fixed_costs == {"Lease": 90000.0}
        assert "90,000" in win._run_panel._fixed_costs_button.text()
        win._undo_stack.undo()
        assert win._rbd.fixed_costs == {}
        assert "90,000" not in win._run_panel._fixed_costs_button.text()
    finally:
        win._undo_stack.setClean()
        win.close()


def test_the_cost_page_shows_the_total_with_them(qapp):
    from types import SimpleNamespace as NS

    from raptor.gui.ui.results import ResultsDock
    dock = ResultsDock()
    dock._rbd = NS(fixed_costs={"Lease": 10.0}, currency="$")
    dock._units = "hours"
    dock._manifest = {"start_stats": 8760.0}
    dock._report_data = [NS(ending_sim_time=3 * 8760.0)]
    found = dock._fixed_costs(100.0)
    assert (found.total, found.with_grand_total) == (20.0, 120.0)
    assert isinstance(dock, object) and QLabel
    dock.close()


def test_the_yearly_cost_chart_follows_the_fixed_costs():
    from raptor.api.insight.cost_series import parse_cost_file
    from raptor.gui.ui.charts_page import ChartsPage
    QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[2]
    page = ChartsPage()
    page.resize(900, 500)
    # days: the runs of this report are over six years long
    page.set_inputs(per_run=[{"availability": 0.9}], units="days")
    page.set_cost_series(parse_cost_file(str(
        root / "tests" / "golden" / "ReleaseProbe27" / "legacy"
        / "rpt_interim_cost_ReleaseProbe27.txt")))
    assert page.select("Yearly costs by category")
    assert not page.chart.grab().toImage().isNull()
    before = [bar["value"] for bar in page.selected_spec().series]
    page.set_fixed_costs({"Rent": 1000.0})
    after = page.selected_spec()
    assert after.provenance["parts"][0]["key"] == "fixed"
    assert after.series[1]["value"] == pytest.approx(before[1] + 1000.0)
    assert not page.chart.grab().toImage().isNull()
    assert any("Fixed costs" in tip for tip in page.chart._tips)
