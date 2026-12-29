"""Opening an `.rbdz` puts the saved result set back on the Results dock."""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio import rbdz
from raptor.core.fileio.rbd import load_rbd
from raptor.core.run_manifest import manifest_digest
from raptor.gui.ui.file_io_mixin import FileIoMixin, _suffix_for_filter
from raptor.gui.ui.results import ResultsDock

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURE = os.path.join(REPO, "tests/golden/TwoBlockRedundancy/input.rbd")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def two_runs(qapp):
    """A live two-run result set, plus the model that produced it."""
    rbd = load_rbd(FIXTURE)
    report_data: list = []
    logs, eor, fin = run_simulation_with_reports(
        rbd, num_runs=2, date="fixed", report_sink=report_data)
    live = ResultsDock()
    live.set_results(logs, eor, fin, report_data=report_data, units="hours",
                     rbd=rbd)
    return rbd, live


def test_archive_payload_reports_progress_per_run(qapp, two_runs):
    """The status chip estimates the saved size from this payload; the
    callback is what keeps the window painting while a large batch's
    per-element details are converted."""
    _rbd, live = two_runs
    seen: list[bool] = []
    assert live.archive_payload(progress=lambda: seen.append(True))
    assert len(seen) == live.run_count()


def test_archive_round_trip_restores_the_overview_and_runs(
        qapp, two_runs, tmp_path):
    rbd, live = two_runs
    payload = live.archive_payload()
    assert payload is not None and "summary.json" in payload
    archive = tmp_path / "two.rbdz"
    rbdz.write_archive(archive, "model placeholder", results=payload)

    # The archive's model entry is irrelevant to this test; read the result
    # entries back exactly as the GUI does.
    files, _ = rbdz.extract_results(archive, tmp_path / "extracted")
    summary = json.loads(files["summary.json"].read_text())
    saved = ResultsDock()
    assert saved.set_archive_results(files, summary, rbd=rbd)
    assert saved._report_data and saved.run_count() == 2
    assert saved._cards["Availability"]._value.text() == \
        live._cards["Availability"]._value.text()
    assert len(saved._event_logs) == 2
    assert saved._final_lines
    # A reopened archive can be saved again without losing its runs.
    again = saved.archive_payload()
    assert again is not None
    assert json.loads(again["summary.json"])["num_runs"] == 2


def test_archive_summary_names_the_run_and_keeps_its_time(
        qapp, two_runs, tmp_path):
    rbd, live = two_runs
    # A run manifest is what makes a result set self-describing; give this
    # one the fields the archive's summary should carry.
    manifest = {"model_hash": "abc123", "model_name": "two.rbd",
                "experiment": {"start_stats": 0}}
    live.set_results(live._event_logs, live._eor_lines, live._final_lines,
                     report_data=live._report_data, units="hours",
                     manifest=manifest, rbd=rbd)
    payload = live.archive_payload()
    summary = json.loads(payload["summary.json"])
    assert summary["format"] == rbdz.RESULTS_FORMAT_ID
    assert summary["version"] == rbdz.RESULTS_VERSION
    assert summary["run_id"] == manifest_digest(manifest)
    assert summary["model_hash"] == "abc123"
    assert summary["num_runs"] == 2
    assert summary["run_at"]
    # Events travel as lines, not as one giant joined string, built a run at
    # a time each time they are read (the save may measure, then write).
    events = payload["events.txt"]
    assert not isinstance(events, (str, bytes))
    lines = list(events)
    assert lines and lines == list(events)

    archive = tmp_path / "two.rbdz"
    rbdz.write_archive(archive, "model placeholder", results=payload)
    files, _ = rbdz.extract_results(archive, tmp_path / "extracted")
    saved = ResultsDock()
    assert saved.set_archive_results(files, summary, rbd=rbd)
    assert saved._run_at == datetime.fromisoformat(summary["run_at"])
    assert saved._manifest["model_hash"] == "abc123"


def test_saved_results_name_the_file_without_its_folder(
        qapp, two_runs, archive_window):
    """The full path names folders of the computer it ran on (#815)."""
    rbd, live = two_runs
    win = archive_window[0]
    win._current_file = "/home/jo/Client Acme/plant.rbds"
    win._present_run_results(live._event_logs, live._eor_lines,
                             live._final_lines, live._report_data)
    payload = win._results.archive_payload()
    assert json.loads(payload["summary.json"])["model_name"] == "plant.rbds"
    assert "Acme" not in "\n".join(payload["events.txt"])

    # Results saved with a path lose it when they are saved again.
    old = ResultsDock()
    summary = json.loads(live.archive_payload()["summary.json"])
    for path in ("/home/jo/Acme/plant.rbds", r"C:\Acme\plant.rbds"):
        old.set_archive_results({}, summary | {"model_name": path}, rbd=rbd)
        assert old._source_file_name == "plant.rbds"


def test_save_dialog_filter_chooses_its_own_extension():
    assert _suffix_for_filter(
        "RAPTOR Studio Models and Results (*.rbdz)", ".rbds") == ".rbdz"
    assert _suffix_for_filter(
        "RAPTOR Studio Models (*.rbds)", ".rbdz") == ".rbds"
    assert _suffix_for_filter("Classic RAPTOR (*.rbd)", ".rbds") == ".rbd"
    assert _suffix_for_filter("", ".rbds") == ".rbds"


def test_save_message_says_what_the_archive_contains(qapp, two_runs):
    _rbd, live = two_runs

    class _Host:
        _results = live
        _save_results = True        # the file's "Save results in this file"

        def _file_holds_results(self) -> bool:
            return False

    message, timeout = FileIoMixin._save_message(_Host(), "plant.rbdz")
    assert "2 runs of results included" in message
    assert timeout > 0
    # An .rbds keeps the model only, and says so when results are on screen.
    assert FileIoMixin._save_message(_Host(), "plant.rbds")[0] == \
        "Saved: plant.rbds (model only — save as .rbdz to keep results)"
    _Host._save_results = False
    assert "results left out" in \
        FileIoMixin._save_message(_Host(), "plant.rbdz")[0]
    _Host._save_results = True

    empty = ResultsDock()
    _Host._results = empty
    assert "model only" in FileIoMixin._save_message(_Host(), "plant.rbdz")[0]


@pytest.fixture(scope="module")
def analysed_runs(qapp):
    """A run with capacity, cost and weak-link data to archive."""
    rbd = load_rbd(os.path.join(REPO, "tests/golden/Capacity3/input.rbd"))
    rbd.sections["SYSTEM_DATA"].rows[0]["weakAnalysis"] = "TRUE"
    report_data: list = []
    caps: list = []
    logs, eor, fin = run_simulation_with_reports(
        rbd, num_runs=2, date="fixed", report_sink=report_data,
        capacity_sink=caps)
    live = ResultsDock()
    live.set_results(logs, eor, fin, report_data=report_data, units="hours",
                     cap_lines=caps, rbd=rbd)
    return rbd, live


def test_an_archive_restores_the_structured_analyses(
        qapp, analysed_runs, tmp_path):
    """Capacity, Cost and Weak Link read objects, not report text; the
    archive carries them so reopening shows the pages, not a 'no analysis'
    note."""
    from PySide6.QtWidgets import QTableWidget
    rbd, live = analysed_runs
    first = live._report_data[0]
    assert first.capacity is not None, "fixture has no capacity analysis"
    assert first.cost is not None, "fixture has no cost analysis"
    assert first.weak_stats, "fixture has no weak-link analysis"

    payload = live.archive_payload()
    assert payload is not None
    archive = tmp_path / "analysed.rbdz"
    rbdz.write_archive(archive, "model placeholder", results=payload)
    files, _ = rbdz.extract_results(archive, tmp_path / "extracted")
    summary = json.loads(files["summary.json"].read_text())

    saved = ResultsDock()
    assert saved.set_archive_results(files, summary, rbd=rbd)
    restored = saved._report_data[0]
    assert restored.capacity is not None
    assert restored.capacity.nodes[restored.capacity.system_node_id].ave_flow \
        == first.capacity.nodes[first.capacity.system_node_id].ave_flow
    assert restored.cost is not None
    assert restored.cost.grand_total == first.cost.grand_total
    assert restored.weak_stats
    assert restored.weak_nodes
    # the pages build their tables instead of the explanatory note
    assert saved._build_capacity_page().findChildren(QTableWidget)
    assert saved._build_cost_page().findChildren(QTableWidget)
    assert saved._build_weak_page().findChildren(QTableWidget)
    # the weak-link denominator survives, so Reliability is not 100%
    assert restored.missions_attempted == first.missions_attempted
    # Save As after opening must be able to serialise the restored objects
    again = saved.archive_payload()
    assert again is not None



def test_the_cost_page_reads_the_fold_not_every_run(qapp, analysed_runs):
    """A live `RunBatch` carries the averaged cost picture in its totals;
    the page must not load every run's spooled cost maps to rebuild it."""
    from PySide6.QtWidgets import QTableWidget

    from raptor.core.engine.run_figures import RunBatch

    rbd, live = analysed_runs
    batch = RunBatch()
    for row in live._report_data:
        batch.append(row)
    dock = ResultsDock()
    dock._report_data = batch
    dock._rbd = rbd
    dock._units = "hours"
    original = batch._spool.read

    def boom(_i):
        raise AssertionError("a run's spooled cost detail was loaded")

    batch._spool.read = boom
    try:
        assert dock._build_cost_page().findChildren(QTableWidget)
    finally:
        batch._spool.read = original
        batch.close()
        dock.deleteLater()
        qapp.processEvents()


def test_saving_after_a_new_run_does_not_keep_the_old_runs_files(
        qapp, two_runs, tmp_path):
    """Re-saving a reopened archive keeps its entries; after a NEW run the
    old run's event log (and drivers, plots...) must not be carried into
    the archive beside the new run's figures."""
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    rbd, live = two_runs
    archive = tmp_path / "old.rbdz"
    rbdz.write_archive(archive, "model placeholder",
                       results=live.archive_payload())
    settings.set_value("startup/show_start_page", False)
    win = MainWindow()
    try:
        win._load_into_app(load_rbd(FIXTURE), None)
        assert win._restore_archive_results(str(archive))
        assert "events.txt" in win._archive_files
        win._save_results = True       # "Save results in this file"
        resaved = tmp_path / "resaved.rbdz"
        assert win._write_model(str(resaved))
        assert "events.txt" in rbdz.read_results(resaved).results

        # A new run with the event log off replaces the result set.
        report_data: list = []
        _logs, eor, fin = run_simulation_with_reports(
            load_rbd(FIXTURE), num_runs=1, date="fixed",
            report_sink=report_data)
        win._results.set_results([], eor, fin, report_data=report_data,
                                 units="hours", rbd=rbd)
        fresh = tmp_path / "fresh.rbdz"
        assert win._write_model(str(fresh))
        results = rbdz.read_results(fresh).results
        assert "events.txt" not in results
        summary = json.loads(results["summary.json"])
        assert summary["num_runs"] == 1
    finally:
        win._dirty = False
        win.close()


def test_reading_a_large_archive_keeps_the_window_responsive(
        qapp, two_runs, tmp_path, monkeypatch):
    """Decompressing saved results runs off the GUI thread, with progress:
    a large archive must not look frozen after the model has loaded."""
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow

    _rbd, live = two_runs
    archive = tmp_path / "large.rbdz"
    rbdz.write_archive(archive, "model placeholder",
                       results=live.archive_payload())
    seen: dict = {}
    gate = threading.Event()
    real = rbdz.extract_results

    def slow(path, destination, **kwargs):
        seen["thread"] = threading.current_thread()
        gate.wait(10)
        return real(path, destination, **kwargs)

    monkeypatch.setattr(rbdz, "extract_results", slow)
    settings.set_value("startup/show_start_page", False)
    win = MainWindow()
    try:
        win._load_into_app(load_rbd(FIXTURE), None)
        ticks: list[int] = []
        timer = QTimer()
        timer.timeout.connect(lambda: ticks.append(1))
        timer.start(10)
        QTimer.singleShot(200, gate.set)
        assert win._restore_archive_results(str(archive))
        timer.stop()
        assert seen["thread"] is not threading.main_thread()
        assert len(ticks) > 3        # the GUI thread painted while it read
        assert win._results.run_count() == 2
    finally:
        gate.set()
        win._dirty = False
        win.close()


# -- an open archive: Save records no version; a new run makes it unsaved ----
@pytest.fixture
def archive_window(qapp, two_runs, tmp_path, monkeypatch):
    """A window with a temp .rbdz opened through the real open path, and a
    history store that is not the user's."""
    import raptor.api.history as api_history
    from raptor.core.fileio import rbds as rbds_io
    from raptor.core.history import HistoryStore
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    store = HistoryStore(tmp_path / "history")
    monkeypatch.setattr(api_history, "default_store", lambda: store)
    rbd, live = two_runs
    archive = tmp_path / "plant.rbdz"
    # An archive saved by this version: on the fixed grid already, so
    # opening it does not convert (and so change) the model.
    from raptor.core.fileio import view_transform
    model = load_rbd(FIXTURE)
    view_transform.ensure(model)
    rbdz.write_archive(archive, rbds_io.render_for_save(model),
                       results=live.archive_payload())
    settings.set_value("startup/show_start_page", False)
    win = MainWindow()
    win._open_path(str(archive))
    yield win, archive, store, rbd
    win._dirty = False
    win._file_results_bytes = 0     # no pending removal to ask about
    win.close()


def _new_run(win, rbd, runs=1):
    report_data: list = []
    _logs, eor, fin = run_simulation_with_reports(
        load_rbd(FIXTURE), num_runs=runs, date="fixed",
        report_sink=report_data)
    win._results.set_results([], eor, fin, report_data=report_data,
                             units="hours", rbd=rbd)


def test_viewing_a_freshly_opened_archive_is_not_unsaved(archive_window):
    win, archive, store, _rbd = archive_window
    assert win._results._archive_source
    assert win._dirty is False
    assert "*" not in win.windowTitle()
    assert [s.reason for s in store.snapshots(archive)] == []


def test_saving_an_archive_records_no_version(archive_window):
    win, archive, store, _rbd = archive_window
    assert win._write_model(str(archive))
    assert store.snapshots(archive) == []


def test_a_new_run_makes_an_open_archive_unsaved(archive_window):
    win, _archive, _store, rbd = archive_window
    _new_run(win, rbd)
    assert win._dirty is True
    assert "*" in win.windowTitle()


def test_clearing_the_results_of_an_open_archive_makes_it_unsaved(
        archive_window):
    win, _archive, _store, _rbd = archive_window
    win._results.clear()
    assert win._dirty is True


def test_save_version_now_after_a_new_run_saves_the_new_results_in_the_file(
        archive_window, monkeypatch):
    """open -> Save version now "A" -> run again -> "B": the new results are
    saved in the archive itself first, and the versions are kept inside
    it (model only unless asked; "B" keeps the new run's results)."""
    from raptor.core.fileio import rbdz_versions as rv
    from raptor.gui.ui import save_version_dialog
    from raptor.gui.ui.save_version_dialog import SaveVersionChoice
    win, archive, store, rbd = archive_window
    answers = iter([SaveVersionChoice("A", "", False),
                    SaveVersionChoice("B", "", True)])
    monkeypatch.setattr(save_version_dialog, "ask_save_version",
                        lambda *a, **k: next(answers))
    dialog = win._history_dialog()
    try:
        dialog._snapshot_now()
        _new_run(win, rbd, runs=1)
        dialog._snapshot_now()
    finally:
        dialog.deleteLater()
    versions = rv.list_versions(archive)
    assert [(v.label, v.has_results) for v in versions] == [
        ("B", True), ("A", False)]
    assert store.snapshots(archive) == []           # nothing on the side
    saved = json.loads(rbdz.read_results(archive).results["summary.json"])
    assert saved["num_runs"] == 1
    files = rv.extract_version_results(archive, versions[0].id,
                                       archive.parent / "b")
    assert json.loads(files["summary.json"].read_text())["num_runs"] == 1
    assert win._dirty is False


def test_plain_models_are_unaffected_by_results(qapp, tmp_path, two_runs):
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    rbd, _live = two_runs
    settings.set_value("startup/show_start_page", False)
    win = MainWindow()
    try:
        win._load_into_app(load_rbd(FIXTURE), None)
        _new_run(win, rbd)
        assert win._dirty is False
    finally:
        win._dirty = False
        win.close()


def test_current_row_of_an_archive_ignores_the_results_on_screen(
        archive_window):
    """Versions keep the model only, so a new run leaves Current the same
    as the version; the window is unsaved (the file saves results)."""
    from raptor.gui.ui import history_dialog as history_ui
    win, archive, store, rbd = archive_window
    store.record(archive, reason="manual")

    def dialog():
        return history_ui.HistoryDialog(
            win, str(archive), store, current_model=win._rbd,
            current_state=win._history_current_state)

    first = dialog()._list.item(0).text()
    assert "same model as " in first and "unsaved" not in first
    _new_run(win, rbd, runs=1)
    text = dialog()._list.item(0).text()
    assert "same model as " in text and "unsaved changes" in text


def test_a_run_finishing_during_a_save_leaves_the_window_unsaved(
        archive_window, monkeypatch):
    """The file holds the results from before the run; marking the window
    clean would hide that until the user lost the new run."""
    import time

    from PySide6.QtCore import QTimer
    win, _archive, _store, rbd = archive_window
    real = rbdz.write_archive

    def slow(path, text, **kw):
        time.sleep(0.5)
        return real(path, text, **kw)

    monkeypatch.setattr(rbdz, "write_archive", slow)
    QTimer.singleShot(150, lambda: _new_run(win, rbd))
    win._mark_dirty()
    assert win._save_file() is True
    assert win._dirty is True
    assert "*" in win.windowTitle()
    # A second, quiet save now clears it.
    monkeypatch.setattr(rbdz, "write_archive", real)
    assert win._save_file() is True
    assert win._dirty is False


def test_a_save_with_nothing_new_still_clears_the_flag(archive_window):
    win, _archive, _store, _rbd = archive_window
    win._mark_dirty()
    assert win._save_file() is True
    assert win._dirty is False


def test_a_full_disk_on_save_gets_the_plain_message(
        archive_window, monkeypatch):
    import errno

    from raptor.gui.ui import msgbox
    win, _archive, _store, _rbd = archive_window
    texts: list[str] = []
    monkeypatch.setattr(msgbox, "critical",
                        lambda _w, _t, text, *a, **k: texts.append(text))

    def boom(*a, **k):
        try:
            raise OSError(errno.ENOSPC, "No space left on device")
        except OSError as exc:
            raise RuntimeError("write failed") from exc

    monkeypatch.setattr(rbdz, "write_archive", boom)
    win._mark_dirty()
    assert win._save_file() is False
    assert "disk is full" in texts[0] and "Errno" not in texts[0]
    assert win._dirty is True


def test_results_on_a_restored_archive_make_it_unsaved(archive_window):
    """After a restore reloads the file, `_load_into_app` forgets the
    archive baseline; arming it again is what makes the next run count."""
    win, archive, _store, rbd = archive_window
    win._load_into_app(win._open_model_any(str(archive)), str(archive))
    _new_run(win, rbd)
    assert win._dirty is False           # the gap: baseline not armed
    win._arm_archive_baseline(str(archive))
    win._results.clear()
    _new_run(win, rbd)
    assert win._dirty is True


def test_save_as_an_archive_without_its_results(archive_window, tmp_path,
                                               monkeypatch):
    """Save As can leave the results out; a plain Save of that archive then
    does the same, and the message says so."""
    from raptor.gui.ui import save_options
    win, archive, _store, _rbd = archive_window
    assert win._results.has_results()
    asked = []

    def fake_ask(parent, **kwargs):
        asked.append(kwargs)
        return save_options.SaveOptions(include_results=False)

    class _Dialog:
        def selectFile(self, *_a):  # noqa: N802
            pass

        def exec(self):
            return 1

        def selectedFiles(self):  # noqa: N802
            return [str(tmp_path / "bare.rbdz")]

        def selectedNameFilter(self):  # noqa: N802
            return ""
    monkeypatch.setattr(save_options, "ask_save_options", fake_ask)
    monkeypatch.setattr(win, "_make_file_dialog", lambda *a, **k: _Dialog())
    assert win._save_file_as()
    assert asked and asked[0]["results_runs"] == 2
    assert asked[0]["versions"] == 0
    bare = rbdz.read_archive(tmp_path / "bare.rbdz")
    assert not bare.results
    assert "results" not in (bare.manifest or {})
    assert "model only" in win._statusbar.currentMessage()
    assert "results left out" in win._statusbar.currentMessage()
    # Plain Save repeats the choice.
    win._dirty = True
    assert win._save_file()
    assert not rbdz.read_archive(tmp_path / "bare.rbdz").results
    # The original archive keeps its results.
    assert rbdz.read_archive(archive).results


def test_opening_a_file_with_results_turns_the_setting_on(archive_window):
    win, archive, _store, _rbd = archive_window
    assert win._save_results is True
    win._save_results = False
    win._file_results_bytes = 0
    win._close_current_file()
    assert win._save_results is False
    win._open_path(str(archive))
    assert win._save_results is True
