"""A rectangle's or ellipse's caption is entered in place, like a text note.

The caption has always been painted and exported (see
`test_gui_annotation_shape_text`); this covers the missing entry points:
double-click, F2 and the context menu's Edit Text…, one undoable commit,
and persistence through save/reload.
"""
from __future__ import annotations

import gc
import os
import pathlib

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent, QTextCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from raptor.core.fileio import rbds as rbds_io  # noqa: E402
from raptor.core.fileio.rbd import load_rbd  # noqa: E402
from raptor.gui.ui.diagram import DiagramView  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
GOLD = os.path.join(REPO, "tests", "golden")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _scene_pt(v, x, y):
    vp0 = v.mapToScene(v.viewport().rect().topLeft())
    return QPointF(vp0.x() + x, vp0.y() + y)


def _shape(v, mode="anno_rect", x=100, y=100, w=140, h=80):
    v.tool_mode = mode
    v._handle_tool_click(_scene_pt(v, x - w / 2, y - h / 2))
    v._handle_tool_click(_scene_pt(v, x + w / 2, y + h / 2))
    item = list(v._anno_items.values())[-1]
    v._scene.clearSelection()
    item.setSelected(True)
    return item


def _dispose(qapp, v):
    """Commit any open edit before the scene is torn down (the same order
    `test_gui_annotation_text_drag` uses)."""
    for item in list(getattr(v, "_anno_items", {}).values()):
        end_edit = getattr(item, "end_edit", None)
        if end_edit is not None:
            end_edit()
    v._stack.clear()
    v.close()
    v.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    gc.collect()


@pytest.fixture()
def view(qapp):
    v = DiagramView()
    v.load_rbd(load_rbd(os.path.join(GOLD, "TwoBlockRedundancy",
                                     "input.rbd")))
    v.resize(1200, 800)
    v.show()
    qapp.processEvents()
    yield v
    _dispose(qapp, v)


@pytest.mark.parametrize("mode", ["anno_rect", "anno_ellipse"])
def test_enter_edit_shows_a_focused_editor_inside_the_shape(view, mode):
    item = _shape(view, mode)
    view._edit_annotation_text(item)

    assert item._text_editing
    editor = item._editor
    assert editor is not None and editor.isVisible()
    assert view._scene.focusItem() is editor
    assert editor.hasFocus()
    box = item._caption_box()
    assert editor.pos().x() == pytest.approx(box.left())
    assert editor.textWidth() == pytest.approx(box.width())
    item.end_edit()
    assert not editor.isVisible()


@pytest.mark.parametrize("mode", ["anno_rect", "anno_ellipse"])
def test_typing_a_caption_is_one_undoable_step(view, mode):
    item = _shape(view, mode)
    aid = item._anno_id
    before = view._stack.count()

    item.enter_edit()
    item._editor.setPlainText("Pump bay")
    item.end_edit()

    assert view.annotation_entry(aid)["text"] == "Pump bay"
    assert item.text_source() == "Pump bay"
    assert view._stack.count() == before + 1

    view._stack.undo()
    assert view.annotation_entry(aid)["text"] == ""
    assert item.text_source() == ""
    view._stack.redo()
    assert view.annotation_entry(aid)["text"] == "Pump bay"


def test_typing_reaches_the_editor_and_delete_does_not_remove_the_shape(
        view, qapp):
    item = _shape(view)
    aid = item._anno_id
    item.enter_edit()
    qapp.processEvents()

    QTest.keyClicks(view, "Pump bay")
    qapp.processEvents()
    assert item._editor.toPlainText() == "Pump bay"
    assert view._scene.focusItem() is item._editor

    # Backspace while an editor has the keyboard edits its text; it must
    # not fall through to the canvas's Delete-selected shortcut.
    cursor = item._editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    item._editor.setTextCursor(cursor)
    QTest.keyClick(view, Qt.Key.Key_Backspace)
    assert item._editor.toPlainText() == "Pump ba"
    assert aid in view._anno_items

    item.end_edit()
    assert view.annotation_entry(aid)["text"] == "Pump ba"


def test_escape_commits_and_leaves_the_caption_editor(view):
    item = _shape(view)
    aid = item._anno_id
    item.enter_edit()
    item._editor.setPlainText("Pump bay")
    assert view.has_armed()
    view.cancel_armed()

    assert not item._text_editing
    assert not item._editor.isVisible()
    assert view.annotation_entry(aid)["text"] == "Pump bay"


def test_double_click_and_f2_open_the_caption_editor(view, qapp):
    item = _shape(view)
    centre = QPointF(view.mapFromScene(item.mapToScene(item.rect().center())))
    view.mouseDoubleClickEvent(QMouseEvent(
        QEvent.Type.MouseButtonDblClick, centre, centre,
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier))
    qapp.processEvents()
    assert item._text_editing
    item.end_edit()

    view.keyPressEvent(QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_F2,
        Qt.KeyboardModifier.NoModifier))
    assert item._text_editing
    assert view.has_armed(), "Esc must be able to leave the caption editor"


def test_the_context_menu_offers_and_opens_the_caption_editor(view):
    item = _shape(view)
    seen: list[str] = []

    def choose(menu, _event):
        seen.extend(a.text() for a in menu.actions() if not a.isSeparator())
        return next((a for a in menu.actions()
                     if a.text() == "Edit Text…"), None)

    view._exec_menu = choose
    point = view.mapFromScene(item.mapToScene(item.rect().center()))
    view._show_context_menu(QMouseEvent(
        QEvent.Type.MouseButtonPress, QPointF(point), QPointF(point),
        Qt.MouseButton.RightButton, Qt.MouseButton.RightButton,
        Qt.KeyboardModifier.NoModifier))

    assert "Edit Text…" in seen
    assert item._text_editing


def test_a_caption_survives_save_and_reload(view, tmp_path):
    item = _shape(view, "anno_ellipse")
    item.enter_edit()
    item._editor.setPlainText("Pump bay")
    item.end_edit()

    view.write_back_annotations()
    path = tmp_path / "captions.rbds"
    rbds_io.save_rbds(view._rbd_ref, str(path))
    back = rbds_io.load_rbds(str(path))
    entry = next(a for a in back.annotations if a.get("kind") == "ellipse")
    assert entry["text"] == "Pump bay"

    reloaded = DiagramView()
    try:
        reloaded.load_rbd(back)
        item2 = next(i for i in reloaded._anno_items.values()
                     if i.kind == "ellipse")
        assert item2.text_source() == "Pump bay"
        assert item2.props["text"] == "Pump bay"
    finally:
        reloaded.close()
        reloaded.deleteLater()
