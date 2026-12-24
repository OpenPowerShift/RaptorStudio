"""Closing the program ends its process at once: a long batch's results are
not freed object by object, but what must happen on the way out still does."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

pytest.importorskip("PySide6")

PROGRAM = """
import atexit, sys, threading, time
from pathlib import Path
from PySide6.QtCore import QTimer
import raptor.gui.app as app
from raptor.gui.ui.main_window import MainWindow

out = Path(sys.argv[1])

class Result:
    def __del__(self):
        (out / "freed").touch()

def write():
    time.sleep(0.5)
    (out / "written").touch()

def quit_with_results():
    from PySide6.QtWidgets import QApplication
    window = next(w for w in QApplication.topLevelWidgets()
                  if isinstance(w, MainWindow))
    window.kept = Result()
    threading.Thread(target=write).start()
    print("closing")
    QTimer.singleShot(0, QApplication.quit)

atexit.register(lambda: (out / "tidied").touch())
run = app._run

def run_then_quit(application):             # a timer needs the application
    QTimer.singleShot(500, quit_with_results)
    return run(application)

app._run = run_then_quit
app.main(["raptor", "--new"], 0, 0, leave_at_end=LEAVE)
print("returned")
"""


@pytest.mark.parametrize("leave", [True, False])
def test_the_process_ends_without_freeing_the_results(tmp_path, leave):
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen",
           "XDG_CONFIG_HOME": str(tmp_path / "config")}
    done = subprocess.run(
        [sys.executable, "-c", PROGRAM.replace("LEAVE", str(leave)), str(tmp_path)],
        env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "closing" in done.stdout                 # flushed
    assert ("returned" in done.stdout) is not leave
    # a thread still writing is waited for, and the exit functions run
    assert (tmp_path / "written").exists() and (tmp_path / "tidied").exists()
    assert (tmp_path / "freed").exists() is not leave
