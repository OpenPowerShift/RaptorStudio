"""The Results dock reads a live `RunBatch` without loading every run.

The Capacity and Weak Link pages previously materialised every run's maps;
they now use the batch's folded totals. The tables must say exactly what
the list-of-runs path says.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QTableWidget

from raptor.core.engine.run_figures import RunBatch
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.results import ResultsDock

REPO = Path(__file__).resolve().parent.parent.parent


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


def _results(name: str, sink):
    rbd = load_rbd(str(REPO / "tests" / "golden" / name / "input.rbd"))
    logs, eor, final = run_simulation_with_reports(
        rbd, num_runs=3, report_sink=sink, collect_logs=False, date="T")
    dock = ResultsDock()
    dock.set_results(logs, eor, final, report_data=sink)
    return dock


def _tables(dock):
    return [[[table.item(r, c).text() if table.item(r, c) else ""
              for c in range(table.columnCount())]
             for r in range(table.rowCount())]
            for table in dock.findChildren(QTableWidget)]


@pytest.mark.parametrize("name", ("Capacity1", "LadL7Weak"))
def test_the_pages_match_the_list_of_runs(qapp, name):
    listed: list = []
    full = _results(name, listed)
    batch = RunBatch()
    folded = _results(name, batch)
    assert _tables(folded) == _tables(full)
    batch.close()
