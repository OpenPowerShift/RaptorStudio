"""Finding a rare failed run in the Event Log, and what the results say of a
model made only of events, whose failures all happen at time 0."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QRadioButton

from raptor.api.presentation import OutageRate, pooled_outages
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbds import load_rbds

MODELS = Path(__file__).resolve().parents[2] / "new_docs" / "models"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def lead_batch():
    """Hospital5Lead: two events, about 1 run in 31 fails."""
    rbd = load_rbds(str(MODELS / "Hospital5Lead.rbds"))
    data: list = []
    logs, eor, fin = run_simulation_with_reports(
        rbd, num_runs=200, date="x", report_sink=data)
    return logs, eor, fin, data


def _dock(batch, logs=None):
    from raptor.gui.ui.results import ResultsDock
    dock = ResultsDock()
    dock.set_results(batch[0] if logs is None else logs, batch[1], batch[2],
                     report_data=batch[3], units="hours")
    return dock


def _entries(dock):
    box = dock._run_selector
    return [box.itemText(i) for i in range(box.count())]


def test_failed_runs_only_lists_the_failed_runs(qapp, lead_batch):
    dock = _dock(lead_batch)
    failed = [i for i, d in enumerate(lead_batch[3]) if d.num_system_failures]
    assert 1 < len(failed) < 30
    box = dock._failed_runs_only
    assert box.isEnabled() and box.text() == f"Failed runs only ({len(failed)})"
    assert dock._run_selector.count() == 200
    box.setChecked(True)
    assert _entries(dock) == [f"Run {i + 1}" for i in failed]
    for position, run in enumerate(failed):
        dock._run_selector.setCurrentIndex(position)
        assert dock._selected_run() == run
        assert any(row[3] == "Failure" or "Failed" in row[3]
                   for row in dock._log_model.all_rows())
    # Back to every run: the same run stays on show.
    box.setChecked(False)
    assert dock._run_selector.count() == 200
    assert dock._run_selector.currentIndex() == failed[-1]


def test_failed_runs_only_survives_the_same_results_again(qapp, lead_batch):
    dock = _dock(lead_batch)
    dock._failed_runs_only.setChecked(True)
    dock._run_selector.setCurrentIndex(1)
    run = dock._selected_run()
    dock.set_results(*lead_batch[:3], report_data=lead_batch[3], units="hours")
    assert dock._failed_runs_only.isChecked()
    assert dock._selected_run() == run
    dock.clear()
    assert not dock._failed_runs_only.isEnabled()
    assert not dock._failed_runs_only.isChecked()


def test_a_failed_run_without_a_stored_log_is_not_listed(qapp, lead_batch):
    from raptor.core.event_log_store import EventLogStore
    failed = [i for i, d in enumerate(lead_batch[3]) if d.num_system_failures]
    store = EventLogStore(keep=failed[1])       # the first failed run only
    store.extend(lead_batch[0])
    dock = _dock(lead_batch, logs=store)
    dock._failed_runs_only.setChecked(True)
    assert _entries(dock) == [f"Run {failed[0] + 1}"]
    assert (f"{len(failed) - 1} more failed, but their event logs were not "
            "stored." in dock._failed_runs_only.toolTip())


def test_the_failed_runs_of_a_long_batch_are_found_at_once(qapp, lead_batch):
    """No stored log is read to find them."""
    class Logs(list):
        reads = 0

        def __getitem__(self, i):
            Logs.reads += 1
            return super().__getitem__(i)

    dock = _dock(lead_batch)
    dock._event_logs = Logs(list(lead_batch[0]) * 50)
    dock._report_data = list(lead_batch[3]) * 50
    assert len(dock._report_data) == 10_000
    started = time.perf_counter()
    dock._find_failed_runs()
    dock._failed_runs_only.setChecked(True)
    assert time.perf_counter() - started < 2.0
    assert Logs.reads == 1                      # the run on show
    assert dock._run_selector.count() == len(dock._failed_runs) > 50


def test_an_events_only_run_quotes_no_working_time_between_failures(
        qapp, lead_batch):
    rate = pooled_outages(lead_batch[3])
    assert rate.at_start and rate.between is None
    assert "at time 0" in rate.sentence("hours")
    text = _dock(lead_batch)._summary_sentence.text()
    assert "It went fully down about once every" in text
    assert "working time" not in text


def test_a_failure_during_the_run_keeps_the_rate():
    row = {"num_system_failures": 1, "uptime": 50.0, "mttff": 20.0}
    start = {"num_system_failures": 1, "uptime": 0.0, "mttff": 0.0}
    assert pooled_outages([row, start]).between == 25.0
    assert OutageRate(outages=1, runs=1, up_time=5.0).between == 5.0
    # An older archive has no time to the first failure: assume nothing.
    assert pooled_outages([{"num_system_failures": 1, "uptime": 9.0}]).between == 9.0


def test_the_dependency_tips_name_the_effects_mix(qapp):
    from raptor.core.fileio.typed import block_from_row
    from raptor.gui.ui.inspector import InspectorDock
    rbd = load_rbds(str(MODELS / "Hospital5.rbds"))
    panel = InspectorDock()
    panel.set_rbd(rbd)
    row = next(r for r in rbd.sections["BLOCK_DATA"].rows
               if r["blockName"] == "ATS")
    panel._populate_deps(block_from_row(row))
    tips = {b.text(): b.toolTip() for b in panel.findChildren(QRadioButton)}
    for name in ("Locally dependent", "System dependent", "Dependent on:"):
        assert "Effects (%) mix" in tips[name], name


def test_the_report_cover_counts_the_runs_that_failed_at_the_start():
    from raptor.api.report_html import _between_outages
    rate = OutageRate(outages=22, runs=10_000, up_time=9_978.0, at_start=True)
    shown, under = _between_outages(rate, "MTBDE", "hours", ">0.9978")
    assert shown == "22 of 10,000 runs" and "time 0" in under


def test_failed_runs_only_comes_back_after_a_re_run(qapp, lead_batch):
    dock = _dock(lead_batch)
    dock._failed_runs_only.setChecked(True)
    dock.clear(keep_chart_state=True)           # what a new run does
    assert not dock._failed_runs_only.isChecked()
    dock.set_results(*lead_batch[:3], report_data=lead_batch[3], units="hours")
    assert dock._failed_runs_only.isChecked()
    assert dock._run_selector.count() == len(dock._failed_runs)
    dock._failed_runs_only.setChecked(False)
    dock.clear(keep_chart_state=True)
    dock.set_results(*lead_batch[:3], report_data=lead_batch[3], units="hours")
    assert not dock._failed_runs_only.isChecked()
    # Another model starts with every run.
    dock._failed_runs_only.setChecked(True)
    dock.clear()
    dock.set_results(*lead_batch[:3], report_data=lead_batch[3], units="hours")
    assert not dock._failed_runs_only.isChecked()
