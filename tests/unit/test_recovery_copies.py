"""Crash-recovery copies survive until the user saves or discards them
(#727), and two running programs do not touch each other's (#728)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import MethodType

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QMessageBox

from raptor.gui import open_models, recovery

pytestmark = pytest.mark.gui


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "new_docs" / "models" / "Bakery1.rbds"
OTHER = ROOT / "new_docs" / "models" / "WaterTreatment.rbds"

#: Another running program: writes one copy, says so, then waits.
PROGRAM = """
import shutil, sys
from pathlib import Path
from raptor.gui import recovery
own = recovery.copy_path(Path(sys.argv[1]), 1)
shutil.copy(sys.argv[2], own)
print(own.name, flush=True)
sys.stdin.read()
"""


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "recovery"
    path.mkdir()
    monkeypatch.setattr("raptor.gui.state_dir.state_dir", lambda *_: path)
    monkeypatch.setattr(recovery, "_SESSIONS", {})
    yield path
    recovery._release()


@pytest.fixture
def new_window(folder, original_recovery_path, monkeypatch, qapp):
    """Builds a first window, as a new launch does."""
    from raptor.gui.ui.main_window import MainWindow
    monkeypatch.setattr(MainWindow, "_recovery_path", original_recovery_path)

    def build():
        monkeypatch.setattr(open_models, "_WINDOWS", [])
        monkeypatch.setattr(open_models, "_KEPT", [])
        monkeypatch.setattr(open_models, "_SERIAL", [0])
        # A new launch is a new process: it holds none of the old locks.
        recovery._release()
        win = MainWindow()
        assert isinstance(win._recovery_path, MethodType)
        return win
    yield build
    for w in list(open_models.windows()):
        w._dirty = False
        w._undo_stack.setClean()
        w.close()


@pytest.fixture
def other_program(folder):
    started = []

    def start():
        proc = subprocess.Popen(
            [sys.executable, "-c", PROGRAM, str(folder), str(MODEL)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            env={**os.environ, "PYTHONPATH": str(ROOT)})
        started.append(proc)
        return proc, folder / proc.stdout.readline().strip()
    yield start
    for proc in started:
        proc.kill()
        proc.communicate(timeout=30)


def _answer(monkeypatch, answer):
    asked = []

    def question_box(_parent, _title, text, **_kw):
        asked.append(text)
        return answer
    monkeypatch.setattr("raptor.gui.ui.dialogs.question_box", question_box)
    return asked


def _close_prompt(monkeypatch, button):
    """Answer the unsaved-changes question with `button`; the times asked."""
    asked = []

    def run(box):
        asked.append(box.text())
        box.button(button).click()
        return 0
    monkeypatch.setattr(QMessageBox, "exec", run)
    return asked


def _copies(folder):
    return sorted(folder.glob("*.rbds"))


# -- #727: only a saved or discarded model loses its copy -----------------

def test_a_recovered_model_is_unsaved_and_asks_before_it_goes(
        new_window, folder, monkeypatch):
    shutil.copy(MODEL, folder / "unsaved_recovery.rbds")
    _answer(monkeypatch, True)
    win = new_window()
    win._check_recovery()
    assert win._rbd is not None and win._current_file is None
    assert win._has_unsaved_changes() and "*" in win.windowTitle()
    assert _copies(folder) == [Path(win._recovery_path())]

    asked = _close_prompt(monkeypatch, QMessageBox.StandardButton.Cancel)
    assert not win.close()
    assert len(asked) == 1 and len(_copies(folder)) == 1

    _close_prompt(monkeypatch, QMessageBox.StandardButton.Discard)
    assert win.close()
    assert _copies(folder) == [], "discarded knowingly"


def test_undo_back_to_the_recovered_state_is_still_unsaved(
        new_window, folder, monkeypatch):
    from PySide6.QtGui import QUndoCommand
    shutil.copy(MODEL, folder / "unsaved_recovery.rbds")
    _answer(monkeypatch, True)
    win = new_window()
    win._check_recovery()
    win._undo_stack.push(QUndoCommand("edit"))
    win._undo_stack.undo()
    assert win._has_unsaved_changes()


def test_a_recovered_model_that_is_saved_drops_its_copy(
        new_window, folder, monkeypatch, tmp_path):
    shutil.copy(MODEL, folder / "unsaved_recovery.rbds")
    _answer(monkeypatch, True)
    win = new_window()
    win._check_recovery()
    win._current_file = str(tmp_path / "kept.rbds")
    assert win._save_file() and not win._has_unsaved_changes()
    assert win.close()
    assert _copies(folder) == [] and (tmp_path / "kept.rbds").exists()


def test_not_now_keeps_the_copies_for_the_next_launch(
        new_window, folder, monkeypatch):
    from raptor.core.fileio.rbds import load_rbds
    old = folder / "unsaved_recovery.rbds"
    shutil.copy(MODEL, old)
    before = old.read_bytes()
    asked = _answer(monkeypatch, False)
    win = new_window()
    win._check_recovery()
    # An autosave of this session's own work goes to a file of its own.
    win._load_into_app(load_rbds(str(OTHER)), None)
    win._dirty = True
    win._autosave_tick()
    assert len(_copies(folder)) == 2 and old.read_bytes() == before
    _close_prompt(monkeypatch, QMessageBox.StandardButton.Discard)
    assert win.close()
    assert _copies(folder) == [old] and old.read_bytes() == before

    new_window()._check_recovery()
    assert len(asked) == 2 and str(old) in asked[1]


def test_an_unreadable_copy_is_reported_and_kept(
        new_window, folder, monkeypatch):
    bad = folder / "unsaved_recovery.rbds"
    bad.write_text("not a model")
    _answer(monkeypatch, True)
    told = []
    monkeypatch.setattr("raptor.gui.ui.msgbox.critical",
                        lambda *a, **_k: told.append(a[2]))
    win = new_window()
    win._check_recovery()
    assert len(told) == 1 and str(bad) in told[0]
    assert win.close() and _copies(folder) == [bad]


def test_copies_piling_up_are_mentioned_even_beside_an_open_model(
        new_window, folder, monkeypatch):
    from raptor.core.fileio.rbds import load_rbds
    asked = _answer(monkeypatch, False)
    win = new_window()
    win._load_into_app(load_rbds(str(OTHER)), None)
    limit = win._RECOVERY_QUIET_LIMIT
    for n in range(2, limit + 2):
        (folder / f"unsaved_recovery-{n}.rbds").write_text("x")
    win._check_recovery()
    assert asked == []
    (folder / "unsaved_recovery.rbds").write_text("x")
    win._check_recovery()
    assert len(asked) == 1 and asked[0].startswith(f"{limit + 1} ")
    assert asked[0].count(".rbds") == limit and asked[0].endswith("…")
    assert len(_copies(folder)) == limit + 1


# -- #728: two running programs -------------------------------------------

def test_a_running_program_s_copy_is_neither_offered_nor_touched(
        new_window, folder, monkeypatch, other_program):
    _proc, theirs = other_program()
    asked = _answer(monkeypatch, True)
    win = new_window()
    win._check_recovery()
    assert asked == [] and win._rbd is None
    mine = Path(win._recovery_path())
    assert mine != theirs
    shutil.copy(OTHER, mine)
    assert win.close()
    assert _copies(folder) == [theirs]
    assert theirs.read_bytes() == MODEL.read_bytes()


def test_a_killed_program_s_copy_is_offered(
        new_window, folder, monkeypatch, other_program):
    proc, theirs = other_program()
    assert recovery.leftover_copies(folder) == []
    proc.kill()                                       # the lock file stays
    proc.wait(30)
    assert len(list(folder.glob("*.lock"))) == 1
    asked = _answer(monkeypatch, True)
    win = new_window()
    win._check_recovery()
    assert len(asked) == 1 and str(theirs) in asked[0]
    assert win._rbd is not None and win._has_unsaved_changes()
    # Now this program's own: another launch must not offer it again.
    assert _copies(folder) == [Path(win._recovery_path())]
    assert recovery.leftover_copies(folder) == []


def test_a_normal_exit_removes_the_lock(folder, other_program):
    proc, theirs = other_program()
    theirs.unlink()
    proc.stdin.close()
    assert proc.wait(30) == 0
    assert list(folder.iterdir()) == []


# -- names and locks ------------------------------------------------------

def test_copies_of_older_releases_are_found(folder):
    names = {"unsaved_recovery.rbds", "unsaved_recovery-2.rbds",
             "unsaved_recovery-13.rbds"}
    for name in names:
        (folder / name).write_text("x")
    recovery.copy_path(folder, 1).write_text("own")
    assert {p.name for p in recovery.leftover_copies(folder)} == names


def test_newest_copy_first_and_old_locks_tidied(folder):
    for n, name in enumerate(("unsaved_recovery.rbds",
                              "unsaved_recovery-2.rbds")):
        (folder / name).write_text("x")
        os.utime(folder / name, (1000 + n, 1000 + n))
    orphan = folder / f"unsaved_recovery-{'a' * 32}.lock"
    orphan.touch()
    recovery.copy_path(folder, 1)
    assert [p.name for p in recovery.leftover_copies(folder)] == [
        "unsaved_recovery-2.rbds", "unsaved_recovery.rbds"]
    assert not orphan.exists()
    assert len(list(folder.glob("*.lock"))) == 1, "this program's own"


def test_adopting_never_overwrites_a_copy(folder):
    a, b = folder / "a.rbds", folder / "b.rbds"
    a.write_text("a")
    b.write_text("b")
    recovery.adopt(a, b)
    assert (a.read_text(), b.read_text()) == ("a", "b")


def test_a_folder_that_cannot_lock_still_gets_a_copy(folder, monkeypatch):
    def refuse(_handle):
        raise OSError("no locks available")
    monkeypatch.setattr(recovery, "_lock", refuse)
    path = recovery.copy_path(folder, 1)
    assert path == recovery.copy_path(folder, 1)
    path.write_text("x")
    assert recovery.leftover_copies(folder) == [], "its own copy"
