"""Failures the GUI must survive (#739, #740): errors on worker threads, a
rebuilt canvas, closing a running study, a failing auto-save, Ctrl+C, and an
export that cannot be finished."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import (
    QApplication, QGraphicsLineItem, QGraphicsRectItem)

from raptor.gui import app as gui_app
from raptor.gui.ui import export_files, msgbox, window_support

pytestmark = pytest.mark.gui

MODEL = "tests/golden/TwoBlockRedundancy/input.rbd"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def boxes(monkeypatch):
    shown: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        msgbox, "critical", lambda _w, _t, text, *a, **k: shown.append(
            (text, threading.current_thread() is threading.main_thread())))
    return shown


@pytest.fixture
def win(qapp):
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui.main_window import MainWindow
    w = MainWindow()
    w._load_into_app(load_rbd(MODEL), MODEL)
    yield w
    w._dirty = False
    w.close()


def _wait(pred, seconds=20.0):
    end = time.monotonic() + seconds
    while not pred() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert pred()


# -- uncaught exceptions ------------------------------------------------------

@pytest.fixture
def hooks(qapp, boxes, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(sys, "excepthook", lambda *exc: None)
    monkeypatch.setattr(threading, "excepthook", lambda _args: None)
    gui_app._install_excepthook()
    return boxes


def _fail_on_a_thread(message="boom"):
    def work():
        raise ValueError(message)
    thread = window_support.WorkerThread(target=work)
    thread.start()
    thread.join(10)


def test_a_worker_s_error_is_logged_there_and_shown_on_the_gui_thread(hooks):
    _fail_on_a_thread()
    assert hooks == []                       # not on the worker
    assert "ValueError: boom" in gui_app._error_log_path(
        create=False).read_text(encoding="utf-8")
    _wait(lambda: hooks)
    assert "ValueError: boom" in hooks[0][0] and hooks[0][1]


def test_repeated_errors_open_one_box(hooks):
    for _ in range(20):
        _fail_on_a_thread()
    _wait(lambda: hooks)
    _fail_on_a_thread()                      # and it does not come back
    for _ in range(5):
        QApplication.processEvents()
    assert len(hooks) == 1


def test_an_error_inside_the_event_loop_waits_for_the_slot_to_end(hooks):
    """A box opened from a paint event runs a loop inside the paint."""
    loop = QEventLoop()
    during = []

    def slot():
        try:
            raise ValueError("in a slot")
        except ValueError:
            sys.excepthook(*sys.exc_info())
        during.append(list(hooks))
        QTimer.singleShot(50, loop.quit)
    QTimer.singleShot(0, slot)
    loop.exec()
    assert during == [[]] and len(hooks) == 1


def test_the_hook_is_safe_before_the_application_exists(tmp_path):
    program = ("import sys, threading\n"
               "from raptor.gui.app import _install_excepthook\n"
               "_install_excepthook()\n"
               "def f(): raise ValueError('early')\n"
               "t = threading.Thread(target=f); t.start(); t.join()\n"
               "f()\n")
    done = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True,
        timeout=60, env={**os.environ, "XDG_STATE_HOME": str(tmp_path)})
    assert done.returncode == 1
    (log,) = tmp_path.rglob("errors.log")
    assert log.read_text(encoding="utf-8").count("ValueError: early") == 2


# -- the canvas ---------------------------------------------------------------

def test_no_scene_item_outlives_a_rebuild(win):
    import shiboken6
    view = win._diagram_dock.view
    for name in ("_dep_hover_line", "_connect_ghost", "_arrow_ghost"):
        item = QGraphicsLineItem(0, 0, 5, 5)
        view._scene.addItem(item)
        setattr(view, name, item)
    view._shape_anno_ghost = QGraphicsRectItem(0, 0, 5, 5)
    view._scene.addItem(view._shape_anno_ghost)
    block = next(iter(view._block_items.values()))
    view._drag_primary = block
    view._set_insert_hover(block, "allowed", info=("block", "a", "b"))
    assert view._insert_halos
    del block, item
    view.clear_model()
    dead = [name for name, value in vars(view).items()
            for one in (value if isinstance(value, list) else [value])
            if isinstance(one, shiboken6.Shiboken.Object)
            and not shiboken6.isValid(one)]
    assert dead == []
    view._on_dep_hover(object(), True)
    view._on_dep_hover(object(), False)
    view._drop_connect_ghost()
    view._drop_arrow_ghost()
    view._drop_shape_ghost()


# -- closing a running study --------------------------------------------------

def _blocked_job(win):
    from raptor.gui.ui.analysis_dialog import AnalysisJob
    running, let_go = threading.Event(), threading.Event()
    folder_kept = []

    def work(_ws, _mid, _progress, _abort):
        running.set()
        let_go.wait(20)
        folder_kept.append(os.path.isdir(job._tmp.name))
        return "late"
    job = AnalysisJob(win._rbd, work)
    job.start()
    assert running.wait(20)
    return job, let_go, folder_kept


def test_closing_does_not_wait_and_the_worker_removes_its_folder(win):
    job, let_go, folder_kept = _blocked_job(win)
    folder = job._tmp.name
    started = time.monotonic()
    job.cleanup()
    assert time.monotonic() - started < 1.0
    assert job.abort.is_set() and job.done and job.is_running()
    assert os.path.isdir(folder)
    let_go.set()
    job.wait(20)
    assert folder_kept == [True] and not os.path.exists(folder)
    assert job.result is None               # its window already said Stopped


def test_quitting_ends_the_jobs_without_hanging(win):
    job, let_go, _kept = _blocked_job(win)
    started = time.monotonic()
    window_support.end_jobs(timeout=0.2)    # a worker that will not stop
    assert time.monotonic() - started < 2.0
    let_go.set()
    window_support.end_jobs()
    assert not job.is_running() and not os.path.exists(job._tmp.name)


def test_closing_the_main_window_ends_its_studies(win):
    job, let_go, _kept = _blocked_job(win)
    win._open_whatif_dialog()._job = job
    win._dirty = False
    win.close()
    assert job.abort.is_set()
    let_go.set()
    job.wait(20)
    assert not os.path.exists(job._tmp.name)


# -- auto-save ----------------------------------------------------------------

def test_a_failing_autosave_stays_in_the_status_bar_until_one_works(
        win, monkeypatch, caplog):
    from raptor.gui.ui import autosave_mixin

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")
    win._dirty = True
    with monkeypatch.context() as patch:
        patch.setattr(autosave_mixin.rbds_io, "save_rbds", full)
        win._autosave_tick()
        note = win._autosave_warning
        assert not note.isHidden() and "No space left" in note.toolTip()
        assert "recovery copy" in caplog.text
        win._autosave_tick()
        assert win._autosave_warning is note        # one note a streak
    win._dirty = True
    win._autosave_tick()
    assert note.isHidden()


# -- Ctrl+C -------------------------------------------------------------------

INTERRUPT = """
import os, signal, sys
from PySide6.QtCore import QTimer
import raptor.gui.app as app
from raptor.gui.ui.main_window import MainWindow

def close(self, event, real=MainWindow.closeEvent):
    print("asked", flush=True)
    if sys.argv[1] == "twice":
        os.kill(os.getpid(), signal.SIGINT)
    real(self, event)

MainWindow.closeEvent = close
run = app._run

def interrupted(application):
    QTimer.singleShot(300, lambda: os.kill(os.getpid(), signal.SIGINT))
    return run(application)

app._run = interrupted
app.main(["raptor", "--new"], 0, 0, leave_at_end=True)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("times,code", [("once", 0),
                                        ("twice", -signal.SIGINT)])
def test_ctrl_c_closes_the_window_and_a_second_ends_the_process(
        tmp_path, times, code):
    done = subprocess.run(
        [sys.executable, "-c", INTERRUPT, times], capture_output=True,
        text=True, timeout=120,
        env={**os.environ, "XDG_CONFIG_HOME": str(tmp_path / "config"),
             "XDG_STATE_HOME": str(tmp_path / "state")})
    assert done.returncode == code, done.stderr
    assert done.stdout.count("asked") == 1


# -- exports ------------------------------------------------------------------

def test_a_failed_export_keeps_the_old_file_and_says_so(tmp_path, qapp, boxes):
    target = tmp_path / "out.csv"
    target.write_text("old", encoding="utf-8")

    def write():
        with export_files.replacing(target) as part:
            Path(part).write_text("half", encoding="utf-8")
            raise OSError("disk full")
    assert not export_files.try_export(None, target, write)
    assert target.read_text(encoding="utf-8") == "old"
    assert "disk full" in boxes[0][0] and str(target) in boxes[0][0]
    with pytest.raises(OSError), export_files.qt_file(target) as device:
        device.write(b"half")
        raise OSError("disk full")
    assert target.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes and links")
def test_a_finished_export_keeps_the_mode_and_follows_a_link(tmp_path):
    target = tmp_path / "real.csv"
    target.write_text("old", encoding="utf-8")
    target.chmod(0o640)
    link = tmp_path / "link.csv"
    link.symlink_to(target)
    with export_files.replacing(link) as part:
        assert part.endswith(".csv")
        Path(part).write_text("new", encoding="utf-8")
    assert link.is_symlink() and target.read_text(encoding="utf-8") == "new"
    assert target.stat().st_mode & 0o777 == 0o640


@pytest.mark.parametrize("kind", ["svg", "png", "pdf"])
def test_a_chart_that_cannot_be_written_is_reported(
        qapp, tmp_path, boxes, monkeypatch, kind):
    """The PDF used to be neither written nor missed."""
    from raptor.api.insight.charts import ChartSpec
    from raptor.gui.ui import chart_widget
    chart = chart_widget.ChartWidget()
    chart.set_spec(ChartSpec(kind="bar", title="T"))
    good, bad = tmp_path / f"c.{kind}", tmp_path / f"dir.{kind}"
    bad.mkdir()
    for path in (good, bad):
        monkeypatch.setattr(chart_widget, "ask_chart_path",
                            lambda *_a, path=path: str(path))
        getattr(chart, f"_ask_{kind}")()
    assert good.stat().st_size > 100
    assert len(boxes) == 1 and str(bad) in boxes[0][0]
    assert sorted(tmp_path.iterdir()) == [good, bad]


def test_a_pdf_whose_painter_does_not_open_raises(qapp, tmp_path, monkeypatch):
    from raptor.api.insight.charts import ChartSpec
    from raptor.gui.ui import chart_export

    class Closed(chart_export.QPainter):
        def begin(self, _device):
            return False
    monkeypatch.setattr(chart_export, "QPainter", Closed)
    target = tmp_path / "c.pdf"
    target.write_bytes(b"old")
    monkeypatch.setattr(chart_export, "svg_text", lambda *_a: "<svg/>")
    with pytest.raises(OSError):
        chart_export.save_pdf(ChartSpec(kind="bar", title="T"),
                              str(target), "a4")
    assert target.read_bytes() == b"old"


def test_a_failed_diagram_svg_keeps_the_old_file(win, tmp_path, boxes,
                                                 monkeypatch):
    target = tmp_path / "d.svg"
    win._export_diagram_svg(path=str(target))
    whole = target.read_bytes()
    assert b"</svg>" in whole
    scene = win._diagram_dock.view.scene()

    def fail(*_a, **_k):
        raise RuntimeError("render failed")
    monkeypatch.setattr(scene, "render", fail)
    win._export_diagram_svg(path=str(target))
    assert target.read_bytes() == whole and len(boxes) == 1
    assert list(tmp_path.iterdir()) == [target]
