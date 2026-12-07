"""A GUI run keeps its event log on disk (`EventLogStore`), not in memory:
the Results dock reads it a run at a time and the next batch removes it."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytestmark = pytest.mark.gui

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODEL = os.path.join(REPO, "new_docs", "models", "Water2.rbds")


@pytest.fixture()
def window(tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    app = QApplication.instance() or QApplication([])
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    w._load_into_app(load_rbds(MODEL), MODEL)
    w._set_exp_field("trials", 3)
    w._set_exp_field("term_condition", 8760.0)
    w._preflight_issues = lambda *_a, **_k: []
    w._dirty = False
    yield w, app
    w._close_report_streams()
    w._dirty = False
    w.close()


def _run(w, app) -> None:
    w._run_simulation()
    for _ in range(20):
        app.processEvents()


def test_the_event_log_is_kept_on_disk_and_shown_a_run_at_a_time(window):
    from raptor.core.event_log_store import EventLogStore
    w, app = window
    assert w._report_stream_actions["event_log"].isChecked()
    # All runs is the default; the cap only applies when it is switched off.
    assert w._run_panel._event_log_all.isChecked()
    assert not w._run_panel._event_log_runs.isEnabled()
    _run(w, app)
    logs = w._results._event_logs
    assert isinstance(logs, EventLogStore)
    assert len(logs) == 3 and logs.total_lines > 0
    assert logs.kept_runs == 3 and logs.dropped_runs == 0
    assert w._results._log_model.rowCount() > 0
    w._results._show_selected_run(0)
    assert w._results._log_model.rowCount() == logs.line_count(0)
    # the downtime drivers came from the run's own fold
    assert w._results._drivers_page.attribution() is not None
    first_file = logs.path
    assert os.path.exists(first_file)

    _run(w, app)
    assert w._results._event_logs is not logs
    assert not os.path.exists(first_file), "the previous batch's log is removed"


def test_with_the_event_log_off_no_log_is_kept(window):
    from raptor.core.event_log_store import has_lines
    w, app = window
    w._report_stream_actions["event_log"].setChecked(False)
    w._dirty = False           # the recording choice is a model edit
    _run(w, app)
    assert not has_lines(w._results._event_logs)
    assert w._results._report_data


def test_only_the_first_runs_log_is_kept_and_the_tab_says_so(window):
    w, app = window
    experiment = w._current_experiment()
    experiment["recording"]["event_log_all_runs"] = False
    experiment["recording"]["event_log_runs"] = 1
    w._rbd.experiment = experiment
    w._sync_run_mirrors()
    _run(w, app)
    logs = w._results._event_logs
    assert logs.kept_runs == 1 and logs.dropped_runs == 2
    assert [logs.line_count(i) > 0 for i in range(3)] == [True, False, False]
    assert "first 1 runs" in w._results._log_kept_note.text()
    assert not w._results._log_kept_note.isHidden()
