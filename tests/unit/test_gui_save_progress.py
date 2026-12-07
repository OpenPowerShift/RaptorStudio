"""Saving an .rbdz runs off the GUI thread, with progress, and is safe."""
from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

from raptor.core.fileio import rbdz
from raptor.core.fileio.model_file import load_model_file
from raptor.gui.ui import save_progress

DC1 = Path(__file__).resolve().parents[2] / "new_docs/models/DC1.rbds"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    from raptor.api import history as api_history
    from raptor.core.history import HistoryStore
    from raptor.gui.ui import msgbox, settings
    from raptor.gui.ui.main_window import MainWindow
    store = HistoryStore(tmp_path / "history")
    monkeypatch.setattr(api_history, "default_store", lambda: store)
    settings.set_value("startup/show_start_page", False)
    monkeypatch.setattr(msgbox, "warning", lambda *a, **k: None)
    errors: list[str] = []
    monkeypatch.setattr(msgbox, "critical",
                        lambda _w, _t, text, *a, **k: errors.append(text))
    win = MainWindow()
    win._test_errors = errors
    target = tmp_path / "plant.rbdz"
    win._load_into_app(load_model_file(str(DC1)), str(target))
    win._results.archive_payload = lambda: {"events.txt": ["a line"] * 50}
    win._mark_dirty()
    yield win
    win._dirty = False
    win.close()


def _slow_writer(monkeypatch, probes, hold_ms=700):
    """write_archive stand-in that waits on the GUI thread's probes."""
    real = rbdz.write_archive
    gate = threading.Event()
    seen: dict = {"thread": None}

    def fake(path, text, **kw):
        seen["thread"] = threading.current_thread()
        kw["progress"](50, 100)
        gate.wait(10)
        return real(path, text, **kw)

    monkeypatch.setattr(rbdz, "write_archive", fake)
    for ms, fn in probes:
        QTimer.singleShot(ms, fn)
    QTimer.singleShot(hold_ms, gate.set)
    return seen


def test_save_runs_on_a_worker_and_the_window_keeps_running(
        window, monkeypatch):
    ticks: list[int] = []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start(10)
    seen = _slow_writer(monkeypatch, [])
    window._save_file()
    timer.stop()
    assert seen["thread"] is not threading.main_thread()
    assert len(ticks) > 20          # the GUI thread was free throughout
    assert not window._dirty
    assert Path(window._current_file).exists()


def test_input_that_edits_or_runs_is_held_back_until_the_save_ends(
        window, monkeypatch):
    probe: dict = {}

    def during():
        probe["saving"] = window._save_in_progress
        probe["may_run"] = window._run_may_start()
        probe["refuse"] = window._refuse_during_run("open another file")
        key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete,
                        Qt.KeyboardModifier.NoModifier)
        probe["key_blocked"] = QApplication.sendEvent(window, key)
        press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(5, 5),
                            QPointF(5, 5), Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)
        probe["click_blocked"] = QApplication.sendEvent(
            window._diagram_dock.view.viewport(), press)
        before = window._undo_stack.count()
        probe["undo_count_same"] = before == window._undo_stack.count()

    _slow_writer(monkeypatch, [(200, during)])
    window._save_file()
    assert probe["saving"] is True
    assert probe["may_run"] is False
    assert probe["refuse"] is True
    assert probe["key_blocked"] is True
    assert probe["click_blocked"] is True
    assert window._save_in_progress is False
    assert window._run_may_start() is True


def test_progress_bar_shows_only_for_a_slow_save(window, monkeypatch):
    made: list = []
    real = save_progress.SaveProgressBar

    class Spy(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    monkeypatch.setattr(save_progress, "SaveProgressBar", Spy)
    window._save_file()             # small: done well inside 300 ms
    assert made == []
    window._mark_dirty()
    texts: list[str] = []
    _slow_writer(monkeypatch, [
        (500, lambda: texts.append(
            (made[0].label.text(), made[0].bar.value())
            if made else ("no bar", -1)))])
    window._save_file()
    assert len(made) == 1
    label, value = texts[0]
    assert "50 %" in label and "plant.rbdz" in label and value == 50
    assert not made[0].isVisible()          # removed once the save ended


def test_the_load_bar_says_loading_not_saving(qapp):
    bar = save_progress.SaveProgressBar("plant.rbdz", kind="load")
    bar.update_progress(50, 100)
    assert "Loading plant.rbdz" in bar.label.text()
    assert "50 %" in bar.label.text() and bar.bar.value() == 50
    bar.deleteLater()


def test_failure_keeps_the_window_dirty_and_shows_the_error(
        window, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(rbdz, "write_archive", boom)
    window._save_file()
    assert window._dirty
    assert any("disk full" in e for e in window._test_errors)
    assert window._save_in_progress is False


def test_closing_during_a_save_waits_then_closes(window, monkeypatch):
    results: dict = {}

    def during():
        from PySide6.QtGui import QCloseEvent
        ev = QCloseEvent()
        window.closeEvent(ev)
        results["ignored"] = not ev.isAccepted()
        results["flag"] = window._close_after_save

    closed: list[int] = []
    monkeypatch.setattr(window, "close", lambda: closed.append(1) or True)
    _slow_writer(monkeypatch, [(100, during)])
    window._save_file()
    assert results == {"ignored": True, "flag": True}
    assert not window._dirty
    QApplication.processEvents()
    QApplication.processEvents()
    assert closed == [1]                    # the deferred close was queued


def test_save_version_now_waits_for_the_save(window, monkeypatch):
    _slow_writer(monkeypatch, [], hold_ms=400)
    assert window._save_for_history() is True
    assert not window._dirty
    assert Path(window._current_file).exists()


def test_save_as_a_second_time_during_a_save_is_ignored(window, monkeypatch):
    calls: list = []
    monkeypatch.setattr(
        window, "_make_file_dialog",
        lambda *a, **k: calls.append(1) or (_ for _ in ()).throw(
            AssertionError("dialog opened while saving")))
    _slow_writer(monkeypatch, [(100, window._save_file_as),
                               (150, window._save_file)])
    window._save_file()
    assert calls == []


def _history_dialog(window, qapp):
    from raptor.gui.ui.history_dialog import HistoryDialog
    window._save_file()                     # the file must exist
    return HistoryDialog(window, window._current_file,
                         current_model=window._rbd,
                         save_current=window._save_for_history,
                         current_state=window._history_current_state)


def test_save_version_now_shows_progress_in_the_dialog_for_both_phases(
        window, qapp, monkeypatch):
    dialog = _history_dialog(window, qapp)
    from raptor.gui.ui import save_version_dialog
    monkeypatch.setattr(
        save_version_dialog, "ask_save_version",
        lambda *a, **k: save_version_dialog.SaveVersionChoice(label="v1"))
    window._mark_dirty()
    probes: dict = {}

    def bars():
        return dialog.findChildren(save_progress.SaveProgressBar)

    def during_save():
        probes["save_working"] = dialog._working
        probes["save_btn_enabled"] = dialog._snapshot_btn.isEnabled()
        probes["save_close_enabled"] = dialog._close_box.isEnabled()
        probes["save_bar"] = [b.label.text() for b in bars()]
        dialog.done(0)                      # closing mid-save is refused
        probes["still_open_1"] = dialog._working

    _slow_writer(monkeypatch, [(500, during_save)], hold_ms=800)

    real = dialog._store.record
    gate = threading.Event()
    recording = threading.Event()

    def slow_record(file, **kw):
        kw["progress"](50, 100)
        recording.set()
        gate.wait(10)
        return real(file, **kw)

    monkeypatch.setattr(dialog._store, "record", slow_record)

    def during_record():
        # Probe once the record phase has really started (and its progress
        # has reached the dialog), then let it finish. Fixed 1400/1500 ms
        # timers raced on a busy CI runner: the release could run first,
        # so the probe fired after the dialog had closed.
        if not recording.is_set() or not any(
                "Saving version" in b.label.text() for b in bars()):
            QTimer.singleShot(20, during_record)
            return
        probes["rec_working"] = dialog._working
        probes["rec_bar"] = [b.label.text() for b in bars()]
        probes["rec_hist_enabled"] = dialog._list.isEnabled()
        dialog.done(0)
        probes["still_open_2"] = dialog._working
        gate.set()

    QTimer.singleShot(0, during_record)
    QTimer.singleShot(15000, gate.set)      # never hang the suite
    dialog._snapshot_now()

    assert probes["save_working"] and not probes["save_btn_enabled"]
    assert not probes["save_close_enabled"] and probes["still_open_1"]
    assert any("plant.rbdz" in t and "50 %" in t for t in probes["save_bar"])
    assert probes["rec_working"] and probes["still_open_2"]
    assert any("Saving version" in t and "50 %" in t
               for t in probes["rec_bar"])
    assert not probes["rec_hist_enabled"]
    # finished: controls are back, the new version is listed and selected
    assert not dialog._working and dialog._snapshot_btn.isEnabled()
    assert dialog._close_box.isEnabled() and dialog._list.isEnabled()
    assert len(dialog._snapshots) == 1 and dialog._snapshots[0].label == "v1"
    assert dialog.findChildren(save_progress.SaveProgressBar) == [] or \
        all(not b.isVisible() for b in
            dialog.findChildren(save_progress.SaveProgressBar))


def test_save_version_now_failure_reenables_the_dialog(
        window, qapp, monkeypatch):
    dialog = _history_dialog(window, qapp)
    from raptor.gui.ui import save_version_dialog
    monkeypatch.setattr(
        save_version_dialog, "ask_save_version",
        lambda *a, **k: save_version_dialog.SaveVersionChoice(label="v"))

    def boom(*a, **k):
        raise OSError("history disk full")

    monkeypatch.setattr(dialog._store, "record", boom)
    dialog._snapshot_now()
    assert not dialog._working and dialog._snapshot_btn.isEnabled()
    assert "history disk full" in dialog._note.text()


def test_wheel_over_editable_widgets_is_held_back_during_a_save(
        window, monkeypatch):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QSpinBox
    spin = QSpinBox(window)
    spin.setRange(0, 100)
    spin.setValue(10)
    spin.show()
    probe: dict = {}

    def during():
        def wheel():
            return QWheelEvent(
                QPointF(3, 3), QPointF(3, 3), QPoint(0, 0), QPoint(0, 120),
                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase, False)
        probe["spin"] = QApplication.sendEvent(spin, wheel())
        probe["canvas"] = QApplication.sendEvent(
            window._diagram_dock.view.viewport(), wheel())
        probe["value"] = spin.value()

    _slow_writer(monkeypatch, [(200, during)])
    window._save_file()
    assert probe["spin"] is True and probe["value"] == 10
    assert probe["canvas"] is not None        # the canvas still gets wheel
    window.close()


def test_progress_past_an_estimated_total_is_not_a_flood(qapp):
    job = save_progress.WorkerJob(lambda p: None)
    seen: list = []
    job.progressed.connect(lambda d, t: seen.append((d, t)),
                           Qt.ConnectionType.DirectConnection)
    for done in range(100, 5000):
        job.progress(done, 100)         # total underestimated
    assert len(seen) <= 3


def test_one_progress_view_when_a_dialog_mirrors_the_save(
        window, monkeypatch):
    made: list = []
    real = save_progress.SaveProgressBar

    class Spy(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    monkeypatch.setattr(save_progress, "SaveProgressBar", Spy)
    got: list = []
    save_progress.save_progress_sinks(window).append(
        lambda d, t: got.append((d, t)))
    window._mark_dirty()
    _slow_writer(monkeypatch, [])
    window._save_file()
    assert got                           # the dialog's sink was fed
    assert made == []                    # and the status bar stayed quiet


def test_the_sinks_exist_before_the_first_save(window):
    assert save_progress.save_progress_sinks(window) == []
    assert window._save_progress_sinks == []


def test_a_shortcut_to_an_action_is_held_back_during_a_save(
        window, monkeypatch):
    """Shortcuts are delivered to the QAction, not a widget: the lock must
    sit on the actions too, now that it is not an application-wide filter
    (#142 forbids one)."""
    from PySide6.QtGui import QAction, QKeySequence, QShortcutEvent
    action = next(a for a in window.findChildren(QAction)
                  if not a.shortcut().isEmpty() and a.isEnabled())
    fired: list[bool] = []
    action.triggered.connect(lambda *_a: fired.append(True))
    probe: dict = {}

    def during():
        event = QShortcutEvent(QKeySequence(action.shortcut()), 0, False)
        probe["blocked"] = QApplication.sendEvent(action, event)

    _slow_writer(monkeypatch, [(200, during)])
    window._save_file()
    assert probe["blocked"] is True
    assert fired == []
    # After the save the filter is gone and the action works again.
    QApplication.sendEvent(
        action, QShortcutEvent(QKeySequence(action.shortcut()), 0, False))
    assert fired == [True]


def test_scrolling_and_middle_drag_panning_during_a_save_do_not_raise(
        window, monkeypatch):
    """User report: scrolling mid-save showed "SyntaxError: Error evaluating
    `PySide6.QtCore.QPointF.operator-`".  The save's input lock swallows the
    middle-button press, so the canvas never set its pan anchor (still
    None); the mouse moves that follow, with the middle button held, still
    pass the lock, and `event.position() - None` failed inside PySide's
    TypeError formatting.  Exceptions in Qt handlers reach sys.excepthook."""
    import sys
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QWheelEvent
    view = window._diagram_dock.view
    minimap = window._diagram_dock._minimap
    seen: list = []
    probe: dict = {}
    old_hook = sys.excepthook
    monkeypatch.setattr(sys, "excepthook", lambda *exc: seen.append(exc))

    def mouse(kind, pos, button, buttons):
        return QMouseEvent(kind, QPointF(*pos), QPointF(*pos), button,
                           buttons, Qt.KeyboardModifier.NoModifier)

    def wheel(dy):
        return QWheelEvent(
            QPointF(20, 20), QPointF(20, 20), QPoint(0, 0), QPoint(0, dy),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False)

    def during():
        probe["saving"] = window._save_in_progress
        mid = Qt.MouseButton.MiddleButton
        vp = view.viewport()
        h0 = view.horizontalScrollBar().value()
        probe["press_blocked"] = QApplication.sendEvent(
            vp, mouse(QEvent.Type.MouseButtonPress, (50, 50), mid, mid))
        for x in (60, 80, 100):
            QApplication.sendEvent(
                vp, mouse(QEvent.Type.MouseMove, (x, 50),
                          Qt.MouseButton.NoButton, mid))
        probe["panned"] = view.horizontalScrollBar().value() != h0
        QApplication.sendEvent(
            vp, mouse(QEvent.Type.MouseButtonRelease, (100, 50), mid,
                      Qt.MouseButton.NoButton))
        for dy in (120, -120):
            QApplication.sendEvent(vp, wheel(dy))
            QApplication.sendEvent(minimap.viewport(), wheel(dy))
        view.verticalScrollBar().setValue(
            view.verticalScrollBar().value() + 30)
        QApplication.processEvents()

    _slow_writer(monkeypatch, [(200, during)])
    window._save_file()
    sys.excepthook = old_hook
    assert probe["saving"] is True
    assert probe["press_blocked"] is True
    assert seen == [], [f"{e[0].__name__}: {e[1]}" for e in seen]
    # The drag still pans the canvas (scrolling stays live during a save).
    assert probe["panned"] is True
