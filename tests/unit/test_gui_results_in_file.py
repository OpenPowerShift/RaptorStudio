"""Results stored in the model file: the per-file "Save results in this
file" setting, its status-bar indicator, the .rbds size warning and Remove
Results from File. Every dialog is answered by a stub."""
from __future__ import annotations

import json
import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from raptor.core.engine.runner import run_simulation_with_reports  # noqa: E402
from raptor.core.fileio import rbds as rbds_io  # noqa: E402
from raptor.core.fileio import rbdz  # noqa: E402
from raptor.core.fileio.rbd import load_rbd  # noqa: E402
from raptor.gui.ui import results_file_mixin  # noqa: E402
from raptor.gui.ui.results import ResultsDock  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURE = os.path.join(REPO, "tests/golden/TwoBlockRedundancy/input.rbd")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def two_runs(qapp):
    rbd = load_rbd(FIXTURE)
    report_data: list = []
    logs, eor, fin = run_simulation_with_reports(
        rbd, num_runs=2, date="fixed", report_sink=report_data)
    live = ResultsDock()
    live.set_results(logs, eor, fin, report_data=report_data, units="hours",
                     rbd=rbd)
    return rbd, live


@pytest.fixture
def make_window(qapp, tmp_path, monkeypatch):
    import raptor.api.history as api_history
    from raptor.core.history import HistoryStore
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    store = HistoryStore(tmp_path / "history")
    monkeypatch.setattr(api_history, "default_store", lambda: store)
    settings.set_value("startup/show_start_page", False)
    made: list = []

    def make():
        win = MainWindow()
        made.append(win)
        return win
    yield make
    for win in made:
        win._dirty = False
        win._file_results_bytes = 0     # no pending removal to ask about
        win.close()


def _model_text() -> str:
    return rbds_io.render_for_save(load_rbd(FIXTURE))


def _archive(tmp_path, live, name="plant.rbdz"):
    path = tmp_path / name
    rbdz.write_archive(path, _model_text(), results=live.archive_payload())
    return path


def _plain(tmp_path, name="plant.rbds"):
    path = tmp_path / name
    path.write_text(_model_text(), encoding="utf-8")
    return path


def _legacy_rbds(tmp_path, live, name="old.rbds"):
    """An old .rbds that holds results (this release writes none)."""
    from raptor.core.fileio.result_entries import entry_texts
    path = tmp_path / name
    path.write_text(rbds_io.with_results(
        _model_text(), entry_texts(live.archive_payload()),
        save_results=True), encoding="utf-8")
    return path


def _new_run(win, runs=1):
    report_data: list = []
    _logs, eor, fin = run_simulation_with_reports(
        load_rbd(FIXTURE), num_runs=runs, date="fixed",
        report_sink=report_data)
    win._results.set_results([], eor, fin, report_data=report_data,
                             units="hours", rbd=win._rbd)


def _chip(win) -> str:
    """The sentence the status-bar chip stands for ("" while hidden)."""
    chip = win._results_chip
    return chip.text() if not chip.isHidden() else ""


def _sentence(win) -> str:
    """The state sentence even when the chip shows nothing (the
    informational states have nothing to act on and hide it)."""
    return win._results_indicator_text()[0]


# -- opening ----------------------------------------------------------------

def test_a_new_model_starts_with_the_setting_off_and_the_chip_hidden(
        make_window):
    win = make_window()
    win._load_into_app(load_rbd(FIXTURE), None)
    assert win._save_results is False
    assert _chip(win) == ""
    assert not win._save_results_action.isEnabled()
    assert "save the model first" in win._save_results_action.toolTip()
    _new_run(win)
    assert _chip(win) == "" and _sentence(win) == "Results: not saved in file"


def test_an_archive_with_results_opens_with_the_setting_on(
        make_window, tmp_path, two_runs):
    win = make_window()
    win._open_path(str(_archive(tmp_path, two_runs[1])))
    assert win._save_results is True
    assert win._save_results_action.isChecked()
    assert win._save_results_action.isEnabled()
    assert win._remove_results_action.isEnabled()
    assert _chip(win).startswith("Results: saved in file (")
    assert win._dirty is False
    # The chip's menu is the one shared setting and the remove command.
    menu = win._results_chip.menu().actions()
    assert win._save_results_action in menu
    assert win._remove_results_action in menu


def test_files_without_results_open_with_the_setting_off(
        make_window, tmp_path):
    win = make_window()
    bare = tmp_path / "bare.rbdz"
    rbdz.write_archive(bare, _model_text())
    win._open_path(str(bare))
    assert win._save_results is False
    assert not win._remove_results_action.isEnabled()
    win._open_path(str(_plain(tmp_path)))
    assert win._save_results is False
    assert _chip(win) == ""


def test_an_rbd_cannot_save_results(make_window, tmp_path):
    import shutil
    win = make_window()
    path = tmp_path / "plant.rbd"
    shutil.copy(FIXTURE, path)
    win._open_path(str(path))
    assert not win._save_results_action.isEnabled()
    assert ".rbd file cannot hold results" in \
        win._save_results_action.toolTip()


# -- plain Save follows the setting ---------------------------------------

def test_save_follows_the_setting_for_an_archive(
        make_window, tmp_path, two_runs):
    win = make_window()
    path = _archive(tmp_path, two_runs[1])
    win._open_path(str(path))
    win._save_results_action.setChecked(False)   # the ribbon toggle
    assert win._save_results is False and win._dirty is True
    assert win._save_file()
    read = rbdz.read_archive(path)
    assert not read.results and "save_results" not in read.manifest
    assert _chip(win) == "" and _sentence(win) == "Results: not saved in file"
    # On again: the next Save writes the results on screen and the flag.
    win._save_results_action.setChecked(True)
    assert win._save_file()
    read = rbdz.read_archive(path)
    assert read.results and read.manifest["save_results"] is True
    assert _chip(win).startswith("Results: saved in file (")


def test_an_rbds_keeps_the_model_only(make_window, tmp_path, two_runs):
    win = make_window()
    path = _plain(tmp_path)
    win._open_path(str(path))
    assert not win._save_results_action.isEnabled()
    tip = win._save_results_action.toolTip()
    assert "Unavailable: an .rbds keeps the model only" in tip
    assert "Save As .rbdz to keep results" in tip
    assert not win._remove_results_action.isEnabled()
    assert "an .rbds keeps the model only, so it holds no saved results" \
        in win._remove_results_action.toolTip()
    win._mark_dirty()
    assert win._save_file()
    before = path.read_bytes()
    _new_run(win)
    assert win._dirty is False              # the file does not save results
    assert _chip(win) == "" and _sentence(win) == "Results: not kept in .rbds"
    assert "Save As" in win._results_indicator_text()[1]
    win._mark_dirty()
    assert win._save_file()
    assert "results" not in json.loads(path.read_text(encoding="utf-8"))
    assert path.read_bytes() == before
    assert win._statusbar.currentMessage() == (
        "Saved: plant.rbds (model only — save as .rbdz to keep results)")


def test_an_old_rbds_with_results_keeps_them_until_removed(
        make_window, tmp_path, two_runs, yes):
    win = make_window()
    path = _legacy_rbds(tmp_path, two_runs[1])
    win._open_path(str(path))
    assert win._results.has_results() and win._results.run_count() == 2
    assert win._save_results is True
    assert not win._save_results_action.isEnabled()      # no new results
    assert win._remove_results_action.isEnabled()
    # A new run does not change what the file keeps, and a save writes
    # the file's own results back, not the new run.
    _new_run(win, runs=1)
    assert win._dirty is False
    win._mark_dirty()
    assert win._save_file()
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["results"]["summary.json"]["num_runs"] == 2
    assert "kept" in win._statusbar.currentMessage()
    # Clearing the screen is not a removal either.
    win._results.clear()
    assert not win._results_removal_pending()
    # Remove Results cleans the file.
    win._remove_results_action.trigger()
    assert "results" not in json.loads(path.read_text(encoding="utf-8"))
    assert win._dirty is False
    assert not win._remove_results_action.isEnabled()
    assert _chip(win) == ""         # nothing on screen, nothing in the file


def test_an_old_rbds_loses_the_folder_in_its_results_when_saved(
        make_window, tmp_path, two_runs):
    path = _legacy_rbds(tmp_path, two_runs[1])
    doc = json.loads(path.read_text(encoding="utf-8"))
    old = r"C:\Acme\plant.rbds"
    doc["results"]["summary.json"]["model_name"] = old
    head, _, rest = doc["results"]["events.txt"].partition("\n")
    head = head.replace(head.split("\t")[2], old)
    doc["results"]["events.txt"] = head + "\n" + rest
    path.write_text(json.dumps(doc), encoding="utf-8")
    win = make_window()
    win._open_path(str(path))
    assert win._results._archive_source == "plant.rbds"
    win._mark_dirty()
    assert win._save_file()
    saved = json.loads(path.read_text(encoding="utf-8"))["results"]
    assert saved["summary.json"]["model_name"] == "plant.rbds"
    assert "Acme" not in saved["events.txt"]
    assert saved["events.txt"].partition("\n")[2] == rest


def test_clear_results_keeps_today_s_behaviour_and_says_so(
        make_window, tmp_path, two_runs):
    win = make_window()
    win._open_path(str(_archive(tmp_path, two_runs[1])))
    assert "still holds" in win._clear_results_action.toolTip()
    win._results.clear()
    assert win._dirty is True
    assert _chip(win) == "Results: removed on next Save"
    assert win._results_chip.toolTip() == (
        "Results: removed on next Save\nThe file still holds results; they "
        "are removed when you next save.")
    # Removal is already pending: Remove Results from File has nothing
    # left to do, and Clear Results (nothing to clear) carries one reason.
    assert not win._remove_results_action.isEnabled()
    tip = win._clear_results_action.toolTip()
    assert tip.count("Unavailable") == 1 and "still holds" not in tip
    rtip = win._remove_results_action.toolTip()
    assert ("Unavailable: the results are already removed when you next "
            "save") in rtip
    assert "holds no saved results" not in rtip


# -- Save As shows and changes the same setting -----------------------------

class _FakeFileDialog:
    def __init__(self, path):
        self.path = str(path)

    def selectFile(self, *_a):  # noqa: N802
        pass

    def exec(self):
        return 1

    def selectedFiles(self):  # noqa: N802
        return [self.path]

    def selectedNameFilter(self):  # noqa: N802
        return ""


def test_save_as_starts_from_the_setting_and_changes_it(
        make_window, tmp_path, two_runs, monkeypatch):
    from raptor.gui.ui import save_options
    win = make_window()
    win._open_path(str(_archive(tmp_path, two_runs[1])))
    asked: list = []

    def fake_ask(parent, **kwargs):
        asked.append(kwargs)
        return save_options.SaveOptions(include_results=False)
    monkeypatch.setattr(save_options, "ask_save_options", fake_ask)
    target = tmp_path / "copy.rbdz"
    monkeypatch.setattr(win, "_make_file_dialog",
                        lambda *a, **k: _FakeFileDialog(target))
    assert win._save_file_as()
    assert asked[0]["results_on"] is True and asked[0]["results_runs"] == 2
    assert win._save_results is False
    assert not win._save_results_action.isChecked()
    assert not rbdz.read_archive(target).results
    assert _chip(win) == "" and _sentence(win) == "Results: not saved in file"


def test_the_save_as_dialog_offers_the_setting_for_an_rbds(qapp):
    from raptor.gui.ui.save_options import SaveOptionsDialog
    dialog = SaveOptionsDialog(None, new_name="plant.rbds", old_name="",
                               versions=0, results_runs=0, results_on=False)
    try:
        assert dialog.results_box.text() == \
            "Save results in this file (none on screen yet)"
        assert not dialog.results_box.isChecked()
        assert not dialog.results_hint.isHidden()
        assert dialog.options().include_results is False
        dialog.results_box.setChecked(True)
        assert dialog.options().include_results is True
    finally:
        dialog.deleteLater()


# -- Remove Results from File ----------------------------------------------

@pytest.fixture
def yes(monkeypatch):
    from raptor.gui.ui import dialogs
    asked: list = []
    monkeypatch.setattr(dialogs, "question_box",
                        lambda *a, **k: asked.append(a[2]) or True)
    return asked


def test_remove_results_from_a_clean_file_rewrites_it_now(
        make_window, tmp_path, two_runs, yes):
    win = make_window()
    path = _archive(tmp_path, two_runs[1])
    win._open_path(str(path))
    win._remove_results_action.trigger()
    assert yes and "The model is not changed." in yes[0]
    assert not rbdz.read_archive(path).results
    assert win._dirty is False
    assert win._results.has_results()            # the screen keeps them
    assert win._save_results is False
    assert not win._remove_results_action.isEnabled()
    assert _chip(win) == "" and _sentence(win) == "Results: not saved in file"
    assert "Removed the saved results" in win._statusbar.currentMessage()


def test_remove_results_from_a_dirty_file_waits_for_save(
        make_window, tmp_path, two_runs, yes):
    win = make_window()
    path = _archive(tmp_path, two_runs[1])
    win._open_path(str(path))
    win._mark_dirty()
    win._remove_results_action.trigger()
    assert rbdz.read_archive(path).results          # not written yet
    assert win._dirty is True
    assert "next Save removes" in win._statusbar.currentMessage()
    assert "removed when you next save" in win._results_chip.toolTip()
    assert ("Unavailable: the results are already removed when you next "
            "save") in win._remove_results_action.toolTip()
    assert win._save_file()
    assert not rbdz.read_archive(path).results
    # Once saved the file really holds none.
    assert "Unavailable: the file holds no saved results" in \
        win._remove_results_action.toolTip()


def test_declining_the_question_changes_nothing(
        make_window, tmp_path, two_runs, monkeypatch):
    from raptor.gui.ui import dialogs
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: False)
    win = make_window()
    path = _archive(tmp_path, two_runs[1])
    win._open_path(str(path))
    win._remove_results_action.trigger()
    assert rbdz.read_archive(path).results
    assert win._save_results is True and win._dirty is False


# -- the File view ------------------------------------------------------------

def test_the_file_view_has_remove_results_but_not_the_setting(make_window, tmp_path, two_runs):
    from raptor.gui.command_table import BACKSTAGE
    file_ids = dict(BACKSTAGE)["File"]
    assert "results.save_in_file" not in file_ids
    assert "file.remove_results" in file_ids
    win = make_window()
    win._show_backstage("Home")
    win._backstage.close_view()
    win._open_path(str(_archive(tmp_path, two_runs[1])))
    from PySide6.QtWidgets import QPushButton
    buttons = win._backstage.findChildren(QPushButton, "BackstageNavItem")
    assert not any("Save Results in File" in b.text() for b in buttons)
    assert any(b.text() == "Remove Results from File…" and b.isEnabled()
               for b in buttons)


# -- History: the one-time note ------------------------------------------------

def test_the_history_dialog_notes_once_that_results_were_removed(
        qapp, tmp_path, two_runs):
    import hashlib

    from raptor.core.history import HistoryStore
    from raptor.gui.ui.history_dialog import HistoryDialog
    path = _archive(tmp_path, two_runs[1])
    store = HistoryStore(tmp_path / "old_history")
    folder = store._folder(path)
    folder.mkdir(parents=True)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    (folder / f"{digest}.rbdz").write_bytes(raw)
    store._write_index(path, {"version": 1, "file": str(path), "snapshots": [
        {"id": "20260101T000000000000-" + digest[:6], "file": str(path),
         "created": "2026-01-01T00:00:00+00:00", "reason": "manual",
         "label": "old", "bytes": len(raw), "sha256": digest,
         "stored": f"{digest}.rbdz"}]})
    first = HistoryDialog(None, path, store)
    try:
        assert not first._results_note.isHidden()
        assert first._results_note.text() == \
            "Older versions no longer keep results."
    finally:
        first.deleteLater()
    second = HistoryDialog(None, path, store)
    try:
        assert second._results_note.isHidden()
    finally:
        second.deleteLater()


# -- sizes after saving, close wording, pending removal ---------------------

def test_the_size_after_saving_an_rbdz_is_the_stored_size(
        make_window, tmp_path, two_runs):
    from raptor.core.history import format_bytes
    win = make_window()
    win._open_path(str(_plain(tmp_path)))
    win._mark_dirty()
    _new_run(win, runs=2)
    win._save_results = True
    target = tmp_path / "saved.rbdz"
    win._current_file = str(target)
    assert win._write_model(str(target))
    stored = rbdz.results_stored_size(target)
    assert stored < rbdz.results_size(target)        # it does compress
    assert win._file_results_bytes == stored
    assert abs(win._screen_results_size()[0] - stored) <= 1024
    win._current_file = str(target)
    win._mark_saved(win._content_stamp())
    win._update_results_indicator()
    assert _chip(win) == f"Results: saved in file ({format_bytes(stored)})"
    # what History reports for the file is the same figure
    assert results_file_mixin.file_results_state(str(target))[1] == stored


def test_closing_asks_save_before_closing(make_window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    win = make_window()
    win._open_path(str(FIXTURE))
    win._mark_dirty()
    texts: list = []

    def fake_exec(box):
        texts.append(box.text())
        return 0
    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(
        QMessageBox, "clickedButton",
        lambda self: self.button(QMessageBox.StandardButton.Cancel))
    assert win._confirm_discard_unsaved(closing=True, on_close=True) is False
    win._close_current_file()
    assert texts and all("Save before closing?" in t for t in texts)
    assert len(texts) == 2
    # opening something else still says "continuing"
    assert win._confirm_discard_unsaved(closing=True) is False
    assert "Save before continuing?" in texts[-1]


def test_unticked_checkbox_border_has_contrast_in_both_themes():
    from raptor.gui.resources.design_tokens import DARK_COLOUR, LIGHT_COLOUR
    from raptor.gui.ui.contrast import contrast_ratio
    for colours in (DARK_COLOUR, LIGHT_COLOUR):
        assert contrast_ratio(colours["muted"], colours["surface"]) >= 3
        assert contrast_ratio(colours["muted"], colours["input_bg"]) >= 3


def test_save_options_checkbox_hugs_its_label(qapp):
    from raptor.gui.ui.save_options import SaveOptionsDialog
    dlg = SaveOptionsDialog(None, new_name="B.rbdz", old_name="A.rbds",
                            versions=3, results_runs=4)
    dlg.show()
    qapp.processEvents()
    box = dlg.versions_box
    assert box.width() <= box.sizeHint().width() + 4
    dlg.close()


# -- a pending removal is an unsaved change ------------------------------------

@pytest.mark.parametrize("name", ["plant.rbdz"])
def test_a_deferred_removal_keeps_the_window_unsaved(
        make_window, tmp_path, two_runs, yes, name):
    win = make_window()
    path = _archive(tmp_path, two_runs[1])
    win._open_path(str(path))
    _new_run(win, runs=2)                  # new, unsaved results
    assert win._dirty and win.windowTitle().count("*") == 1
    win._remove_results_action.trigger()
    assert win._results_removal_pending()
    assert win._dirty is True
    assert "*" in win.windowTitle()
    # Anything that recomputes the flag from the undo stack or a content
    # stamp must not make the window look clean: the file still holds the
    # results the next Save removes.
    win._dirty = False
    win._update_title()
    assert "*" in win.windowTitle()
    assert win._has_unsaved_changes()
    win._dirty = True
    assert win._save_file()
    assert "*" not in win.windowTitle() and win._dirty is False
    assert not win._file_holds_results()


@pytest.mark.parametrize("name", ["plant.rbdz"])
def test_clear_results_keeps_the_window_unsaved(
        make_window, tmp_path, two_runs, name):
    win = make_window()
    path = _archive(tmp_path, two_runs[1])
    win._open_path(str(path))
    win._results.clear()
    assert win._results_removal_pending()
    assert win._dirty and "*" in win.windowTitle()
    assert win._save_file()
    assert "*" not in win.windowTitle()
    assert not win._file_holds_results()


# -- saying "results not saved" -------------------------------------------------

def test_save_version_of_an_rbds_with_results_says_model_only(
        make_window, tmp_path, monkeypatch):
    from raptor.gui.ui import save_version_dialog
    win = make_window()
    path = _plain(tmp_path)
    win._open_path(str(path))
    _new_run(win)
    seen: list = []

    def ask(_parent, **kwargs):
        seen.append(kwargs)
        return save_version_dialog.SaveVersionChoice("v1")
    monkeypatch.setattr(save_version_dialog, "ask_save_version", ask)
    dialog = win._history_dialog()
    try:
        dialog._snapshot_now()
        assert seen and seen[0]["keeps_results"] is False
        assert "model only" in dialog._note.text()
    finally:
        dialog.deleteLater()


def test_the_save_version_dialog_note_for_an_rbds(qapp):
    from raptor.gui.ui.save_version_dialog import SaveVersionDialog
    dialog = SaveVersionDialog(None, file_name="plant.rbds", runs=0,
                               model_only=True)
    try:
        assert dialog.model_only_note.text() == (
            "An .rbds version keeps the model only.")
        assert not dialog.choice().include_results
    finally:
        dialog.deleteLater()


# -- wording and defaults ----------------------------------------------------

def test_an_old_rbds_chip_says_the_file_keeps_its_earlier_results(
        make_window, tmp_path, two_runs):
    win = make_window()
    win._open_path(str(_legacy_rbds(tmp_path, two_runs[1])))
    _new_run(win, runs=1)
    assert _chip(win) == "Results: file keeps its earlier results"
    tip = win._results_chip.toolTip()
    assert "not kept in an .rbds" in tip and "Remove Results from File" in tip
    assert "Save As .rbdz keeps the new results" in tip
    assert "not yet saved" not in _chip(win)
    # Saving writes the file's earlier results back, not the new run: the
    # chip must not claim the results on screen are now in the file.
    win._mark_dirty()
    assert win._save_file()
    assert _chip(win) == "Results: file keeps its earlier results"


def test_save_as_rbdz_from_an_rbds_offers_results_on_by_default(
        make_window, tmp_path, monkeypatch):
    from raptor.gui.ui import save_options
    win = make_window()
    win._open_path(str(_plain(tmp_path)))
    _new_run(win, runs=1)
    asked: list = []
    monkeypatch.setattr(
        save_options, "ask_save_options",
        lambda parent, **k: asked.append(k) or save_options.SaveOptions(
            include_results=k["results_on"]))
    monkeypatch.setattr(win, "_make_file_dialog", lambda *a, **k:
                        _FakeFileDialog(tmp_path / "new.rbdz"))
    assert win._save_file_as()
    assert asked[0]["results_on"] is True
    assert rbdz.read_archive(tmp_path / "new.rbdz").results


def test_save_as_keeps_an_rbdz_s_own_off_setting(
        make_window, tmp_path, two_runs, monkeypatch):
    from raptor.gui.ui import save_options
    win = make_window()
    win._open_path(str(_archive(tmp_path, two_runs[1])))
    win._set_save_results(False)
    asked: list = []
    monkeypatch.setattr(
        save_options, "ask_save_options",
        lambda parent, **k: asked.append(k) or save_options.SaveOptions())
    monkeypatch.setattr(win, "_make_file_dialog", lambda *a, **k:
                        _FakeFileDialog(tmp_path / "again.rbdz"))
    assert win._save_file_as()
    assert asked[0]["results_on"] is False


def test_save_as_rbdz_to_rbds_says_the_results_are_dropped(
        make_window, tmp_path, two_runs, monkeypatch):
    from raptor.gui.ui import save_options
    win = make_window()
    win._open_path(str(_archive(tmp_path, two_runs[1])))
    asked: list = []
    monkeypatch.setattr(
        save_options, "ask_save_options",
        lambda parent, **k: asked.append(k) or save_options.SaveOptions())
    monkeypatch.setattr(win, "_make_file_dialog", lambda *a, **k:
                        _FakeFileDialog(tmp_path / "plain.rbds"))
    assert win._save_file_as()
    assert asked and asked[0].get("screen_results_dropped") is True


def test_the_save_options_dialog_has_the_screen_results_note(qapp):
    from raptor.gui.ui.save_options import SaveOptionsDialog
    dialog = SaveOptionsDialog(None, new_name="plant.rbds", old_name="x.rbdz",
                               versions=0, results_runs=None,
                               screen_results_dropped=True)
    try:
        assert dialog.screen_results_note.text() == (
            "An .rbds keeps the model only: the results on screen are not "
            "saved in it.")
    finally:
        dialog.deleteLater()
    plain = SaveOptionsDialog(None, new_name="plant.rbds", old_name="",
                              versions=0, results_runs=None)
    try:
        assert plain.screen_results_note is None
    finally:
        plain.deleteLater()


def test_opened_results_message_is_plural_aware_and_cleared_by_a_new_run(
        make_window, tmp_path, two_runs):
    win = make_window()
    win._open_path(str(_archive(tmp_path, two_runs[1])))
    assert win._statusbar.currentMessage().endswith("(2 runs)")
    _new_run(win, runs=1)
    assert "Opened saved results" not in win._statusbar.currentMessage()
    from raptor.core.fileio import rbdz as rz
    one = ResultsDock()
    rbd = load_rbd(FIXTURE)
    report_data: list = []
    logs, eor, fin = run_simulation_with_reports(
        rbd, num_runs=1, date="fixed", report_sink=report_data)
    one.set_results(logs, eor, fin, report_data=report_data, units="hours",
                    rbd=rbd)
    path = tmp_path / "one.rbdz"
    rz.write_archive(path, _model_text(), results=one.archive_payload())
    win2 = make_window()
    win2._open_path(str(path))
    assert win2._statusbar.currentMessage().endswith("(1 run)")


def test_save_results_tooltips_are_full_sentences(make_window, tmp_path,
                                                  two_runs):
    win = make_window()
    win._open_path(str(_plain(tmp_path)))
    tip = win._save_results_action.toolTip()
    assert "keeps the model only.\n\nUnavailable:" in tip
    old = make_window()
    old._open_path(str(_legacy_rbds(tmp_path, two_runs[1])))
    assert "still holds earlier results" in \
        old._save_results_action.toolTip()
    assert "still holds earlier results" in \
        old._remove_results_action.toolTip()


def test_the_rbds_tip_is_near_the_front():
    from raptor.gui.tips import TIPS
    index = next(i for i, t in enumerate(TIPS) if ".rbds" in t.text)
    assert index <= 1
