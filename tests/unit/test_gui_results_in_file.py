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


def _new_run(win, runs=1):
    report_data: list = []
    _logs, eor, fin = run_simulation_with_reports(
        load_rbd(FIXTURE), num_runs=runs, date="fixed",
        report_sink=report_data)
    win._results.set_results([], eor, fin, report_data=report_data,
                             units="hours", rbd=win._rbd)


def _chip(win) -> str:
    chip = win._results_chip
    return chip.text() if not chip.isHidden() else ""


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
    assert _chip(win) == "Results: not saved in file"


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
    assert _chip(win) == "Results: not saved in file"
    # On again: the next Save writes the results on screen and the flag.
    win._save_results_action.setChecked(True)
    assert win._save_file()
    read = rbdz.read_archive(path)
    assert read.results and read.manifest["save_results"] is True
    assert _chip(win).startswith("Results: saved in file (")


def test_save_follows_the_setting_for_an_rbds(make_window, tmp_path):
    win = make_window()
    path = _plain(tmp_path)
    win._open_path(str(path))
    win._mark_dirty()
    assert win._save_file()
    before = path.read_bytes()          # the model as this window saves it
    _new_run(win)
    assert win._dirty is False          # the file does not save results
    win._mark_dirty()
    assert win._save_file()
    assert "results" not in json.loads(path.read_text(encoding="utf-8"))
    assert path.read_bytes() == before
    win._save_results_action.setChecked(True)
    assert win._dirty is True
    assert win._save_file()
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["results"]["summary.json"]["num_runs"] == 1
    assert "save_results" not in doc            # implied by the results
    assert _chip(win).startswith("Results: saved in file (")
    assert "1 run of results included" in win._statusbar.currentMessage()
    # Reopening puts the results back on screen, like an .rbdz.
    win._close_current_file()
    assert not win._results.has_results()
    other = make_window()
    other._open_path(str(path))
    assert other._results.has_results() and other._results.run_count() == 1
    assert other._save_results is True and other._dirty is False
    assert _chip(other).startswith("Results: saved in file (")
    # A new run there makes it unsaved, and the chip says so.
    _new_run(other, runs=2)
    assert other._dirty is True
    assert _chip(other).startswith("Results: not yet saved (about ")
    assert _chip(other).endswith(" when saved)")


def test_clear_results_keeps_today_s_behaviour_and_says_so(
        make_window, tmp_path, two_runs):
    win = make_window()
    win._open_path(str(_archive(tmp_path, two_runs[1])))
    assert "still holds" in win._clear_results_action.toolTip()
    win._results.clear()
    assert win._dirty is True
    assert _chip(win) == "Results: removed on next Save"
    assert win._results_chip.toolTip() == (
        "The file still holds results; they are removed when you next "
        "save.")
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
    assert _chip(win) == "Results: not saved in file"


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


# -- the .rbds size warning --------------------------------------------------

@pytest.fixture
def big_rbds(make_window, tmp_path, monkeypatch):
    """An .rbds set to save results, with the warning threshold tiny."""
    monkeypatch.setattr(results_file_mixin, "RBDS_RESULTS_WARN_BYTES", 10)
    win = make_window()
    path = _plain(tmp_path)
    win._open_path(str(path))
    _new_run(win)
    win._save_results_action.setChecked(True)
    asked: list = []

    def answer(value):
        def ask(p, size, zsize):
            asked.append((p, size, zsize))
            return value
        monkeypatch.setattr(win, "_ask_rbds_results_size", ask)
    return win, path, asked, answer


def test_save_anyway_writes_the_results_and_asks_once(big_rbds):
    win, path, asked, answer = big_rbds
    answer("anyway")
    assert win._save_file()
    assert len(asked) == 1
    _p, size, zsize = asked[0]
    assert size > 10 and 0 < zsize < size
    assert "results" in json.loads(path.read_text(encoding="utf-8"))
    win._mark_dirty()
    assert win._save_file()
    assert len(asked) == 1                  # not again for this file


def test_save_without_results_turns_the_setting_off(big_rbds):
    win, path, asked, answer = big_rbds
    answer("without")
    assert win._save_file()
    assert len(asked) == 1
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert "results" not in doc and "save_results" not in doc
    assert win._save_results is False
    assert not win._save_results_action.isChecked()


def test_save_as_rbdz_opens_save_as_and_leaves_the_rbds(big_rbds,
                                                       monkeypatch):
    win, path, asked, answer = big_rbds
    before = path.read_bytes()
    answer("rbdz")
    calls: list = []
    monkeypatch.setattr(win, "_save_file_as",
                        lambda suffix=None: calls.append(suffix) or True)
    assert win._save_file()
    assert calls == [".rbdz"] and len(asked) == 1
    assert path.read_bytes() == before


def test_cancelling_the_size_question_writes_nothing(big_rbds):
    win, path, asked, answer = big_rbds
    before = path.read_bytes()
    answer(None)
    assert win._save_file() is False
    assert len(asked) == 1
    assert path.read_bytes() == before
    assert win._dirty is True


def test_the_size_question_names_both_sizes(make_window, tmp_path):
    win = make_window()
    box = win._rbds_size_box(str(tmp_path / "plant.rbds"),
                             12 * 1024 * 1024, 900 * 1024)
    try:
        assert "about 12.0 MB" in box.text()
        assert "about 900.0 KB (compressed)" in box.text()
        texts = [b.text() for b in box.buttons()]
        assert {"Save as .rbdz…", "Save without results",
                "Save anyway"} <= set(texts)
    finally:
        box.deleteLater()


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
    assert _chip(win) == "Results: not saved in file"
    assert "Removed the saved results" in win._statusbar.currentMessage()


def test_remove_results_from_an_rbds(make_window, tmp_path, yes):
    win = make_window()
    path = _plain(tmp_path)
    win._open_path(str(path))
    win._mark_dirty()
    assert win._save_file()
    plain = path.read_bytes()
    _new_run(win)
    win._save_results_action.setChecked(True)
    assert win._save_file()
    win._remove_results_action.trigger()
    assert path.read_bytes() == plain
    assert win._dirty is False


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

def test_the_file_view_shows_the_setting(make_window, tmp_path, two_runs):
    from raptor.gui.command_table import BACKSTAGE
    file_ids = dict(BACKSTAGE)["File"]
    assert "results.save_in_file" in file_ids
    assert "file.remove_results" in file_ids
    win = make_window()
    win._show_backstage("Home")
    win._backstage.close_view()
    win._open_path(str(_archive(tmp_path, two_runs[1])))
    from PySide6.QtWidgets import QPushButton
    buttons = win._backstage.findChildren(QPushButton, "BackstageNavItem")
    button = next(b for b in buttons
                  if "Save Results in File" in b.text())
    assert button.text() == "\u2611  Save Results in File: On"
    assert any(b.text() == "Remove Results from File…" and b.isEnabled()
               for b in buttons)
    button.click()
    assert win._save_results is False
    assert button.text() == "\u2610  Save Results in File: Off"
    assert not win._save_results_action.isChecked()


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
        assert "results are kept only in your model files" in \
            first._results_note.text()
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


def test_save_as_rbdz_says_the_rbds_is_unchanged_only_if_it_holds_results(
        make_window, tmp_path, monkeypatch):
    win = make_window()
    plain = _plain(tmp_path, "Plain.rbds")
    win._open_path(str(plain))
    _new_run(win)
    win._save_results_action.setChecked(True)
    assert win._save_file()                         # now holds results
    holding = plain
    win._statusbar.showMessage("Saved archive: Hospital.rbdz")
    win._current_file = str(tmp_path / "Hospital.rbdz")
    win._note_original_unchanged(str(holding))
    msg = win._statusbar.currentMessage()
    assert msg == ("Saved archive: Hospital.rbdz — Plain.rbds is unchanged "
                   "and still holds its earlier results.")
    empty = _plain(tmp_path, "Empty.rbds")
    win._statusbar.showMessage("Saved archive: Hospital.rbdz")
    win._note_original_unchanged(str(empty))
    assert win._statusbar.currentMessage() == "Saved archive: Hospital.rbdz"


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
