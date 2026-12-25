"""Every worker thread of the GUI runs with cyclic GC off (#726): a
collection on a worker can destroy Qt widgets the GUI thread owns."""
from __future__ import annotations

import ast
import gc
import threading
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import QApplication

from raptor.gui.ui.window_support import (
    WorkerQThread, WorkerRunnable, WorkerThread)

pytestmark = pytest.mark.gui


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


GUI = Path(__file__).resolve().parents[2] / "raptor" / "gui"
HELPER = GUI / "ui" / "window_support.py"
#: Names that start a thread. `QThreadPool` runs a bare callable too, so
#: only `chart_jobs`, which hands it `WorkerRunnable`s, may use it.
BARE = {"Thread", "QThread", "QRunnable", "ThreadPoolExecutor", "ThreadPool",
        "start_new_thread", "start_joinable_thread", "QtConcurrent",
        "QThreadPool"}
BARE_THREADING = {"Timer"}


def _bare_threads(source: str) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            names = [a.name for a in node.names]
            banned = BARE | (BARE_THREADING if node.module == "threading"
                             else set())
        elif isinstance(node, ast.Attribute):
            names = [node.attr]
            of_threading = (isinstance(node.value, ast.Name)
                            and node.value.id == "threading")
            banned = BARE | (BARE_THREADING if of_threading else set())
        else:
            continue
        found += [(node.lineno, n) for n in names if n in banned]
    return found


def test_the_gui_starts_no_bare_thread():
    bad = []
    for path in sorted(GUI.rglob("*.py")):
        if path == HELPER:
            continue
        rel = path.relative_to(GUI).as_posix()
        bad += [f"{rel}:{line} {name}"
                for line, name in _bare_threads(path.read_text("utf-8"))
                if (rel, name) != ("ui/chart_jobs.py", "QThreadPool")]
    assert not bad, ("use WorkerThread, WorkerQThread or WorkerRunnable from "
                     "window_support, which hold off the cyclic GC:\n  "
                     + "\n  ".join(bad))


@pytest.mark.parametrize("source", [
    "import threading\nthreading.Thread(target=f)",
    "import threading as t\nt.Thread(target=f)",
    "from threading import Thread",
    "import threading\nthreading.Timer(1, f)",
    "from PySide6.QtCore import QThread",
    "from PySide6 import QtCore\nclass J(QtCore.QRunnable): pass",
    "from concurrent.futures import ThreadPoolExecutor",
])
def test_the_check_sees_each_way_to_start_a_thread(source):
    assert _bare_threads(source)


def _run_python(work):
    thread = WorkerThread(target=work, daemon=True)
    thread.start()
    thread.join(10)


def _run_qthread(work):
    class Job(WorkerQThread):
        def work(self):
            work()
    job = Job()
    job.start()
    assert job.wait(10_000)


def _run_runnable(work):
    class Job(WorkerRunnable):
        def work(self):
            work()
    pool = QThreadPool()
    pool.start(Job())
    assert pool.waitForDone(10_000)


@pytest.mark.parametrize("run", [_run_python, _run_qthread, _run_runnable])
def test_gc_is_off_inside_a_worker_and_back_on_after(qapp, run):
    seen = []
    assert gc.isenabled()
    run(lambda: seen.append((gc.isenabled(), threading.get_ident())))
    assert seen[0][0] is False and seen[0][1] != threading.get_ident()
    assert gc.isenabled()


def test_gc_comes_back_when_a_worker_raises(monkeypatch):
    raised = []
    monkeypatch.setattr(threading, "excepthook",
                        lambda args: raised.append(args.exc_type))

    def broken():
        assert not gc.isenabled()
        raise RuntimeError("boom")

    _run_python(broken)
    assert raised == [RuntimeError]
    assert gc.isenabled()


def test_overlapping_workers_keep_gc_off_until_the_last_ends():
    go = [threading.Event(), threading.Event()]
    started = [threading.Event(), threading.Event()]

    def body(i):
        started[i].set()
        assert go[i].wait(10)

    workers = [WorkerThread(target=body, args=(i,), daemon=True)
               for i in (0, 1)]
    for worker, ready in zip(workers, started, strict=True):
        worker.start()
        assert ready.wait(10)
    go[0].set()
    workers[0].join(10)
    try:
        assert not gc.isenabled(), "the first worker's end let GC back in"
    finally:
        go[1].set()
        workers[1].join(10)
    assert gc.isenabled()


def test_the_application_s_jobs_run_guarded(qapp):
    """The two the crash was reproduced through."""
    from raptor.gui.ui.analysis_dialog import AnalysisJob
    from raptor.gui.ui.save_progress import WorkerJob
    seen = []
    job = WorkerJob(lambda _progress: seen.append(gc.isenabled()))
    job.start()
    assert job.wait(10_000) and job.error is None
    from raptor.core.fileio.rbd import load_rbd
    analysis = AnalysisJob(
        load_rbd("tests/golden/TwoBlockRedundancy/input.rbd"),
        lambda *_: seen.append(gc.isenabled()))
    analysis.start()
    analysis.wait(60)
    analysis.cleanup()
    assert analysis.error is None
    assert seen == [False, False]
    assert gc.isenabled()


def test_the_gui_thread_collects_while_a_worker_holds_gc_off(qapp, monkeypatch):
    """Or a study of many runs would keep every run's cycles until it ends."""
    from raptor.gui.ui import window_support
    monkeypatch.setattr(window_support, "_GC_COLLECT_AFTER", 1000)
    assert not window_support.collect_for_workers(), "GC is on: not needed"
    ready, go = threading.Event(), threading.Event()

    def body():
        for _ in range(5000):
            cycle: list = []
            cycle.append(cycle)
        ready.set()
        assert go.wait(10)

    worker = WorkerThread(target=body, daemon=True)
    worker.start()
    try:
        assert ready.wait(10)
        assert window_support.collect_for_workers()
        assert not window_support.collect_for_workers(), "nothing new to free"
        assert not gc.isenabled(), "the worker is still guarded"
    finally:
        go.set()
        worker.join(10)
