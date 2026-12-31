"""Command search lists every runnable command once (WP-1.6)."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from pathlib import Path

from raptor.core.fileio.rbd import load_rbd
from raptor.gui.command_table import COMMANDS
from raptor.gui.ui.command_search import CommandSearch
from raptor.gui.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def win(qapp):
    window = MainWindow()
    gold = Path(__file__).resolve().parents[1] / "golden"
    window._load_into_app(load_rbd(str(gold / "TwoBlockRedundancy/input.rbd")),
                          "x")
    return window


def test_every_command_with_an_action_appears_once(win):
    dialog = CommandSearch(win)
    ids = [dialog.results.item(i).data(256)
           for i in range(dialog.results.count())]
    commands = [value for value in ids if isinstance(value, str)]
    expected = [spec.id for spec in COMMANDS
                if getattr(win, spec.attr, None) is not None
                # Data > Tags opens the Tags panel, which is listed once.
                and spec.id != "data.tags"]
    assert "view.tags_toggle" in commands
    assert len(commands) == len(set(commands))
    assert set(commands) == set(expected)
    assert any(isinstance(value, tuple) and value[0] == "element"
               for value in ids)


def test_a_ribbon_toggle_without_a_handler_is_still_a_command(win):
    """The panel and view toggles have no handler: their QAction is wired
    to the dock or the view. The palette used to skip them, so searching
    for Explorer or Inspector found nothing."""
    dialog = CommandSearch(win)
    dialog.query.setText("explorer")
    ids = [dialog.results.item(row).data(256)
           for row in range(dialog.results.count())]
    assert "view.explorer_toggle" in ids


def test_filter_finds_duplicate_and_disabled_commands_explain(win):
    dialog = CommandSearch(win)
    dialog.query.setText("duplicate")
    ids = [dialog.results.item(i).data(256)
           for i in range(dialog.results.count())]
    assert "home.duplicate" in ids
    disabled = [dialog.results.item(i) for i in range(dialog.results.count())
                if not (dialog.results.item(i).flags()
                        & Qt.ItemFlag.ItemIsEnabled)]
    for item in disabled:
        assert "(" in item.text() and ")" in item.text()


def _selectable(item):
    return bool(item.flags() & Qt.ItemFlag.ItemIsSelectable)


def _label(item):
    return item.text().split("    ", 1)[0]


def test_the_empty_list_has_one_heading_per_area_in_ribbon_order(
        win, monkeypatch):
    dialog = CommandSearch(win)
    monkeypatch.setattr(dialog, "_recent", lambda: [])
    dialog._fill("")
    headings = []
    grouped: dict[str, list] = {}
    for row in range(dialog.results.count()):
        item = dialog.results.item(row)
        if not _selectable(item):
            headings.append(item.text())
            grouped[item.text()] = []
        else:
            grouped[headings[-1]].append(item)
    assert headings == [
        "File", "Model", "Arrange", "Data", "Analyse", "Simulate", "Debug",
        "Results", "View", "Help", "On this canvas"]


def test_commands_are_alphabetical_inside_their_area(win, monkeypatch):
    dialog = CommandSearch(win)
    monkeypatch.setattr(dialog, "_recent", lambda: [])
    dialog._fill("")
    groups: list[list[str]] = []
    for row in range(dialog.results.count()):
        item = dialog.results.item(row)
        if not _selectable(item):
            groups.append([])
        elif isinstance(item.data(256), str):
            groups[-1].append(_label(item))
    assert groups
    for labels in groups:
        assert labels == sorted(labels, key=str.casefold), labels


def test_commands_sort_by_the_label_on_screen(win, monkeypatch):
    """Save is renamed dynamically while a background run is paused
    (Resume); sorting the static table text left it in the wrong place."""
    win._save_action.setText("Zzz Save")
    dialog = CommandSearch(win)
    monkeypatch.setattr(dialog, "_recent", lambda: [])
    dialog._fill("")
    labels = []
    in_file = False
    for row in range(dialog.results.count()):
        item = dialog.results.item(row)
        if not _selectable(item):
            in_file = item.text() == "File"
        elif in_file and isinstance(item.data(256), str):
            labels.append(_label(item))
    assert labels[-1] == "Zzz Save"


def test_recent_commands_are_first_and_not_repeated(win, monkeypatch):
    dialog = CommandSearch(win)
    recent = ["file.save", "home.duplicate"]
    monkeypatch.setattr(dialog, "_recent", lambda: recent)
    dialog._fill("")
    assert dialog.results.item(0).text() == "Recent commands"
    assert [dialog.results.item(row).data(256) for row in (1, 2)] == recent
    ids = [dialog.results.item(row).data(256)
           for row in range(dialog.results.count())]
    assert ids.count("file.save") == 1
    assert ids.count("home.duplicate") == 1


def test_a_query_keeps_the_flat_relevance_order(win):
    dialog = CommandSearch(win)
    dialog.query.setText("duplicate")
    items = [dialog.results.item(row)
             for row in range(dialog.results.count())]
    assert items
    assert all(_selectable(item) for item in items)
    assert "home.duplicate" in [item.data(256) for item in items]


def test_arrow_keys_skip_headings(win, monkeypatch):
    dialog = CommandSearch(win)
    monkeypatch.setattr(dialog, "_recent", lambda: [])
    dialog._fill("")
    assert not _selectable(dialog.results.item(0))          # the File heading
    first = dialog.results.currentItem()
    assert first is not None and first.flags() & Qt.ItemFlag.ItemIsEnabled
    first_row = dialog.results.currentRow()
    dialog.step(Qt.Key.Key_Up)
    assert dialog.results.currentRow() == first_row
    for _ in range(40):
        item = dialog.results.currentItem()
        assert item is not None and _selectable(item)
        dialog.step(Qt.Key.Key_Down)
    last = next(row for row in range(dialog.results.count() - 1, -1, -1)
                if dialog._runnable(dialog.results.item(row)))
    dialog.results.setCurrentRow(last)
    dialog.step(Qt.Key.Key_Down)
    assert dialog.results.currentRow() == last


def test_arrow_keys_move_the_list_while_typing(win, qapp):
    """U19: Up and Down in the query box did nothing."""
    from PySide6.QtGui import QPalette
    from PySide6.QtTest import QTest

    dialog = CommandSearch(win)
    dialog.query.setText("a")
    assert dialog.results.currentRow() == 0
    QTest.keyClick(dialog.query, Qt.Key.Key_Down)
    first_move = dialog.results.currentRow()
    assert first_move > 0
    assert dialog.results.item(first_move).flags() & Qt.ItemFlag.ItemIsEnabled
    QTest.keyClick(dialog.query, Qt.Key.Key_Up)
    assert dialog.results.currentRow() < first_move
    assert dialog.query.text() == "a"     # the keys went to the list, not the text
    palette = dialog.results.palette()
    assert (palette.color(QPalette.ColorGroup.Inactive, QPalette.ColorRole.Highlight)
            == palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight))


def test_one_export_window_picks_the_writer_by_file_type():
    """U22: five Export commands each opened their own save window."""
    from raptor.gui.ui.export_mixin import ExportMixin, export_choice

    types = ExportMixin.EXPORT_TYPES
    assert export_choice(types, "/x/r.xlsx", types[0][0]) == ("_export_workbook_xlsx", ".xlsx")
    assert export_choice(types, "/x/r", "Diagram as SVG (*.svg)") == ("_export_diagram_svg", ".svg")
    assert export_choice(types, "/x/r", "") == ("_export_pdf", ".pdf")


def test_the_export_window_writes_the_chosen_type(win, tmp_path, monkeypatch):
    from raptor.gui.ui import filedialogs as fdg

    target = tmp_path / "diagram"
    monkeypatch.setattr(fdg, "getSaveFileName",
                        lambda *a, **k: (str(target), "Diagram as SVG (*.svg)"))
    win._export_any()
    assert (tmp_path / "diagram.svg").read_text().lstrip().startswith("<?xml")


@pytest.mark.parametrize("text,stop", [
    ("open or create a model first", "."),
    ("请先打开或新建模型", "。"),
    ("先にモデルを開くか作成してください", "。"),
    ("nothing is being stepped.", ""),
    ("请先打开或新建模型。", ""),
    ("", ""),
])
def test_a_full_stop_is_the_one_of_the_script_the_text_is_in(text, stop):
    from raptor.gui.i18n import stop_for
    assert stop_for(text) == stop


@pytest.mark.parametrize("locale", ["en", "de", "zh_CN"])
def test_a_disabled_row_gives_its_reason_in_the_windows_language(qapp, locale):
    """#847: every language got a Chinese full stop, and a translated
    window said only "unavailable"."""
    from raptor.gui import i18n
    from raptor.gui.ui import settings
    old = settings.get("appearance/language", "system")
    settings.set_value("appearance/language", locale)
    try:
        window = MainWindow()
        try:
            dialog = CommandSearch(window)
            row = next(item for item in map(dialog.results.item,
                                            range(dialog.results.count()))
                       if item.data(256) == "file.save")
            want = i18n.translate_source("open or create a model first")
            assert (want != "open or create a model first") == (locale != "en")
            stop = "。" if locale == "zh_CN" else "."
            assert row.text().endswith(f"({want}{stop})")
        finally:
            window._dirty = False
            window.close()
    finally:
        settings.set_value("appearance/language", old)
        i18n.install(qapp, "en")
