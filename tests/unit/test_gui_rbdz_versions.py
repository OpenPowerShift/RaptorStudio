"""Versions inside an `.rbdz`, from the window: Save Version, restore,
delete a version or its results (clean and dirty documents), the
"Before restore" cap, moving versions kept on this computer into the file,
Save As across formats and Remove Results with the versions' results.
Every dialog is answered by a stub."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from raptor.core.engine.runner import run_simulation_with_reports  # noqa: E402
from raptor.core.fileio import rbds as rbds_io  # noqa: E402
from raptor.core.fileio import rbdz  # noqa: E402
from raptor.core.fileio import rbdz_versions as rv  # noqa: E402
from raptor.core.fileio.rbd import load_rbd  # noqa: E402
from raptor.gui.ui.results import ResultsDock  # noqa: E402
from raptor.gui.ui.save_version_dialog import SaveVersionChoice  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURE = os.path.join(REPO, "tests/golden/TwoBlockRedundancy/input.rbd")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _run(runs: int):
    rbd = load_rbd(FIXTURE)
    report_data: list = []
    logs, eor, fin = run_simulation_with_reports(
        rbd, num_runs=runs, date="fixed", report_sink=report_data)
    return logs, eor, fin, report_data


@pytest.fixture(scope="module")
def two_runs(qapp):
    logs, eor, fin, report_data = _run(2)
    live = ResultsDock()
    live.set_results(logs, eor, fin, report_data=report_data, units="hours",
                     rbd=load_rbd(FIXTURE))
    return live


@pytest.fixture
def store(tmp_path, monkeypatch):
    import raptor.api.history as api_history
    from raptor.core.history import HistoryStore
    store = HistoryStore(tmp_path / "history")
    monkeypatch.setattr(api_history, "default_store", lambda: store)
    return store


@pytest.fixture
def make_window(qapp, store, monkeypatch):
    from raptor.gui.ui import msgbox, settings
    from raptor.gui.ui.main_window import MainWindow
    settings.set_value("startup/show_start_page", False)
    errors: list = []
    monkeypatch.setattr(msgbox, "critical",
                        lambda *a, **k: errors.append(a[1:3]))
    monkeypatch.setattr(msgbox, "warning", lambda *a, **k: None)
    made: list = []

    def make():
        win = MainWindow()
        win._test_errors = errors
        made.append(win)
        return win
    yield make
    for win in made:
        win._dirty = False
        win.close()


@pytest.fixture
def answers(monkeypatch):
    """`question_box` answers popped in order (True when the list runs out);
    the questions asked are recorded."""
    from raptor.gui.ui import dialogs
    queue: list = []
    asked: list = []

    def answer(*a, **k):
        asked.append((a[1], a[2], k.get("yes_text")))
        return queue.pop(0) if queue else True
    monkeypatch.setattr(dialogs, "question_box", answer)
    return queue, asked


def _model_text() -> str:
    return rbds_io.render_for_save(load_rbd(FIXTURE))


def _archive(tmp_path, live=None, name="plant.rbdz"):
    path = tmp_path / name
    rbdz.write_archive(path, _model_text(),
                       results=live.archive_payload() if live else None)
    return path


def _new_run(win, runs=1):
    _logs, eor, fin, report_data = _run(runs)
    win._results.set_results([], eor, fin, report_data=report_data,
                             units="hours", rbd=win._rbd)


def _edit(win) -> None:
    """A real model edit: the system name, through the model."""
    win._rbd.project_meta = {**(win._rbd.project_meta or {}),
                             "name": "Edited"}
    win._mark_dirty()


def _ask(monkeypatch, choice):
    from raptor.gui.ui import save_version_dialog
    seen: list = []

    def ask(_parent, **kwargs):
        seen.append(kwargs)
        return choice
    monkeypatch.setattr(save_version_dialog, "ask_save_version", ask)
    return seen


def _versions(path):
    return rv.list_versions(path)


# -- Save Version ------------------------------------------------------------

def test_save_version_with_the_results_on_screen(make_window, tmp_path,
                                                 two_runs, monkeypatch):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    seen = _ask(monkeypatch, SaveVersionChoice("base", "why", True))
    dialog = win._history_dialog()
    try:
        assert dialog._in_file
        dialog._snapshot_now()
        assert seen == [{"file_name": "plant.rbdz", "runs": 2,
                         "size_text": seen[0]["size_text"],
                         "default_include": True, "dirty": False}]
        assert seen[0]["size_text"].endswith(("KB", "MB"))
        versions = _versions(path)
        assert [(v.label, v.description, v.has_results)
                for v in versions] == [("base", "why", True)]
        # The list shows it, selected, with its results.
        assert dialog._selected_snapshot().id == versions[0].id
        assert "with results" in dialog._list.currentItem().text()
        assert dialog._delete_results_btn.isEnabled()
    finally:
        dialog.deleteLater()
    # The file still holds its own results, and nothing is left unsaved.
    assert rbdz.read_archive(path).results
    assert win._dirty is False
    files = rv.extract_version_results(path, versions[0].id, tmp_path / "v")
    assert set(files) >= {"summary.json", "per_run.json"}


def test_save_version_of_a_dirty_document_saves_the_file(
        make_window, tmp_path, monkeypatch):
    win = make_window()
    path = _archive(tmp_path)
    win._open_path(str(path))
    _edit(win)
    seen = _ask(monkeypatch, SaveVersionChoice("edited", "", False))
    dialog = win._history_dialog()
    try:
        dialog._snapshot_now()
    finally:
        dialog.deleteLater()
    assert seen[0]["dirty"] is True and seen[0]["runs"] == 0
    assert win._dirty is False
    saved = rbdz.read_archive(path).model_text
    assert '"Edited"' in saved
    (version,) = _versions(path)
    assert not version.has_results
    assert rv.read_version_model(path, version.id) == saved


def test_cancelling_save_version_writes_nothing(make_window, tmp_path,
                                               monkeypatch):
    win = make_window()
    path = _archive(tmp_path)
    win._open_path(str(path))
    before = path.read_bytes()
    _ask(monkeypatch, None)
    dialog = win._history_dialog()
    try:
        dialog._snapshot_now()
    finally:
        dialog.deleteLater()
    assert path.read_bytes() == before
    assert win._pending_version_edits is None


def test_a_failed_save_does_not_leave_the_version_queued(
        make_window, tmp_path, monkeypatch):
    win = make_window()
    path = _archive(tmp_path)
    win._open_path(str(path))
    monkeypatch.setattr(win, "_write_model", lambda _p: False)
    assert win._save_version_in_file("x", "", False) is None
    assert win._pending_version_edits is None
    assert _versions(path) == []


# -- Restore -----------------------------------------------------------------

def test_restore_brings_the_versions_results_back(
        make_window, tmp_path, two_runs, answers, monkeypatch):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    _ask(monkeypatch, SaveVersionChoice("two runs", "", True))
    assert win._save_version_in_file("two runs", "", True)
    # Then a different run is saved in the file.
    _new_run(win, runs=1)
    assert win._save_file()
    assert win._results.run_count() == 1
    version = win._history_dialog()
    try:
        shot = next(s for s in version._snapshots if s.label == "two runs")
    finally:
        version.deleteLater()
    monkeypatch.setattr(win, "_confirm_discard_unsaved", lambda **k: True)
    win._restore_in_file_version(shot)
    _queue, asked = answers
    assert "and its results" in asked[-1][1]
    assert win._results.run_count() == 2            # the version's results
    assert win._dirty is True
    assert win._save_results is True
    assert "save to write it" in win._statusbar.currentMessage()
    # Nothing is written until Save; then the file as it was is kept first.
    assert rbdz.read_archive(path).manifest["results"]["num_runs"] == 1
    assert win._save_file()
    assert win._dirty is False
    assert rbdz.read_archive(path).manifest["results"]["num_runs"] == 2
    before = [v for v in _versions(path) if v.kind == rv.KIND_BEFORE_RESTORE]
    assert len(before) == 1 and before[0].has_results
    files = rv.extract_version_results(path, before[0].id, tmp_path / "b")
    assert '"num_runs": 1' in files["summary.json"].read_text() or \
        '"num_runs":1' in files["summary.json"].read_text()


def test_restore_keeps_a_model_only_file_as_model_only(
        make_window, tmp_path, answers, monkeypatch):
    win = make_window()
    path = _archive(tmp_path)
    win._open_path(str(path))
    assert win._save_version_in_file("first", "", False)
    _edit(win)
    assert win._save_file()
    shot = next(s for s in win._history_dialog()._snapshots
                if s.label == "first")
    monkeypatch.setattr(win, "_confirm_discard_unsaved", lambda **k: True)
    win._restore_in_file_version(shot)
    assert '"Edited"' not in rbds_io.render_for_save(win._rbd)
    assert win._save_file()
    before = [v for v in _versions(path) if v.kind == rv.KIND_BEFORE_RESTORE]
    assert len(before) == 1 and not before[0].has_results
    assert '"Edited"' in rv.read_version_model(path, before[0].id)


def test_declining_the_restore_changes_nothing(make_window, tmp_path,
                                              answers, monkeypatch):
    win = make_window()
    path = _archive(tmp_path)
    win._open_path(str(path))
    assert win._save_version_in_file("first", "", False)
    shot = win._history_dialog()._snapshots[0]
    queue, _asked = answers
    queue.append(False)
    monkeypatch.setattr(win, "_confirm_discard_unsaved", lambda **k: True)
    win._restore_in_file_version(shot)
    assert win._dirty is False and win._pending_version_edits is None


def test_before_restore_versions_are_capped(make_window, tmp_path, answers,
                                           monkeypatch):
    path = _archive(tmp_path)
    rv.rewrite_versions(path, rv.VersionEdits(add=[
        rv.NewVersion(kind=rv.KIND_BEFORE_RESTORE, from_disk=True,
                      saved_at=f"2026-01-01T00:00:{i:02d}+00:00")
        for i in range(rv.MAX_BEFORE_RESTORE)] + [
        rv.NewVersion(label="mine", saved_at="2025-01-01T00:00:00+00:00")]))
    win = make_window()
    win._open_path(str(path))
    shot = next(s for s in win._history_dialog()._snapshots
                if s.label == "mine")
    monkeypatch.setattr(win, "_confirm_discard_unsaved", lambda **k: True)
    win._restore_in_file_version(shot)
    assert win._save_file()
    versions = _versions(path)
    auto = [v for v in versions if v.is_automatic()]
    assert len(auto) == rv.MAX_BEFORE_RESTORE
    assert "2026-01-01T00:00:00+00:00" not in {v.saved_at for v in auto}
    assert any(v.label == "mine" for v in versions)


# -- Delete a version, or its results ---------------------------------------

def _two_versions(win, path):
    assert win._save_version_in_file("a", "", True)
    assert win._save_version_in_file("b", "", True)
    return {v.label: v for v in _versions(path)}


def _select(dialog, label):
    row = next(i + 1 for i, s in enumerate(dialog._snapshots)
               if s.label == label)
    dialog._list.setCurrentRow(row)


def test_delete_on_a_clean_document_rewrites_the_file_now(
        make_window, tmp_path, two_runs, answers):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    _two_versions(win, path)
    model_before = rbdz.read_archive(path)
    dialog = win._history_dialog()
    try:
        _select(dialog, "a")
        dialog._delete_results()
        assert {v.label: v.has_results for v in _versions(path)} == {
            "a": False, "b": True}
        _select(dialog, "b")
        dialog._delete()
        assert [v.label for v in _versions(path)] == ["a"]
        assert [s.label for s in dialog._snapshots] == ["a"]
        assert "Version deleted." in dialog._note.text()
    finally:
        dialog.deleteLater()
    _queue, asked = answers
    assert [a[0] for a in asked] == ["Delete Version's Results",
                                     "Delete Version"]
    assert "smaller" in asked[0][1]
    after = rbdz.read_archive(path)
    assert after.model_text == model_before.model_text
    assert after.results == model_before.results
    assert win._dirty is False


def test_delete_on_a_dirty_document_saves_it_first(
        make_window, tmp_path, two_runs, answers):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    _two_versions(win, path)
    _edit(win)
    dialog = win._history_dialog()
    try:
        _select(dialog, "a")
        dialog._delete()
    finally:
        dialog.deleteLater()
    _queue, asked = answers
    assert asked[-1][2] == "Save and delete"
    assert "unsaved changes" in asked[-1][1]
    assert [v.label for v in _versions(path)] == ["b"]
    assert '"Edited"' in rbdz.read_archive(path).model_text
    assert win._dirty is False


def test_cancelling_a_delete_on_a_dirty_document_keeps_everything(
        make_window, tmp_path, two_runs, answers):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    _two_versions(win, path)
    _edit(win)
    before = path.read_bytes()
    queue, asked = answers
    queue.extend([True, False])        # confirm the delete, then Cancel
    dialog = win._history_dialog()
    try:
        _select(dialog, "a")
        dialog._delete_results()
    finally:
        dialog.deleteLater()
    assert asked[-1][2] == "Save and delete"
    assert path.read_bytes() == before
    assert win._dirty is True
    assert win._pending_version_edits is None
    # The next ordinary Save does not delete it either.
    assert win._save_file()
    assert {v.label: v.has_results for v in _versions(path)} == {
        "a": True, "b": True}


def test_a_failed_rewrite_leaves_the_file_whole(make_window, tmp_path,
                                               two_runs, answers,
                                               monkeypatch):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    _two_versions(win, path)
    before = path.read_bytes()

    def broken(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr(rv, "_copy_raw", broken)
    dialog = win._history_dialog()
    try:
        _select(dialog, "a")
        dialog._delete()
    finally:
        dialog.deleteLater()
    assert path.read_bytes() == before
    assert win._test_errors and "disk full" in win._test_errors[-1][1]
    assert not list(tmp_path.glob(".*.part"))


# -- versions kept on this computer move into the file -----------------------

def test_versions_on_this_computer_move_into_the_file_on_save(
        make_window, tmp_path, store):
    path = _archive(tmp_path)
    store.record(path, reason="manual", label="old one", description="d")
    win = make_window()
    win._open_path(str(path))
    # Before the save the file's own (empty) list is shown.
    assert win._history_dialog()._snapshots == []
    win._mark_dirty()
    assert win._save_file()
    inside = _versions(path)
    assert [(v.label, v.description, v.has_results) for v in inside] == [
        ("old one", "d", False)]
    assert store.snapshots(path) == []
    assert "moved 1 version from this computer" in \
        win._statusbar.currentMessage()
    # Idempotent: a second save moves nothing more.
    assert win._save_file()
    assert len(_versions(path)) == 1
    assert "moved" not in win._statusbar.currentMessage()


def test_a_version_that_cannot_be_moved_stays_on_this_computer(
        make_window, tmp_path, store, monkeypatch):
    path = _archive(tmp_path)
    good = store.record(path, reason="manual", label="good")
    assert good is not None
    store.record(path, reason="manual", label="bad")
    real = rv.new_version_from_snapshot

    def flaky(shot):
        if shot.label == "bad":
            raise OSError("unreadable")
        return real(shot)
    monkeypatch.setattr(rv, "new_version_from_snapshot", flaky)
    win = make_window()
    win._open_path(str(path))
    assert win._save_file()
    assert [v.label for v in _versions(path)] == ["good"]
    assert [s.label for s in store.snapshots(path)] == ["bad"]


def test_a_failed_save_keeps_the_versions_on_this_computer(
        make_window, tmp_path, store, monkeypatch):
    path = _archive(tmp_path)
    store.record(path, reason="manual", label="old")
    win = make_window()
    win._open_path(str(path))
    from raptor.gui.ui import save_progress

    def broken(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr(save_progress, "save_archive_blocking", broken)
    assert not win._save_file()
    assert [s.label for s in store.snapshots(path)] == ["old"]
    assert _versions(path) == []


# -- Save As across formats --------------------------------------------------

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


def _save_as(win, monkeypatch, new, answer):
    from raptor.gui.ui import save_options
    asked: list = []

    def fake_ask(parent, **kwargs):
        asked.append(kwargs)
        return answer
    monkeypatch.setattr(win, "_make_file_dialog",
                        lambda *a, **k: _FakeFileDialog(new))
    monkeypatch.setattr(save_options, "ask_save_options", fake_ask)
    return win._save_file_as(), asked


def test_save_as_rbds_keeps_the_versions_as_models_only(
        make_window, tmp_path, two_runs, store, monkeypatch):
    from raptor.gui.ui.save_options import SaveOptions
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    assert win._save_version_in_file("with", "note", True)
    assert win._save_version_in_file("without", "", False)
    new = tmp_path / "plant.rbds"
    saved, asked = _save_as(win, monkeypatch, new,
                            SaveOptions(include_results=False))
    assert saved
    assert asked[0]["versions"] == 2
    assert asked[0]["versions_results_dropped"] is True
    shots = store.snapshots(new)
    assert sorted((s.label, s.description) for s in shots) == [
        ("with", "note"), ("without", "")]
    assert all(s.path.suffix == ".rbds" for s in shots)
    assert store.read(shots[0]).decode("utf-8") == \
        rv.read_version_model(path, shots[0].id)
    assert len(_versions(path)) == 2                     # the old file keeps
    assert "2 versions brought along" in win._statusbar.currentMessage()


def test_save_as_rbdz_to_rbdz_keeps_the_versions_results(
        make_window, tmp_path, two_runs, monkeypatch):
    from raptor.gui.ui.save_options import SaveOptions
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    assert win._save_version_in_file("with", "", True)
    new = tmp_path / "copy.rbdz"
    saved, asked = _save_as(win, monkeypatch, new,
                            SaveOptions(include_results=True))
    assert saved
    assert "versions_results_dropped" not in asked[0]
    (version,) = _versions(new)
    assert version.label == "with" and version.has_results
    assert win._current_file == str(new)


def test_save_as_over_an_archive_replaces_its_versions(
        make_window, tmp_path, monkeypatch):
    from raptor.gui.ui.save_options import SaveOptions
    other = _archive(tmp_path, name="other.rbdz")
    rv.ArchiveHistory().record(other, label="theirs")
    win = make_window()
    win._open_path(str(_archive(tmp_path)))
    saved, _asked = _save_as(win, monkeypatch, other,
                             SaveOptions(copy_versions=False))
    assert saved and _versions(other) == []


# -- Remove Results with the versions' results --------------------------------

@pytest.mark.parametrize("also", [False, True])
def test_remove_results_can_take_the_versions_results_too(
        make_window, tmp_path, two_runs, monkeypatch, also):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    assert win._save_version_in_file("with", "", True)
    asked: list = []

    def ask(name, n, size):
        asked.append((name, n, size))
        return also
    monkeypatch.setattr(win, "_ask_remove_results", ask)
    win._remove_results_action.trigger()
    assert asked and asked[0][:2] == ("plant.rbdz", 1) and asked[0][2] > 0
    assert not rbdz.read_archive(path).results
    (version,) = _versions(path)
    assert version.has_results is (not also)
    assert win._dirty is False


def test_remove_results_on_a_dirty_document_waits_for_save(
        make_window, tmp_path, two_runs, monkeypatch):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    assert win._save_version_in_file("with", "", True)
    _edit(win)
    monkeypatch.setattr(win, "_ask_remove_results", lambda *a: True)
    win._remove_results_action.trigger()
    assert _versions(path)[0].has_results            # not written yet
    assert win._save_file()
    assert not rbdz.read_archive(path).results
    assert not _versions(path)[0].has_results


def test_cancelling_remove_results_changes_nothing(
        make_window, tmp_path, two_runs, monkeypatch):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    assert win._save_version_in_file("with", "", True)
    before = path.read_bytes()
    monkeypatch.setattr(win, "_ask_remove_results", lambda *a: None)
    win._remove_results_action.trigger()
    assert path.read_bytes() == before
    assert win._pending_version_edits is None
