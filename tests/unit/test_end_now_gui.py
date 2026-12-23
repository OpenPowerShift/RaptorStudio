"""End Now: a batch is given up at once and leaves nothing behind."""
from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("PySide6")

from raptor.core.engine import runner  # noqa: E402
from raptor.core.engine.errors import BatchAbandoned  # noqa: E402
from raptor.core.engine.run_figures import RunBatch  # noqa: E402
from tests.unit.test_driver_pass import _window  # noqa: E402
from tests.unit.test_partial_results_gui import _wait, qapp  # noqa: E402, F401

pytestmark = pytest.mark.gui

RUNS = 200_000


@pytest.fixture()
def spool(tmp_path, monkeypatch):
    """Every temporary file of the batch, workers' included, lands here."""
    import tempfile
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", None)
    yield tmp_path
    tempfile.tempdir = None


def _left(folder) -> list[str]:
    return sorted(n for n in os.listdir(folder)
                  if n.startswith("raptor_parts_"))


@pytest.mark.parametrize("cores", [1, 2])
def test_end_now_gives_the_window_back_and_keeps_nothing(
        qapp,  # noqa: F811
        spool, monkeypatch, cores):
    from raptor.gui import cores as core_setting
    monkeypatch.setattr(core_setting, "chosen", lambda: cores)
    win = _window(qapp)
    try:
        win._start_background_run(RUNS)
        state, thread = win._bg_state, win._bg_thread
        _wait(qapp, lambda: (state.get("progress") or (0, 0))[0] > 0,
              what="a finished run")
        if cores > 1:
            assert _left(spool)
        assert win._end_now_action.isEnabled()
        win._stop_bg_run()                 # still there once Stop is pressed
        assert win._end_now_action.isEnabled()
        began = time.monotonic()
        win._end_now_action.trigger()
        assert time.monotonic() - began < 2.0
        assert not win._run_in_progress and win._run_action.isEnabled()
        assert not win._end_now_action.isEnabled()
        assert not win._results._report_data
        thread.join(20)
        assert not thread.is_alive()
        assert not state.get("error") and "result" not in state
        assert not [n for n in os.listdir(spool) if n.startswith("raptor_")]
        # The next batch is unaffected by the one that was given up.
        win._start_background_run(3)
        _wait(qapp, lambda: not win._run_in_progress, what="the next batch")
        assert len(win._results._report_data) == 3
    finally:
        win._bg_poll.stop()
        win.close()


def test_stop_has_end_now_in_its_drop_down(qapp):  # noqa: F811
    from PySide6.QtWidgets import QToolButton
    win = _window(qapp)
    try:
        buttons = [b for b in win.findChildren(QToolButton)
                   if b.defaultAction() is win._stop_run_action]
        assert len(buttons) == 1
        assert buttons[0].menu().actions() == [win._end_now_action]
        assert (buttons[0].popupMode()
                == QToolButton.ToolButtonPopupMode.MenuButtonPopup)
    finally:
        win.close()


def test_giving_up_while_stop_waits_ends_the_wait(spool, monkeypatch):
    """Stop waits for the runs in progress; the caller may still give up."""
    from raptor.core.fileio.rbd import load_rbd
    asked = []

    def stop_check():
        asked.append(1)
        if len(asked) > 2:
            raise BatchAbandoned("enough")
        return len(asked) == 2         # the first batch of chunks is out

    with pytest.raises(BatchAbandoned):
        runner.run_simulation_with_reports(
            load_rbd("tests/golden/TwoBlockRedundancy/input.rbd"), num_runs=RUNS, num_workers=2,
            report_sink=RunBatch(), stop_check=stop_check)
    assert not _left(spool)
