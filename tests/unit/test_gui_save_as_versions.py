"""Save As offers to bring a file's versions (and an archive's results)
along; reopening a file still lists its versions."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from raptor.api import history
from raptor.core.history import HistoryStore
from raptor.gui.ui.history_dialog import HistoryDialog

DC1 = Path(__file__).resolve().parents[2] / "new_docs/models/DC1.rbds"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def store(tmp_path, monkeypatch):
    from raptor.api import history as api_history
    store = HistoryStore(tmp_path / "history")
    monkeypatch.setattr(api_history, "default_store", lambda: store)
    return store


@pytest.fixture
def window(qapp, store, monkeypatch):
    from raptor.gui.ui import msgbox, settings
    from raptor.gui.ui.main_window import MainWindow
    settings.set_value("startup/show_start_page", False)
    monkeypatch.setattr(msgbox, "warning", lambda *a, **k: None)
    win = MainWindow()
    yield win
    win._dirty = False
    win.close()


def test_a_reopened_rbds_still_lists_its_versions(window, store, tmp_path):
    source = tmp_path / "plant.rbds"
    source.write_bytes(DC1.read_bytes())
    window._open_path(str(source))
    history.record(source, reason="manual", label="base")
    window._close_current_file()
    window._open_path(str(source))
    assert window._current_file == str(source)
    assert [s.label for s in history.snapshots(window._current_file)] == ["base"]
    dialog = HistoryDialog(window, window._current_file,
                            history.store_for(window._current_file))
    try:
        assert dialog._list.count() == 2      # Current + the version
    finally:
        dialog.deleteLater()


class _FakeFileDialog:
    def __init__(self, path):
        self._path = str(path)

    def selectFile(self, *_a):  # noqa: N802 - Qt's name
        pass

    def exec(self):
        return 1

    def selectedFiles(self):  # noqa: N802
        return [self._path]

    def selectedNameFilter(self):  # noqa: N802
        return ""


def _save_as(window, monkeypatch, new, answer):
    """Save As to *new*; `answer` is what the options dialog returns."""
    from raptor.gui.ui import save_options
    asked = []

    def fake_ask(parent, **kwargs):
        asked.append(kwargs)
        return answer
    monkeypatch.setattr(window, "_make_file_dialog",
                        lambda *a, **k: _FakeFileDialog(new))
    monkeypatch.setattr(save_options, "ask_save_options", fake_ask)
    return window._save_file_as(), asked


def _opened(window, tmp_path, name="plant.rbds"):
    source = tmp_path / name
    source.write_bytes(DC1.read_bytes())
    window._open_path(str(source))
    return source


def test_save_as_rbdz_brings_the_versions_along(window, store, tmp_path,
                                               monkeypatch):
    from raptor.gui.ui.save_options import SaveOptions
    source = _opened(window, tmp_path)
    history.record(source, reason="manual", label="base",
                   description="why")
    new = tmp_path / "plant.rbdz"
    saved, asked = _save_as(window, monkeypatch, new, SaveOptions())
    assert saved and new.is_file()
    assert asked == [{"new_name": "plant.rbdz", "old_name": "plant.rbds",
                      "versions": 1, "results_runs": None,
                      "results_on": False}]
    # An .rbdz keeps its versions inside the file.
    from raptor.core.fileio import rbdz_versions as rv
    inside = rv.list_versions(new)
    assert [(v.label, v.description, v.has_results) for v in inside] == [
        ("base", "why", False)]
    assert rv.read_version_model(new, inside[0].id) == DC1.read_text(
        encoding="utf-8")
    assert [s.label for s in history.snapshots(source)] == ["base"]
    assert "1 version brought along" in window._statusbar.currentMessage()


def test_save_as_can_leave_the_versions_behind(window, store, tmp_path,
                                              monkeypatch):
    from raptor.gui.ui.save_options import SaveOptions
    source = _opened(window, tmp_path)
    history.record(source, reason="manual", label="base")
    new = tmp_path / "renamed.rbds"
    saved, _asked = _save_as(window, monkeypatch, new,
                             SaveOptions(copy_versions=False))
    assert saved and new.is_file()
    assert history.snapshots(new) == []
    assert [s.label for s in history.snapshots(source)] == ["base"]
    assert "brought along" not in window._statusbar.currentMessage()


def test_save_as_asks_nothing_without_versions_or_results(
        window, store, tmp_path, monkeypatch):
    from raptor.gui.ui import save_options
    _opened(window, tmp_path)

    def no_dialog(*_a, **_k):
        raise AssertionError("the Save As options dialog was shown")
    monkeypatch.setattr(save_options, "SaveOptionsDialog", no_dialog)
    new = tmp_path / "plain.rbdz"
    monkeypatch.setattr(window, "_make_file_dialog",
                        lambda *a, **k: _FakeFileDialog(new))
    assert window._save_file_as()
    assert new.is_file()


def test_save_as_to_the_same_file_does_not_ask_about_versions(
        window, store, tmp_path, monkeypatch):
    from raptor.gui.ui import save_options
    source = _opened(window, tmp_path)
    history.record(source, reason="manual", label="base")

    def no_dialog(*_a, **_k):
        raise AssertionError("the Save As options dialog was shown")
    monkeypatch.setattr(save_options, "SaveOptionsDialog", no_dialog)
    monkeypatch.setattr(window, "_make_file_dialog",
                        lambda *a, **k: _FakeFileDialog(source))
    assert window._save_file_as()
    assert [s.label for s in history.snapshots(source)] == ["base"]


def test_cancelling_the_options_writes_nothing(window, store, tmp_path,
                                              monkeypatch):
    source = _opened(window, tmp_path)
    history.record(source, reason="manual", label="base")
    new = tmp_path / "plant.rbdz"
    saved, asked = _save_as(window, monkeypatch, new, None)
    assert not saved and asked
    assert not new.exists()
    assert window._current_file == str(source)
    assert history.snapshots(new) == []


def test_a_failed_copy_warns_and_keeps_the_save(window, store, tmp_path,
                                               monkeypatch):
    from raptor.gui.ui import msgbox
    from raptor.gui.ui.save_options import SaveOptions
    source = _opened(window, tmp_path)
    history.record(source, reason="manual", label="base")
    warned = []
    monkeypatch.setattr(msgbox, "warning",
                        lambda _p, title, text, *a, **k: warned.append(
                            (title, text)))

    def broken(*_a, **_k):
        raise OSError("disk full")
    from raptor.api import history as api_history
    monkeypatch.setattr(api_history, "copy_history", broken)
    # Into an .rbdz the versions are written into the new file.
    from raptor.core.fileio import rbdz_versions as rv
    monkeypatch.setattr(rv, "rewrite_versions", broken)
    new = tmp_path / "plant.rbdz"
    saved, _asked = _save_as(window, monkeypatch, new, SaveOptions())
    assert saved and new.is_file()
    assert warned and warned[0][0] == "Versions not copied"
    assert "disk full" in warned[0][1] and "plant.rbds" in warned[0][1]


def test_the_options_dialog_warns_when_versions_are_left(qapp, tmp_path):
    from PySide6.QtWidgets import QLabel
    from raptor.gui.ui.save_options import SaveOptions, SaveOptionsDialog
    dialog = SaveOptionsDialog(None, new_name="plant.rbdz",
                               old_name="plant.rbds", versions=3,
                               results_runs=1200, results_on=True)
    try:
        assert dialog.windowTitle() == "Save Options"
        assert dialog.findChild(QLabel, "SaveOptionsHeading").text() == (
            "Options for saving plant.rbdz")
        assert dialog.versions_box.text() == (
            "Bring the 3 saved versions of plant.rbds to plant.rbdz")
        # The file's setting; it starts as the open file has it.
        assert dialog.results_box.text() == (
            "Save results in this file (1,200 runs on screen)")
        assert dialog.options() == SaveOptions(True, True)
        assert dialog.versions_warning.isHidden()
        dialog.versions_box.setChecked(False)
        assert not dialog.versions_warning.isHidden()
        assert "plant.rbdz will start with no versions" in \
            dialog.versions_warning.text()
        dialog.results_box.setChecked(False)
        assert not dialog.results_hint.isHidden()
        assert dialog.options() == SaveOptions(False, False)
    finally:
        dialog.deleteLater()


def test_the_options_dialog_uses_the_singular(qapp):
    from raptor.gui.ui.save_options import SaveOptionsDialog
    dialog = SaveOptionsDialog(None, new_name="b.rbds", old_name="a.rbds",
                               versions=1, results_runs=None)
    try:
        assert dialog.versions_box.text() == (
            "Bring the 1 saved version of a.rbds to b.rbds")
        assert dialog.results_box is None
    finally:
        dialog.deleteLater()


def test_save_as_between_archives_lists_each_version_once(
        window, store, tmp_path, monkeypatch):
    """rbds -> rbdz (state-dir versions) and rbdz -> rbdz (in-file
    versions): every version appears exactly once, bytes unchanged."""
    from raptor.core.fileio import rbdz_versions as rv
    from raptor.gui.ui.save_options import SaveOptions
    source = _opened(window, tmp_path)
    history.record(source, reason="manual", label="one")
    history.record(source, reason="manual", label="two",
                   data=DC1.read_bytes() + b"\n")
    first = tmp_path / "first.rbdz"
    saved, _ = _save_as(window, monkeypatch, first, SaveOptions())
    assert saved
    versions = rv.list_versions(first)
    assert sorted(v.label for v in versions) == ["one", "two"]
    original = {v.id: rv.read_version_model(first, v.id) for v in versions}
    assert len({v.id for v in versions}) == 2

    second = tmp_path / "second.rbdz"
    saved, _ = _save_as(window, monkeypatch, second, SaveOptions())
    assert saved and window._current_file == str(second)
    copied = rv.list_versions(second)
    assert sorted(v.label for v in copied) == ["one", "two"]
    assert {v.id for v in copied} == set(original)
    assert len(copied) == 2
    for v in copied:
        assert rv.read_version_model(second, v.id) == original[v.id]
        assert (v.saved_at, v.label) == next(
            (o.saved_at, o.label) for o in versions if o.id == v.id)
