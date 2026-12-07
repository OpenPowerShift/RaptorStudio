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
        win._file_results_bytes = 0     # no pending removal to ask about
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
                         "default_include": True, "dirty": False,
                         "results_stale": False,
                         "keeps_results": True}]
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
    queue.append(False)                # one question: Cancel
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
    from raptor.api import history
    shots = history.snapshots(new)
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


# -- usability-test fixes ------------------------------------------------------

def _chip_text(win) -> str:
    return win._results_chip.text()


def test_sizes_are_what_the_file_stores_not_the_uncompressed_text(
        make_window, tmp_path, two_runs):
    from raptor.core.history import format_bytes
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    stored = rbdz.results_stored_size(path)
    assert 0 < stored < rbdz.results_size(path)
    assert _chip_text(win) == f"Results: saved in file ({format_bytes(stored)})"
    assert win._version_dialog_info()["size_text"] == format_bytes(stored)
    # Results not yet saved: an estimate, said so.
    _new_run(win, runs=1)
    assert "about" in _chip_text(win) and "when saved" in _chip_text(win)
    assert "about" in win._results_chip.toolTip()


def test_the_history_dialog_uses_the_same_stored_size(
        make_window, tmp_path, two_runs, monkeypatch):
    from raptor.core.history import format_bytes
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    _ask(monkeypatch, SaveVersionChoice("with", "", True))
    assert win._save_version_in_file("with", "", True)
    (shot,) = _versions(path)
    dialog = win._history_dialog()
    try:
        assert format_bytes(shot.results_stored_bytes) in dialog._list.item(
            1).text()
    finally:
        dialog.deleteLater()


def test_clear_results_asks_when_the_file_holds_them(
        make_window, tmp_path, two_runs, monkeypatch):
    from raptor.gui.ui import dialogs
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    asked: list = []
    monkeypatch.setattr(dialogs, "question_box",
                        lambda *a, **k: asked.append((a[2], k)) or False)
    win._clear_results_clicked()
    assert asked and "holds saved results" in asked[0][0]
    assert "removed from the file when you next save" in asked[0][0]
    assert asked[0][1]["yes_text"] == "Clear"
    assert win._results.has_results()                 # Cancel: untouched
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: True)
    win._clear_results_clicked()
    assert not win._results.has_results()
    assert _chip_text(win) == "Results: removed on next Save"
    assert win._save_file()
    assert not rbdz.read_archive(path).results


def test_clear_results_does_not_ask_without_saved_results(
        make_window, tmp_path, monkeypatch):
    from raptor.gui.ui import dialogs
    win = make_window()
    win._open_path(str(_archive(tmp_path)))
    _new_run(win)
    monkeypatch.setattr(dialogs, "question_box",
                        lambda *a, **k: pytest.fail("asked"))
    win._clear_results_clicked()
    assert not win._results.has_results()


def test_remove_results_on_a_dirty_file_says_it_waits_for_save(
        make_window, tmp_path, two_runs, monkeypatch):
    from raptor.gui.ui import dialogs
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    _edit(win)
    asked: list = []
    monkeypatch.setattr(dialogs, "question_box",
                        lambda *a, **k: asked.append((a[2], k)) or True)
    assert win._remove_results_action.isEnabled()
    win._remove_results_action.trigger()
    assert "when you next save" in asked[0][0]
    assert asked[0][1]["yes_text"] == "Remove results"
    assert asked[0][1]["icons"] is False
    assert _chip_text(win) == "Results: removed on next Save"
    assert not win._remove_results_action.isEnabled()  # already pending
    assert rbdz.read_archive(path).results
    assert win._save_file()
    assert not rbdz.read_archive(path).results


def test_remove_results_says_when_versions_lost_theirs_too(
        make_window, tmp_path, two_runs, monkeypatch):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    assert win._save_version_in_file("with", "", True)
    monkeypatch.setattr(win, "_ask_remove_results", lambda *a, **k: True)
    win._remove_results_action.trigger()
    assert "and from 1 saved version" in win._statusbar.currentMessage()


def test_the_remove_box_has_plain_buttons_and_cancel_is_the_default(
        make_window):
    from PySide6.QtWidgets import QMessageBox
    win = make_window()
    box = win._remove_results_box("plant.rbdz", 2, 4096)
    try:
        texts = [b.text() for b in box.buttons()]
        assert texts == ["Remove results", "Cancel"]
        assert all(b.icon().isNull() for b in box.buttons())
        assert box.defaultButton().text() == "Cancel"
        assert box.icon() == QMessageBox.Icon.Question
    finally:
        box.deleteLater()


@pytest.fixture
def choices(monkeypatch):
    """`choice_box` answers popped in order; the boxes asked are recorded."""
    from raptor.gui.ui import dialogs
    queue: list = []
    asked: list = []

    def answer(parent, title, text, options, **k):
        asked.append((title, text, [key for key, _ in options],
                      [label for _, label in options], k))
        return queue.pop(0) if queue else None
    monkeypatch.setattr(dialogs, "choice_box", answer)
    return queue, asked


def _restore_target(win, path):
    assert win._save_version_in_file("Baseline 10 runs", "", False)
    _edit(win)
    assert win._save_file()
    return next(s for s in win._history_dialog()._snapshots
                if s.label == "Baseline 10 runs")


def test_restore_asks_first_and_folds_in_the_unsaved_changes(
        make_window, tmp_path, choices, answers):
    win = make_window()
    path = _archive(tmp_path)
    win._open_path(str(path))
    shot = _restore_target(win, path)
    _edit(win)
    queue, asked = choices
    queue.append(None)                                  # Cancel
    win._restore_in_file_version(shot)
    _title, text, _keys, labels, _k = asked[0]
    assert text.startswith("Restore Baseline 10 runs (")
    assert "Save them first, or discard them and restore?" in text
    assert labels == ["Save first and restore", "Restore and discard changes"]
    assert win._dirty is True and win._pending_version_edits is None
    assert win._rbd.project_meta["name"] == "Edited"    # untouched
    # Restore and discard: no save, the version comes back.
    queue.append("discard")
    win._restore_in_file_version(shot)
    assert win._dirty is True
    assert '"Edited"' not in rbds_io.render_for_save(win._rbd)


def test_restore_save_first_writes_the_edits_then_restores(
        make_window, tmp_path, choices, answers):
    win = make_window()
    path = _archive(tmp_path)
    win._open_path(str(path))
    shot = _restore_target(win, path)
    _edit(win)
    win._rbd.project_meta = {**win._rbd.project_meta, "name": "Latest"}
    queue, _asked = choices
    queue.append("save")
    win._restore_in_file_version(shot)
    assert '"Latest"' in rbdz.read_archive(path).model_text   # saved first
    assert '"Latest"' not in rbds_io.render_for_save(win._rbd)


def test_restore_on_a_clean_document_is_a_plain_question(
        make_window, tmp_path, choices, answers):
    win = make_window()
    path = _archive(tmp_path)
    win._open_path(str(path))
    shot = _restore_target(win, path)
    _queue, asked = answers
    win._restore_in_file_version(shot)
    assert not choices[1]
    assert asked[-1][1].startswith("Restore Baseline 10 runs (")
    assert "Restored Baseline 10 runs (" in win._statusbar.currentMessage()


def test_before_restore_versions_have_a_default_label(
        make_window, tmp_path, answers, monkeypatch):
    path = _archive(tmp_path)
    rv.rewrite_versions(path, rv.VersionEdits(add=[
        rv.NewVersion(kind=rv.KIND_BEFORE_RESTORE, from_disk=True)]))
    win = make_window()
    win._open_path(str(path))
    dialog = win._history_dialog()
    try:
        (shot,) = dialog._snapshots
        assert shot.label == "" and shot.display_label() == "Before restore"
        assert "Before restore" in dialog._list.item(1).text()
        dialog._list.setCurrentRow(1)
        assert "Before restore" in dialog._details.text()
    finally:
        dialog.deleteLater()


def test_deleting_on_a_dirty_document_asks_once(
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
    assert len(asked) == 1
    assert asked[0][1].startswith("Delete the version a (")
    assert "Deleting saves the file, including your unsaved changes." in \
        asked[0][1]
    assert asked[0][2] == "Save and delete"


def test_the_saved_results_banner_says_how_to_replace_them(
        make_window, tmp_path, two_runs):
    win = make_window()
    win._open_path(str(_archive(tmp_path, two_runs)))
    banner = win._results._scope_banner
    assert "Run again and Save to replace them." in banner.text()
    assert "Save As a new" not in banner.text()
    win._save_results_action.setChecked(False)
    assert "replace them" not in banner.text()
    assert "Read-only snapshot" in banner.text()


# -- the title names the version the model is based on ---------------------------

def _title_version(win) -> str:
    """What the title says between the file name and the unsaved mark."""
    title = win.windowTitle()
    return title.split(" — ", 2)[2].rstrip("*") if title.count(" — ") >= 2 \
        and "plant" in title.split(" — ", 2)[1] else ""


def _name_of(path, vid) -> str:
    from raptor.api import history
    from raptor.gui.ui.history_dialog import version_name
    return version_name(next(s for s in history.snapshots(path)
                             if s.id == vid))


def test_the_title_names_the_version_after_save_version_and_restore(
        make_window, tmp_path, two_runs, answers, monkeypatch):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    assert win.windowTitle() == "RAPTOR Studio — plant.rbdz — Home"
    vid = win._save_version_in_file("Baseline", "", True)
    name = _name_of(path, vid)
    assert name.startswith("Baseline (")
    assert win.windowTitle() == f"RAPTOR Studio — plant.rbdz — {name} — Home"
    # An edit marks it unsaved; the version stays named.
    _edit(win)
    assert win.windowTitle().endswith(f"{name}* — Home")
    assert win._save_file()
    assert f"— based on {name}" in win.windowTitle()
    # A second version moves the title; restoring the first moves it back.
    vid2 = win._save_version_in_file("Second", "", False)
    assert "Second (" in win.windowTitle()
    monkeypatch.setattr(win, "_confirm_discard_unsaved", lambda **k: True)
    shot = next(s for s in win._history_dialog()._snapshots if s.id == vid)
    win._restore_in_file_version(shot)
    assert f"— {name}*" in win.windowTitle()
    assert vid2
    assert win._save_file()                 # writes a "Before restore" too
    assert f"— {name}" in win.windowTitle() and "Before restore" not in \
        win.windowTitle()
    assert "based on" not in win.windowTitle()


def test_the_title_shows_the_matching_version_on_open_and_none_otherwise(
        make_window, tmp_path, two_runs):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    vid = win._save_version_in_file("Baseline", "", False)
    name = _name_of(path, vid)
    win._close_current_file()
    other = make_window()
    other._open_path(str(path))
    assert f"plant.rbdz — {name}" in other.windowTitle()
    # A file whose model differs from every version names none.
    _edit(other)
    assert other._save_file()
    other._close_current_file()
    third = make_window()
    third._open_path(str(path))
    assert third._version_basis is None
    assert third.windowTitle() == "RAPTOR Studio — plant.rbdz — Home"
    # A file without versions, then New, show none.
    plain = _archive(tmp_path, None, name="bare.rbdz")
    third._open_path(str(plain))
    assert third._version_basis is None
    third._close_current_file()
    assert third._version_basis is None


def test_the_title_names_an_rbds_version_after_save_version_and_restore(
        make_window, tmp_path, monkeypatch):
    from raptor.gui.ui import save_version_dialog
    path = tmp_path / "plant.rbds"
    path.write_text(_model_text(), encoding="utf-8")
    win = make_window()
    win._open_path(str(path))
    assert win._version_basis is None
    monkeypatch.setattr(save_version_dialog, "ask_save_version",
                        lambda *a, **k: SaveVersionChoice("Base"))
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getText",
                        staticmethod(lambda *a, **k: ("Base", True)))
    dialog = win._history_dialog()
    try:
        dialog._snapshot_now()
    finally:
        dialog.deleteLater()
    assert "plant.rbds — Base (" in win.windowTitle()
    # Reopened: the newest version whose model is the file's.
    win._close_current_file()
    again = make_window()
    again._open_path(str(path))
    assert "plant.rbds — Base (" in again.windowTitle()


def _row_of(dialog, vid):
    return next(i + 1 for i, s in enumerate(dialog._snapshots)
                if s.id == vid)


def test_editing_after_a_version_says_based_on_until_reopened(
        make_window, tmp_path, two_runs):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    vid = win._save_version_in_file("Baseline", "", False)
    name = _name_of(path, vid)
    assert win.windowTitle().endswith(f"plant.rbdz — {name} — Home")
    _edit(win)
    assert f"plant.rbdz — based on {name}*" in win.windowTitle()
    assert win._save_file()         # no version matches the new model
    assert f"plant.rbdz — based on {name} — Home" in win.windowTitle()
    win._close_current_file()
    again = make_window()
    again._open_path(str(path))
    assert again._version_basis is None
    assert "based on" not in again.windowTitle()


def test_renaming_the_basis_version_updates_the_title_at_once(
        make_window, tmp_path, two_runs, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    vid = win._save_version_in_file("Baseline", "", False)
    monkeypatch.setattr(QInputDialog, "getText",
                        staticmethod(lambda *a, **k: ("Renamed", True)))
    dialog = win._history_dialog()
    try:
        dialog._list.setCurrentRow(_row_of(dialog, vid))
        dialog._label_selected()
    finally:
        dialog.deleteLater()
    assert "plant.rbdz — Renamed (" in win.windowTitle()
    assert "Baseline" not in win.windowTitle()


def test_deleting_the_basis_version_clears_the_title(
        make_window, tmp_path, two_runs, monkeypatch):
    from raptor.gui.ui import dialogs
    asked: list = []
    monkeypatch.setattr(dialogs, "question_box",
                        lambda *a, **k: asked.append(k) or True)
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    vid = win._save_version_in_file("Baseline", "", False)
    assert "Baseline (" in win.windowTitle()
    dialog = win._history_dialog()
    try:
        dialog._list.setCurrentRow(_row_of(dialog, vid))
        dialog._delete()
    finally:
        dialog.deleteLater()
    assert asked[0]["no_text"] == "Cancel"
    assert win._version_basis is None
    assert "Baseline" not in win.windowTitle()


def test_a_dirty_delete_also_says_cancel(make_window, tmp_path, two_runs,
                                         monkeypatch):
    from raptor.gui.ui import dialogs
    asked: list = []
    monkeypatch.setattr(dialogs, "question_box",
                        lambda *a, **k: asked.append(k) or False)
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    vid = win._save_version_in_file("Baseline", "", False)
    _edit(win)
    dialog = win._history_dialog()
    try:
        dialog._list.setCurrentRow(_row_of(dialog, vid))
        dialog._delete()
    finally:
        dialog.deleteLater()
    assert asked[0]["no_text"] == "Cancel"
    assert asked[0]["yes_text"] == "Save and delete"


def test_the_current_basis_wins_over_a_newer_version_of_the_same_model(
        make_window, tmp_path, two_runs):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    first = win._save_version_in_file("First", "", False)
    second = win._save_version_in_file("Second", "", False)
    assert "Second (" in win.windowTitle()
    win._set_version_basis_by_id(first)
    win._rescan_version_basis(str(path), keep=True)
    assert "First (" in win._version_basis and second
    # Reopened, with no basis yet: the newest match.
    win._rescan_version_basis(str(path), keep=False)
    assert "Second (" in win._version_basis


def test_a_version_opened_as_a_copy_names_its_source_in_the_title(
        make_window, tmp_path, two_runs, monkeypatch):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    vid = win._save_version_in_file("Baseline", "", False)
    name = _name_of(path, vid)
    dialog = win._history_dialog()
    shot = dialog._snapshots[_row_of(dialog, vid) - 1]
    dialog.deleteLater()
    from raptor.gui.ui import history_dialog
    fake = type("D", (), {"exec": lambda self: 1, "snapshot": shot,
                          "action": "open"})()
    monkeypatch.setattr(win, "_history_dialog", lambda **k: fake)
    other = make_window()
    monkeypatch.setattr(win, "_spawn_window", lambda: other)
    win._open_history_dialog()
    assert f"plant (copy of {name}, not saved)" in other.windowTitle()
    assert history_dialog.version_name(shot) == name


def test_save_version_of_an_rbds_without_results_uses_the_same_dialog(
        make_window, tmp_path, monkeypatch):
    from raptor.gui.ui import save_version_dialog
    path = tmp_path / "plant.rbds"
    path.write_text(_model_text(), encoding="utf-8")
    win = make_window()
    win._open_path(str(path))
    seen = _ask(monkeypatch, SaveVersionChoice("Base"))
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(
        lambda *a, **k: pytest.fail("bare input dialog")))
    dialog = win._history_dialog()
    try:
        dialog._snapshot_now()
    finally:
        dialog.deleteLater()
    assert seen and seen[0]["keeps_results"] is False
    assert save_version_dialog and "plant.rbds — Base (" in win.windowTitle()


def test_the_history_note_has_single_brackets(make_window, tmp_path,
                                              two_runs, monkeypatch):
    win = make_window()
    path = _archive(tmp_path, two_runs)
    win._open_path(str(path))
    _ask(monkeypatch, SaveVersionChoice("WithRes", "", True))
    dialog = win._history_dialog()
    try:
        dialog._snapshot_in_file()
        text = dialog._note.text()
        assert "with results," in text and "((" not in text
        assert text.count("(") == text.count(")")
    finally:
        dialog.deleteLater()
