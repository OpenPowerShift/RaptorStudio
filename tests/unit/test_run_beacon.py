"""A run's progress outside its window: the title, the taskbar, notifications."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMainWindow, QProgressBar

from raptor.gui import taskbar
from raptor.gui.ui import run_beacon, settings
from raptor.gui.ui.run_beacon import RunBeacon

from tests.unit.test_driver_pass import _window
from tests.unit.test_partial_results_gui import (  # noqa: F401 - fixtures
    RUNS, _close, _finish, _wait, no_throttle, qapp,
)


class _Button(taskbar.Taskbar):
    def __init__(self):
        self.log = []

    def show(self, percent, state=taskbar.RUNNING):
        self.log.append((percent, state))

    def clear(self):
        self.log.append(None)


class _Notes:
    def __init__(self):
        self.sent = []

    def send(self, title, body, *, problem=False):
        self.sent.append((title, body, problem))


class _Window(QMainWindow):
    def setWindowTitle(self, title):  # noqa: N802
        beacon = getattr(self, "beacon", None)
        super().setWindowTitle(title if beacon is None else beacon.title(title))


@pytest.fixture
def run(qapp):                                              # noqa: F811
    """A window with a bar and a beacon, a run begun and under way."""
    win = _Window()
    win.setWindowTitle("RAPTOR Studio — WindFarm7.rbds*")
    win.bar = QProgressBar(win)
    win.bar.setRange(0, 100)
    win.bar.setValue(100)                                   # left by the last run
    win.beacon = RunBeacon(win, win.bar, button=_Button(), notifier=_Notes())
    win._run_in_progress = True
    win.beacon.begin()
    win.bar.setValue(0)
    yield win
    win.beacon._timer.stop()
    win.deleteLater()


def test_the_title_leads_with_the_progress_and_the_model(run):
    run.bar.setValue(43)
    run.beacon.note_eta("≈ 12 min left")
    run.beacon.refresh()
    assert run.windowTitle() == "43% · ≈ 12 min left · WindFarm7.rbds* — RAPTOR Studio"
    # saving the model meanwhile keeps the progress
    run.setWindowTitle("RAPTOR Studio — WindFarm7.rbds")
    assert run.windowTitle() == "43% · ≈ 12 min left · WindFarm7.rbds — RAPTOR Studio"
    run._run_in_progress = False
    run.beacon.refresh()
    assert run.windowTitle() == "RAPTOR Studio — WindFarm7.rbds"
    assert run.beacon._button.log[-1] is None


def test_an_unchanged_state_is_written_once(run):
    run.bar.setValue(10)
    count = len(run.beacon._button.log)
    for _ in range(5):
        run.beacon.refresh()
    assert len(run.beacon._button.log) == count


def test_the_work_after_the_runs_never_reads_as_going_back(run):
    run.bar.setValue(98)
    run.bar.setValue(3)                                     # "Processing results 3 %"
    assert run.windowTitle().startswith("Preparing results · WindFarm7")
    run.bar.setValue(99)
    assert run.windowTitle().startswith("Preparing results · ")
    assert run.beacon._button.log[-1] == (100, taskbar.BUSY)


def test_paused_stopping_and_importance_are_named(run):
    run.bar.setValue(43)
    run._bg_state = {"paused": True}
    run.beacon.refresh()
    assert run.windowTitle().startswith("Paused at 43% · ")
    assert run.beacon._button.log[-1] == (43, taskbar.PAUSED)
    run._bg_state = {"paused": True, "stopping": True}
    run.beacon.refresh()
    assert run.windowTitle().startswith("Stopping · ")
    run._bg_state = {}
    run._importance_running = True
    run.bar.setValue(7)
    run.beacon.refresh()
    assert run.windowTitle().startswith("Importance 7% · ")
    run._importance_running = False


def _away(monkeypatch, away=True):
    monkeypatch.setattr(QApplication, "activeWindow",
                        staticmethod(lambda: None if away else object()))


def test_a_finished_run_tells_a_user_who_is_elsewhere(run, monkeypatch):
    _away(monkeypatch)
    run.beacon._started -= 60
    run.beacon.completed(10000, "97.2 %")
    assert run.beacon._notifier.sent == [
        ("WindFarm7.rbds: 10,000 runs finished", "Availability 97.2 %", False)]
    assert run.windowTitle() == "RAPTOR Studio — WindFarm7.rbds*"


@pytest.mark.parametrize("why", ["looking", "short", "switched off"])
def test_no_notification_when(run, monkeypatch, why):
    _away(monkeypatch, away=why != "looking")
    if why != "short":
        run.beacon._started -= 60
    monkeypatch.setattr(settings, "get_bool", lambda key, default=False: (
        why != "switched off" if key == run_beacon.SETTING else default))
    run.beacon.completed(10, "97.2 %")
    assert run.beacon._notifier.sent == []


def test_a_failure_stays_on_the_button_until_the_user_is_back(run, monkeypatch):
    from PySide6.QtCore import QEvent
    _away(monkeypatch)
    run.beacon.failed()
    assert run.beacon._notifier.sent == [("WindFarm7.rbds: the run failed", "", True)]
    assert run.beacon._button.log[-1] == (100, taskbar.FAILED)
    QApplication.sendEvent(run, QEvent(QEvent.Type.WindowActivate))
    assert run.beacon._button.log[-1] is None


def test_a_question_reaches_a_user_who_is_elsewhere(run, monkeypatch):
    _away(monkeypatch)
    run.beacon.needs_answer("a run did not finish normally")
    (title, body, problem), = run.beacon._notifier.sent
    assert title.startswith("WindFarm7.rbds: ") and "waiting" in body and problem


def test_a_real_batch_drives_it_from_start_to_end(
        qapp, no_throttle, monkeypatch):                    # noqa: F811
    _away(monkeypatch)
    monkeypatch.setattr(run_beacon, "WORTH_TELLING", 0.0)
    win = _window(qapp)
    beacon = win._run_beacon
    beacon._button, beacon._notifier = _Button(), _Notes()
    plain = win.windowTitle()
    titles = []
    beacon._timer.timeout.connect(lambda: titles.append(win.windowTitle()))
    beacon._timer.setInterval(5)
    try:
        win._start_background_run(RUNS)
        _finish(win, qapp)
        assert any("%" in t.split(" · ")[0] for t in titles)
        assert win.windowTitle() == plain and beacon._button.log[-1] is None
        (title, body, problem), = beacon._notifier.sent
        assert f"{RUNS} runs finished" in title and not problem
        assert body.startswith("Availability ") and body.endswith(" %")
        # A second one starts from nothing, not from the first's 100 %.
        beacon._button.log.clear()
        win._start_background_run(RUNS)
        beacon.refresh()
        assert beacon._button.log[0] == (0, taskbar.RUNNING)
        _finish(win, qapp)
    finally:
        _close(win, qapp)


def test_a_broken_taskbar_is_dropped_without_a_word(caplog):
    class Broken(taskbar.Taskbar):
        calls = 0

        def show(self, percent, state=taskbar.RUNNING):
            Broken.calls += 1
            raise OSError("no")
    safe = taskbar.SafeTaskbar(Broken())
    safe.show(1)
    safe.show(2)
    safe.clear()
    assert Broken.calls == 1 and len(caplog.records) == 1


def test_a_test_run_never_touches_the_desktop(qapp, monkeypatch):        # noqa: F811
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_k: pytest.fail("sent"))
    assert type(taskbar.taskbar_for(None)) is taskbar.Taskbar
    taskbar.Notifier(None).send("a", "b")


def test_a_notification_is_plain_text(monkeypatch):
    sent = []
    monkeypatch.setattr(taskbar.sys, "platform", "linux")
    monkeypatch.setattr(taskbar.shutil, "which", lambda _n: "/usr/bin/notify-send")
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **_k: sent.append(cmd))
    assert taskbar.Notifier._notify_send("-x", "A<B & C", False)
    assert sent[0][-3:] == ["--", "-x", "A&lt;B &amp; C"]


def test_a_system_program_gets_the_systems_own_libraries(monkeypatch):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/raptor/_internal")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    assert taskbar._system_env()["LD_LIBRARY_PATH"] == "/opt/raptor/_internal"
    monkeypatch.setattr(taskbar.sys, "frozen", True, raising=False)
    assert "LD_LIBRARY_PATH" not in taskbar._system_env()
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/local/lib")
    assert taskbar._system_env()["LD_LIBRARY_PATH"] == "/usr/local/lib"


# ---- the systems' own interfaces ------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_accepts_every_state():
    import ctypes
    user32 = ctypes.windll.user32
    user32.CreateWindowExW.restype = ctypes.c_void_p
    hwnd = user32.CreateWindowExW(0, "STATIC", "t", 0x10CF0000, 0, 0, 90, 90,
                                  None, None, None, None)
    assert hwnd
    button = taskbar.WindowsTaskbar(hwnd)                   # raises on an error code
    for state in (taskbar.RUNNING, taskbar.PAUSED, taskbar.BUSY, taskbar.FAILED):
        button.show(43, state)
    button.clear()
    user32.DestroyWindow(ctypes.c_void_p(hwnd))


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_the_dock_badge_says_the_percentage():
    dock = taskbar.DockTaskbar()
    dock.show(43)
    assert dock.badge() == "43%"
    dock.show(43, taskbar.BUSY)
    assert dock.badge() == "…"
    dock.clear()
    assert dock.badge() == ""
