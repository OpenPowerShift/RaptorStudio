"""Debug runs use a Trials value typed in the Run panel without pressing Enter."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from raptor.core.edit.new_model import build_new_model
from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui


@pytest.fixture
def win():
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w._load_into_app(build_new_model("NewModel"), None)
    w.resize(1400, 900)
    w.show()
    w._set_exp_field("trials", 2000)
    app.processEvents()
    yield w, app
    w._invalidate_step_session()
    w._dirty = False
    w.close()


def test_step_commits_a_trials_edit_without_focus_loss(win):
    w, app = win
    spin = w._run_panel._trials
    spin.setFocus()
    app.processEvents()
    assert spin.hasFocus()
    spin.setValue(7)
    # The edit is only in the widget until editingFinished fires.
    assert w._current_experiment()["trials"] == 2000
    w._on_step()
    app.processEvents()
    assert w._step_session is not None
    assert w._step_session.num_runs == 7
    assert w._current_experiment()["trials"] == 7


def test_continue_commits_a_trials_edit_without_focus_loss(win, monkeypatch):
    import time

    from raptor.gui.ui import step_mixin

    w, app = win
    # Stub the worker so Continue returns at once instead of running a
    # long simulation; only the session it creates matters here.
    from raptor.core.debug.advance import AdvanceResult

    spin = w._run_panel._trials
    spin.setFocus()
    app.processEvents()
    spin.setValue(9)
    assert w._current_experiment()["trials"] == 2000

    def fake_advance(session, policy, on_step=None):
        return AdvanceResult(
            "cancelled", runtime=policy.runtime, time=session.time,
            run=session.run_index + 1, entries=0)

    monkeypatch.setattr(step_mixin, "advance", fake_advance)
    w._on_step_continue()
    deadline = time.monotonic() + 10.0
    while w._step_continue_state is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    assert w._step_session is not None
    assert w._step_session.num_runs == 9
    assert w._current_experiment()["trials"] == 9
