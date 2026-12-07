"""Version History: in-file versions, the Current row and short text."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton

from raptor.api import history
from raptor.core.fileio import rbds
from raptor.core.fileio import rbds_versions as rv
from raptor.core.fileio.model_file import load_model_file
from raptor.core.fileio.version_edits import NewVersion, VersionEdits
from raptor.gui.ui.history_dialog import HistoryDialog

DC1 = Path(__file__).resolve().parents[2] / "new_docs/models/DC1.rbds"
GOLDEN_RBD = (Path(__file__).resolve().parents[2]
              / "tests/golden/TwoBlockRedundancy/input.rbd")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch):
    from raptor.gui.ui import msgbox, settings
    from raptor.gui.ui.main_window import MainWindow
    settings.set_value("startup/show_start_page", False)
    monkeypatch.setattr(msgbox, "warning", lambda *a, **k: None)
    win = MainWindow()
    yield win
    win._dirty = False
    win.close()


def _model(tmp_path: Path) -> Path:
    path = tmp_path / "plant.rbds"
    path.write_text(DC1.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def _dialog(model: Path) -> HistoryDialog:
    return HistoryDialog(None, model, history.store_for(model),
                         current_model=load_model_file(model))


def _save_versioned(path: Path, model, label: str
                    ) -> None:
    """Save *model* as the file's model, with a version in the same write."""
    text = rbds.render_for_save(model)
    block = rv.prepare_versions(
        path, VersionEdits(add=[NewVersion(label=label)]), json.loads(text),
        versions_from=path)
    path.write_text(rv.embed_versions(text, block), encoding="utf-8")


def _record_changed(path: Path, label: str, *, reason: str = "manual",
                    name: str = "Renamed") -> None:
    model = load_model_file(path)
    model.sections["BLOCK_DATA"].rows[1]["blockName"] = name
    history.record(path, reason=reason, label=label,
                   data=rbds.render_for_save(model).encode("utf-8"))


def test_ordinary_saves_and_opens_record_no_version(window, tmp_path):
    import shutil
    for name, src in (("a.rbds", DC1), ("b.rbd", GOLDEN_RBD)):
        target = tmp_path / name
        shutil.copyfile(src, target)
        window._load_into_app(load_model_file(str(target)), str(target))
        assert window._write_model(str(target))
        assert window._write_model(str(target))
        window._open_path(str(target))
        assert history.snapshots(target) == [], name


def test_current_row_is_first_and_says_it_is_not_a_version(qapp, tmp_path):
    model = _model(tmp_path)
    dialog = _dialog(model)
    assert dialog._list.count() == 1
    assert dialog._list.item(0).text() == "Current — not a version yet"
    assert dialog._list.currentRow() == 0
    for button in (dialog._open_btn, dialog._restore_btn,
                   dialog._label_btn, dialog._delete_btn):
        assert not button.isEnabled()
    assert dialog._snapshot_btn.isEnabled()
    assert dialog._where.text() == (
        "Saved inside plant.rbds. Versions keep the model only.")


def test_current_row_matches_the_newest_version_or_says_it_changed(
        qapp, tmp_path):
    model = _model(tmp_path)
    first = history.record(model, reason="manual", label="base")
    dialog = _dialog(model)
    assert dialog._list.count() == 2
    assert dialog._list.item(0).text() == \
        f"Current — same model as base ({first.time_text()})"
    changed = load_model_file(model)
    changed.sections["BLOCK_DATA"].rows[1]["blockName"] = "Renamed"
    from raptor.gui.ui.history_dialog import CurrentState
    dialog = HistoryDialog(
        None, model, history.store_for(model), current_model=changed,
        current_state=lambda: CurrentState(changed, dirty=True))
    text = dialog._list.item(0).text()
    assert text == "Current — not saved as a version · unsaved changes"
    assert "Changes from" in dialog._preview.toPlainText()


def test_save_version_now_writes_the_version_into_the_file(
        qapp, tmp_path, monkeypatch):
    model = _model(tmp_path)
    history.record(model, reason="manual", label="base")

    def save_version(label: str, description: str, include: bool) -> str:
        shot = history.record(model, reason="manual", label=label,
                              description=description)
        assert shot is not None
        return shot.id

    dialog = HistoryDialog(None, model, history.store_for(model),
                           current_model=load_model_file(model),
                           save_version=save_version)
    monkeypatch.setattr(
        "raptor.gui.ui.save_version_dialog.ask_save_version",
        lambda *a, **k: __import__(
            "raptor.gui.ui.save_version_dialog", fromlist=["x"]
        ).SaveVersionChoice("named"))
    dialog._snapshot_now()
    labels = [shot.label for shot in history.snapshots(model)]
    assert labels[:2] == ["named", "base"]
    assert dialog._list.count() == 3
    assert dialog._list.item(0).text().startswith(
        "Current — same model as named")
    assert dialog._selected_id() == history.snapshots(model)[0].id


def test_save_version_now_from_the_window_saves_the_model_and_version(
        window, tmp_path, monkeypatch):
    model = _model(tmp_path)
    window._load_into_app(load_model_file(model), str(model))
    window._rbd.sections["BLOCK_DATA"].rows[1]["blockName"] = "Unsaved"
    monkeypatch.setattr(
        "raptor.gui.ui.save_version_dialog.ask_save_version",
        lambda *a, **k: __import__(
            "raptor.gui.ui.save_version_dialog", fromlist=["x"]
        ).SaveVersionChoice("checkpoint"))
    dialog = window._history_dialog()
    try:
        dialog._snapshot_now()
    finally:
        dialog.deleteLater()
    shots = history.snapshots(model)
    assert [shot.label for shot in shots] == ["checkpoint"]
    saved = load_model_file(model)
    assert saved.sections["BLOCK_DATA"].rows[1]["blockName"] == "Unsaved"


def test_an_ordinary_save_keeps_the_versions_in_the_file(window, tmp_path):
    model = _model(tmp_path)
    history.record(model, reason="manual", label="base")
    window._load_into_app(load_model_file(model), str(model))
    window._rbd.sections["BLOCK_DATA"].rows[1]["blockName"] = "Edited"
    assert window._write_model(str(model))
    assert [shot.label for shot in history.snapshots(model)] == ["base"]
    assert load_model_file(model).sections["BLOCK_DATA"].rows[1][
        "blockName"] == "Edited"


def test_old_state_versions_move_into_the_file_on_save(
        window, tmp_path, monkeypatch):
    from raptor.core.history import HistoryStore
    model = _model(tmp_path)
    state = HistoryStore(tmp_path / "state")
    monkeypatch.setattr(history, "default_store", lambda: state)
    state.record(model, reason="manual", label="old", description="why")
    window._load_into_app(load_model_file(model), str(model))
    assert window._write_model(str(model))
    assert state.snapshots(model) == []
    assert [(shot.label, shot.description)
            for shot in history.snapshots(model)] == [("old", "why")]


def test_restoring_a_legacy_rbd_version_still_works(
        window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from raptor.core.history import HistoryStore
    from raptor.gui.ui import dialogs
    source = tmp_path / "block.rbd"
    source.write_bytes(GOLDEN_RBD.read_bytes())
    state = HistoryStore(tmp_path / "state")
    monkeypatch.setattr(history, "default_store", lambda: state)
    old = state.record(source, reason="manual", label="old")
    window._load_into_app(load_model_file(source), str(source))

    class Fake:
        action, snapshot = "restore", old

        def __init__(self, *a, **k):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr("raptor.gui.ui.history_dialog.HistoryDialog", Fake)
    monkeypatch.setattr(window, "_confirm_discard_unsaved",
                        lambda *a, **k: True)
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: True)
    window._open_history_dialog()
    assert source.read_bytes() == GOLDEN_RBD.read_bytes()


def test_save_version_now_does_not_duplicate_an_unchanged_version(
        window, tmp_path):
    model = _model(tmp_path)
    window._load_into_app(load_model_file(model), str(model))
    first = window._save_version_in_file("same", "", False)
    second = window._save_version_in_file("same", "", False)
    assert second == first
    assert [shot.label for shot in history.snapshots(model)] == ["same"]
    other = window._save_version_in_file("other", "", False)
    assert other != first
    assert [shot.label for shot in history.snapshots(model)] == [
        "other", "same"]


def test_sizes_and_usage_are_short(qapp, tmp_path):
    model = _model(tmp_path)
    history.record(model, reason="manual", label="one")
    dialog = _dialog(model)
    assert "File:" in dialog._total.text()
    assert "Versions:" in dialog._total.text()
    assert "private" not in dialog._total.text()
    dialog._store.max_bytes = 1
    dialog.reload()
    assert dialog._warning.text() == "Versions are over 1 B."


def test_the_dialog_does_not_explain_storage_in_paragraphs(qapp, tmp_path):
    model = _model(tmp_path)
    history.record(model, reason="manual", label="one")
    dialog = _dialog(model)
    text = " ".join(label.text() for label in dialog.findChildren(type(
        dialog._where)))
    assert "private RAPTOR Studio folder" not in text
    assert "snapshots you save yourself" not in text
    assert "copying or emailing" not in text
    assert dialog._where.text().startswith("Saved inside ")


def test_rows_show_time_and_auto_without_reason_words(qapp, tmp_path):
    model = _model(tmp_path)
    history.record(model, reason="manual", label="named")
    _record_changed(model, "", reason="before restore")
    history.record(model, reason="manual")
    dialog = _dialog(model)
    from raptor.gui.ui.history_dialog import _ROW_ROLE
    rows = [(dialog._list.item(i).text(),
             dialog._list.item(i).data(_ROW_ROLE)["auto"])
            for i in range(1, 4)]
    assert rows[0][0].startswith("(no label) · ")
    assert rows[1][0].startswith("Before restore · ")
    for text, _auto in rows:
        assert "manual" not in text and "before restore" not in text
    assert [auto for _text, auto in rows] == [False, True, False]
    whens = [dialog._list.item(i).data(_ROW_ROLE)["when"]
             for i in (1, 2, 3)]
    assert all(len(when) == len("2026-11-25 02:31:52") for when in whens)


def test_enter_closes_and_never_triggers_an_action(qapp, tmp_path):
    dialog = _dialog(_model(tmp_path))
    for button in dialog.findChildren(QPushButton):
        if button.text() == "Close":
            assert button.isDefault()
        else:
            assert not button.isDefault() and not button.autoDefault(), \
                button.text()


def test_empty_list_shows_a_hint_and_the_note_is_plain_text(qapp, tmp_path):
    from PySide6.QtCore import Qt
    model = _model(tmp_path)
    dialog = _dialog(model)
    dialog.show()
    assert not dialog._empty_hint.isHidden()
    assert dialog._note.textFormat() == Qt.TextFormat.PlainText
    history.record(model, reason="manual")
    dialog.reload()
    assert dialog._empty_hint.isHidden()


def test_an_unreadable_history_is_reported(qapp, tmp_path, monkeypatch):
    from raptor.core.history import HistoryError
    model = _model(tmp_path)
    history.record(model, reason="manual", label="one")
    dialog = _dialog(model)

    def boom(_file):
        raise HistoryError("cannot read the versions")

    monkeypatch.setattr(dialog._store, "snapshots", boom)
    dialog.reload()
    assert dialog._list.item(0).text() == "Current — versions could not be read"
    assert "cannot read the versions" in dialog._preview.toPlainText()


def test_rbd_save_version_is_disabled_with_save_as_guidance(qapp, tmp_path):
    target = tmp_path / "block.rbd"
    target.write_bytes(GOLDEN_RBD.read_bytes())
    dialog = HistoryDialog(None, target, history.store_for(target))
    assert not dialog._snapshot_btn.isEnabled()
    assert ".rbds" in dialog._snapshot_btn.toolTip()


def test_restore_queues_a_before_restore_version_on_the_next_save(
        window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from raptor.gui.ui import dialogs
    model = _model(tmp_path)
    old = history.record(model, reason="manual", label="old")
    changed = load_model_file(model)
    changed.sections["BLOCK_DATA"].rows[1]["blockName"] = "New"
    _save_versioned(model, changed, "new")
    window._load_into_app(load_model_file(model), str(model))

    class Fake:
        action, snapshot = "restore", old

        def __init__(self, *a, **k):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr("raptor.gui.ui.history_dialog.HistoryDialog", Fake)
    monkeypatch.setattr(window, "_confirm_discard_unsaved",
                        lambda *a, **k: True)
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: True)
    window._open_history_dialog()
    assert window._write_model(str(model))
    reasons = [shot.reason for shot in history.snapshots(model)]
    assert reasons.count("before restore") == 1
    assert {"old", "new"} <= {shot.label for shot in history.snapshots(model)}


def test_save_version_command_opens_the_dialog_in_save_mode(
        window, tmp_path, monkeypatch):
    from raptor.gui.command_table import BACKSTAGE, COMMANDS
    ids = {c.id: c for c in COMMANDS}
    assert ids["file.save_version"].handler == "_save_version_now"
    file_ids = dict(BACKSTAGE)["File"]
    assert file_ids.index("file.save_version") + 1 == \
        file_ids.index("file.history")
    model = _model(tmp_path)
    window._load_into_app(load_model_file(model), str(model))
    seen: dict = {}

    class Fake:
        action, snapshot = None, None

        def __init__(self, *a, **k):
            seen.update(k)

        def exec(self):
            return 0

    monkeypatch.setattr("raptor.gui.ui.history_dialog.HistoryDialog", Fake)
    window._save_version_now()
    assert seen["start_save"] is True
    assert callable(seen["save_version"])


@pytest.mark.parametrize("dark", [False, True])
def test_pt_br_buttons_fit_their_text(qapp, tmp_path, dark):
    from raptor.gui import i18n
    from raptor.gui.resources.design_tokens import ThemeManager
    i18n.install(qapp, "pt_BR")
    ThemeManager.instance().set_dark(dark)
    try:
        model = _model(tmp_path)
        history.record(model, reason="manual", label="base")
        dialog = _dialog(model)
        dialog.show()
        dialog._list.setFocus()
        for _ in range(3):
            qapp.processEvents()
        for button in dialog.findChildren(QPushButton):
            if not button.isVisibleTo(dialog):
                continue
            assert button.width() >= button.sizeHint().width(), (
                button.text(), button.width(), button.sizeHint().width())
        for item in range(dialog._list.count()):
            text = dialog._list.item(item).text()
            assert "before restore" not in text and "(current)" not in text
        assert "blocks" not in dialog._stats.text()
        dialog.close()
    finally:
        ThemeManager.instance().set_dark(False)
        i18n.install(qapp, "en")
