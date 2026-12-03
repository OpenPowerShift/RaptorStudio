"""An uncaught exception is always written to errors.log (not only under
--debug), and the error dialog names that file."""
from __future__ import annotations

import os
import sys

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from raptor.gui import app as gui_app
from raptor.gui.ui import msgbox


@pytest.fixture
def hook(tmp_path, monkeypatch):
    """The installed excepthook, in a normal (non-debug) configuration with
    its own state folder; the critical dialog is captured, not shown."""
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("RAPTOR_GUI_DEBUG", raising=False)
    shown: list[str] = []
    monkeypatch.setattr(msgbox, "critical",
                        lambda _w, _t, text, *a, **k: shown.append(text))
    monkeypatch.setattr(sys, "excepthook", lambda *exc: None)
    gui_app._install_excepthook()
    installed = sys.excepthook
    return installed, shown


def _raise_and_hook(installed):
    try:
        raise ValueError("boom from a slot")
    except ValueError:
        installed(*sys.exc_info())


def test_uncaught_exception_is_written_to_errors_log_without_debug(hook):
    installed, shown = hook
    _raise_and_hook(installed)
    log = gui_app._error_log_path(create=False)
    assert log.is_file()
    text = log.read_text(encoding="utf-8")
    assert "uncaught exception" in text
    assert "ValueError: boom from a slot" in text
    assert "Traceback" in text
    # Normal launch: no --debug, so no debug.log was involved.
    assert not gui_app._debug_log_path(create=False).exists()
    # The dialog names the file it was written to, not "the log".
    assert len(shown) == 1
    assert str(log) in shown[0]
    assert "ValueError: boom from a slot" in shown[0]


def test_errors_log_is_size_capped(hook, monkeypatch):
    installed, _shown = hook
    monkeypatch.setattr(gui_app, "_ERROR_LOG_MAX_BYTES", 200)
    for _ in range(5):
        _raise_and_hook(installed)
    log = gui_app._error_log_path(create=False)
    old = log.with_name("errors.log.1")
    assert old.is_file()
    # Each file holds at most one entry past the cap.
    assert log.stat().st_size < 200 + 2000
    assert old.stat().st_size < 200 + 2000
    assert not log.with_name("errors.log.2").exists()


def test_dialog_does_not_claim_a_log_when_it_could_not_be_written(
        hook, monkeypatch):
    installed, shown = hook
    monkeypatch.setattr(gui_app, "_append_error_log", lambda _d: None)
    _raise_and_hook(installed)
    assert "written to" not in shown[0]
    assert "ValueError: boom from a slot" in shown[0]
