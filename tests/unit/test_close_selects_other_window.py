"""File > Close with other model windows open closes this window and
brings another forward; the last window still empties to the start page."""
from __future__ import annotations

import shutil
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from raptor.gui import open_models

pytestmark = pytest.mark.gui

SOURCE = "new_docs/models/HospitalPower.rbds"


@pytest.fixture
def wins(monkeypatch, tmp_path):
    monkeypatch.setattr(open_models, "_WINDOWS", [])
    monkeypatch.setattr(open_models, "_KEPT", [])
    monkeypatch.setattr(open_models, "_SERIAL", [0])
    monkeypatch.setattr(open_models, "_ACTIVATED", [0])
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    paths = []
    for name in ("A.rbds", "B.rbds", "C.rbds"):
        p = tmp_path / name
        shutil.copy(SOURCE, p)
        paths.append(str(p))
    w1 = MainWindow()
    w1._load_into_app(load_rbds(paths[0]), paths[0])
    w2 = w1._spawn_window()
    w2._load_into_app(load_rbds(paths[1]), paths[1])
    ns = SimpleNamespace(w1=w1, w2=w2, paths=paths, load=load_rbds)
    yield ns
    for w in list(open_models.windows()):
        w._dirty = False
        w.close()


def _answer(monkeypatch, button):
    """Stub the unsaved-changes box: record each prompt, click `button`."""
    asked = []

    def fake_exec(box):
        asked.append(box.text())
        box.clickedButton = lambda: box.button(button)
        return 0
    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    return asked


def test_close_closes_this_window_and_activates_the_last_used_other(
        wins, monkeypatch):
    w3 = wins.w1._spawn_window()
    w3._load_into_app(wins.load(wins.paths[2]), wins.paths[2])
    # w1 was used more recently than w3; w2 is the one being closed.
    open_models.note_activated(w3)
    open_models.note_activated(wins.w1)
    open_models.note_activated(wins.w2)
    asked = _answer(monkeypatch, QMessageBox.StandardButton.Discard)
    wins.w2._close_current_file()
    assert asked == []                       # clean: no prompt
    assert wins.w2 not in open_models.windows()
    assert wins.w1 in open_models.windows()
    assert w3 in open_models.windows()
    assert open_models.most_recent_other(None) is wins.w1
    assert wins.w1._rbd is not None


def test_dirty_close_prompts_once_then_closes(wins, monkeypatch):
    wins.w2._dirty = True
    asked = _answer(monkeypatch, QMessageBox.StandardButton.Discard)
    wins.w2._close_current_file()
    assert len(asked) == 1
    assert wins.w2 not in open_models.windows()
    assert open_models.windows() == [wins.w1]


def test_dirty_close_cancelled_closes_nothing(wins, monkeypatch):
    wins.w2._dirty = True
    asked = _answer(monkeypatch, QMessageBox.StandardButton.Cancel)
    wins.w2._close_current_file()
    assert len(asked) == 1
    assert open_models.windows() == [wins.w1, wins.w2]
    assert wins.w2._dirty
    assert wins.w2._rbd is not None


def test_last_window_empties_and_shows_the_start_page(wins, monkeypatch):
    wins.w2._dirty = False
    wins.w2._close_current_file()
    assert open_models.windows() == [wins.w1]
    shown = []
    monkeypatch.setattr(wins.w1, "show_start_page",
                        lambda: shown.append(True))
    wins.w1._close_current_file()
    assert open_models.windows() == [wins.w1]
    assert wins.w1._rbd is None and wins.w1._current_file is None
    assert shown == [True]


def test_most_recent_other_without_history_is_the_newest(monkeypatch):
    class W:
        pass
    ws = [W(), W(), W()]
    monkeypatch.setattr(open_models, "windows", lambda: list(ws))
    assert open_models.most_recent_other(ws[2]) is ws[1]
    assert open_models.most_recent_other(ws[0]) is ws[2]
    open_models.note_activated(ws[0])
    assert open_models.most_recent_other(ws[2]) is ws[0]
