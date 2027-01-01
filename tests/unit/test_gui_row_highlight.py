"""A table row shows its element on the canvas without selecting it (#859)."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QLineEdit, QTableWidget, QTableWidgetItem,
)

pytestmark = pytest.mark.gui

MODEL = "new_docs/models/SolarFarm1.rbds"
STATION, BUS, ARRAY, TRACKER = 106, 23, 24, 54       # Station_06's elements
DIRECT, VIA_TRACKER = 226, 227                       # links out of the bus


@pytest.fixture
def win():
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    settings.set_value("startup/show_start_page", False)
    w = MainWindow()
    w._load_into_app(load_rbds(MODEL), MODEL)
    w.resize(1400, 900)
    w.show()
    QTest.qWait(50)
    yield w
    w._dirty = False
    w.close()


@pytest.fixture
def view(win):
    v = win._diagram_dock.view
    v.locate_id("node", BUS)
    QTest.qWait(50)
    v.set_node_any_path(BUS, False)          # so that Flow Out has its table
    win._inspector._tabs.setCurrentIndex(1)
    QTest.qWait(100)
    return v


def _table(win, name):
    from raptor.gui.ui.row_highlight import LinkTable
    return win._inspector.findChild(LinkTable, name)


def _click(table, row, col=0):
    table.scrollToItem(table.item(row, col))
    QTest.mouseClick(
        table.viewport(), Qt.MouseButton.LeftButton,
        pos=table.visualItemRect(table.item(row, col)).center())


def _selected(view):
    return [(type(i).__name__, getattr(i, "_node_id", None))
            for i in view._scene.selectedItems()]


def _row(table, name, col=0):
    return next(r for r in range(table.rowCount())
                if table.item(r, col).text() == name)


def _picture(view):
    """What an export draws: the scene, not the view."""
    from PySide6.QtGui import QImage, QPainter
    image = QImage(500, 300, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    view._scene.render(painter, QRectF(), view._scene.itemsBoundingRect())
    painter.end()
    return image


# -- the Inspector's link tables -------------------------------------------

def test_a_flow_row_shows_its_element_and_link(win, view):
    before, undo = _selected(view), view._stack.count()
    zoom, dirty = view.transform().m11(), win._dirty
    table = _table(win, "FlowOutLinks")
    _click(table, _row(table, "Array_06"))
    assert view.highlight == ("node", ARRAY, DIRECT)
    assert table.selectionModel().isRowSelected(_row(table, "Array_06"))
    assert _selected(view) == before
    assert view._stack.count() == undo and win._dirty == dirty
    assert view.transform().m11() == zoom


def test_the_link_beside_the_direct_one_is_a_different_highlight(win, view):
    table = _table(win, "FlowOutLinks")
    _click(table, _row(table, "Array_06"))
    direct, _corners = view._highlight_shapes()
    _click(table, _row(table, "Tracker_06"))
    assert view.highlight == ("block", TRACKER, VIA_TRACKER)
    assert view._highlight_shapes()[0].boundingRect() != direct.boundingRect()


def test_two_links_between_the_same_elements_are_told_apart(win, view):
    section = win._rbd.sections["LINK_DATA"]
    twin = dict(next(r for r in section.rows if int(r["ID"]) == DIRECT),
                ID=9001)
    section.rows.append(twin)
    view._rebuild_scene()
    view.locate_id("node", BUS)
    win._inspector.show_node(BUS, view.nodes)
    table = _table(win, "FlowOutLinks")
    rows = [r for r in range(table.rowCount())
            if table.item(r, 0).text() == "Array_06"]
    assert len(rows) == 2
    for row in rows:
        _click(table, row)
        assert view.highlight.link == table.link_ids[row]
        assert view._highlight_items[1]._link_num == table.link_ids[row]
        assert str(table.link_ids[row]) in table.item(row, 0).toolTip()
        chosen = {i.row() for i in table.selectedItems()}
        assert chosen == {row}


def test_the_arrow_keys_show_rows_and_the_table_keeps_the_focus(win, view):
    table = _table(win, "FlowInLinks")
    _click(table, 0)
    table.setFocus()
    QTest.keyClick(table, Qt.Key.Key_Down)
    assert table.currentRow() == 1
    assert view.highlight.link == table.link_ids[1]
    if QApplication.focusWidget() is not None:
        assert QApplication.focusWidget() is table


def test_the_standby_rows_show_too(win, view):
    table = _table(win, "StandbyLinks")
    win._inspector._tabs.setCurrentIndex(2)
    QTest.qWait(20)
    _click(table, 3)
    assert view.highlight.link == table.link_ids[3]
    # The same link's row is active in the Capacity table as well.
    flow = _table(win, "FlowInLinks")
    assert flow.selectionModel().isRowSelected(3)


def test_filling_a_table_shows_nothing(win, view):
    table = _table(win, "FlowInLinks")
    table.setCurrentCell(2, 0)               # by the program, not the user
    assert view.highlight is None


def test_go_to_element_selects_it(win, view):
    from raptor.gui.ui.row_highlight import RowShows
    table = _table(win, "FlowOutLinks")
    row = _row(table, "Tracker_06")
    menu = table.findChild(RowShows).menu(
        table.visualItemRect(table.item(row, 0)).center())
    assert [a.text() for a in menu.actions()] == ["Go to element"]
    menu.actions()[0].trigger()
    assert view._block_items[TRACKER].isSelected()
    assert view.highlight == ("block", TRACKER, None)      # and it glows


def test_a_double_click_still_edits_and_the_edit_is_not_interrupted(win, view):
    table = _table(win, "FlowOutLinks")
    priority = table.columnCount() - 1
    item = table.item(0, priority)
    _click(table, 0, priority)
    table.editItem(item)
    editor = table.findChild(QLineEdit)
    assert editor is not None and view.highlight is not None
    view.refresh_highlight()
    assert table.state() == QAbstractItemView.State.EditingState
    editor.setText("30")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    QTest.qWait(80)                          # the Inspector is built again
    fresh = _table(win, "FlowOutLinks")
    assert fresh.item(0, priority).text() == "30"
    assert view.highlight.link == fresh.link_ids[0]
    assert fresh.selectionModel().isRowSelected(0)


def _edit(win, table, row, col):
    win.activateWindow()
    QTest.qWait(50)
    _click(table, row, col)
    table.setFocus()
    table.editItem(table.item(row, col))
    editor = QApplication.focusWidget()
    assert isinstance(editor, QLineEdit)
    return editor


@pytest.mark.parametrize("text", [None, "7"])
@pytest.mark.parametrize("key, row, col", [(Qt.Key.Key_Tab, 1, 3),
                                           (Qt.Key.Key_Backtab, 1, 0)])
def test_tab_out_of_a_cell_shows_the_row_it_goes_to(
        win, view, text, key, row, col):
    table = _table(win, "FlowInLinks")
    if col == 0:                   # the first cell: Backtab goes a row up
        item = table.item(row, col)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
    editor = _edit(win, table, row, col)
    if text is not None and col:
        editor.setText(text)
    QTest.keyClick(editor, key)
    QTest.qWait(150)                         # the Inspector is built again
    table = _table(win, "FlowInLinks")
    after = row + (1 if key == Qt.Key.Key_Tab else -1)
    assert table.currentRow() == after
    assert view.highlight.link == table.link_ids[after]
    assert table.selectionModel().isRowSelected(after)


def test_typing_goes_on_when_the_table_is_built_again(win, view):
    """Tab commits a cell and opens the next one; the table is built again a
    moment later, when the next number is half typed."""
    undo = view._stack.count()
    editor = _edit(win, _table(win, "FlowInLinks"), 1, 2)
    editor.setText("5")
    QTest.keyClick(editor, Qt.Key.Key_Tab)
    old = QApplication.focusWidget()
    QTest.keyClicks(old, "36")
    QTest.qWait(150)
    editor = QApplication.focusWidget()
    assert editor is not old and editor.text() == "36"
    assert not editor.hasSelectedText()
    QTest.keyClicks(editor, "5")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    QTest.qWait(150)
    table = _table(win, "FlowInLinks")
    assert [table.item(1, c).text() for c in (2, 3)] == ["5", "365"]
    assert view._stack.count() == undo + 2       # one step for each cell


def test_another_window_takes_over_with_a_number_half_typed(win, view):
    """The window must not go on remembering an editor that the rebuild
    deletes: Qt crashed on it when the window was activated again."""
    from PySide6.QtWidgets import QMainWindow
    editor = _edit(win, _table(win, "FlowInLinks"), 1, 2)
    editor.setText("5")
    QTest.keyClick(editor, Qt.Key.Key_Tab)
    QTest.keyClicks(QApplication.focusWidget(), "365")
    other = QMainWindow()
    field = QLineEdit(other)                 # the focus is somewhere else,
    other.setCentralWidget(field)            # not merely nowhere
    other.show()
    other.activateWindow()
    field.setFocus()
    QTest.qWait(200)
    assert QApplication.focusWidget() is field
    kept = win.focusWidget()
    assert kept is None or win.isAncestorOf(kept)
    other.close()
    win.activateWindow()
    QTest.qWait(100)
    table = _table(win, "FlowInLinks")
    assert [table.item(1, c).text() for c in (2, 3)] == ["5", "365"]


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Tab])
def test_a_refused_edit_keeps_its_editor_until_the_box_is_closed(
        win, view, monkeypatch, key):
    """The box opens inside the editor's commit, and Qt uses the editor
    again when it closes."""
    from PySide6.QtWidgets import QMessageBox
    from shiboken6 import isValid
    alive = []

    def box(*_args, **_kwargs):
        QTest.qWait(150)                     # it runs its own event loop
        alive.append(isValid(editor))
        assert alive[-1], "the cell's editor was deleted under the box"

    monkeypatch.setattr(QMessageBox, "warning", box)
    table = _table(win, "FlowInLinks")
    before = table.item(1, 2).text()
    editor = _edit(win, table, 1, 2)
    editor.setText("9000")                   # above the link's maximum
    QTest.keyClick(editor, key)
    QTest.qWait(200)
    assert alive == [True]
    # Built again after it, which a busy machine does later than that.
    for _ in range(250):
        if _table(win, "FlowInLinks") is not table:
            break
        QTest.qWait(20)
    assert _table(win, "FlowInLinks") is not table
    assert _table(win, "FlowInLinks").item(1, 2).text() == before


def _type_in(win, view, where):
    """Leave a value typed but not committed; returns what reads it back."""
    links = win._rbd.sections["LINK_DATA"].rows
    if where == "link table":
        editor = _edit(win, _table(win, "FlowInLinks"), 1, 3)
        link = _table(win, "FlowInLinks").link_ids[1]
        editor.setText("371")
        return lambda: next(r["MaxFlow"] for r in links
                            if int(r["ID"]) == link)
    view.locate_id("block", TRACKER)
    QTest.qWait(100)
    win.activateWindow()
    if where == "data table":
        win._data_tables_dock.show()
        table = win._data_tables._blocks_table
        QTest.qWait(100)
        table.setFocus()
        table.editItem(table.item(_block_row(table, TRACKER), 0))
        editor = QApplication.focusWidget()
    else:
        win._inspector._tabs.setCurrentIndex(0)
        editor = next(e for e in win._inspector.findChildren(QLineEdit)
                      if e.isVisible() and e.isEnabled()
                      and e.text() == "Tracker_06")
        editor.setFocus()
    assert editor.text() == "Tracker_06"
    editor.selectAll()
    QTest.keyClicks(editor, "371")
    return lambda: view.blocks[TRACKER].name


@pytest.mark.parametrize("where", ["link table", "data table", "field"])
def test_save_takes_in_the_value_being_typed(win, view, tmp_path, where):
    value = _type_in(win, view, where)
    win._current_file = str(tmp_path / "typed.rbds")
    assert value() != "371"
    assert win._save_file()
    assert value() == "371"
    assert "371" in (tmp_path / "typed.rbds").read_text(encoding="utf-8")
    assert not win._dirty                    # the file has all of it
    QTest.qWait(100)


@pytest.mark.parametrize("where", ["link table", "data table", "field"])
def test_closing_asks_about_the_value_being_typed(
        win, view, monkeypatch, where):
    value = _type_in(win, view, where)
    win._dirty = False
    asked = []
    monkeypatch.setattr(win, "_confirm_discard_unsaved", lambda **_k:
                        asked.append((win._dirty, value())))
    win.close()
    assert asked == [(True, "371")]
    monkeypatch.undo()
    QTest.qWait(100)


@pytest.fixture
def boxes(monkeypatch):
    """Answers each QMessageBox with the first of `boxes.press` it has, and
    records its title."""
    from PySide6.QtWidgets import QMessageBox

    class Boxes(list):
        press: tuple = ()

    record, pressed = Boxes(), {}

    def answer(box):
        record.append(box.windowTitle())
        pressed[id(box)] = next(
            (b for text in record.press for b in box.buttons()
             if text in b.text().replace("&&", "&")), None)
        return 0

    monkeypatch.setattr(QMessageBox, "exec", answer)
    monkeypatch.setattr(QMessageBox, "clickedButton",
                        lambda box: pressed.get(id(box)))
    return record


def _show_results(win):
    win._dirty = False                       # nothing to save before the run
    win._set_exp_field("trials", 2)
    win._live_sim_action.setChecked(False)
    win._confirm_long_batch = lambda _n: True
    win._dirty = False
    win._run_simulation()
    QTest.qWait(100)
    assert win._results.has_results() and not win._results_are_stale()


# None: the box is dismissed without an answer.
@pytest.mark.parametrize("answer", ["Discard results", "Keep results", None])
@pytest.mark.parametrize("suffix", [".rbds", ".rbdz"])
@pytest.mark.parametrize("save_as", [False, True])
def test_save_asks_about_the_results_before_it_writes(
        win, view, boxes, monkeypatch, tmp_path, answer, suffix, save_as):
    import zipfile
    from types import SimpleNamespace
    from raptor.core.fileio.model_file import load_model_file
    path = tmp_path / f"typed{suffix}"
    _show_results(win)
    win._save_results = True
    value = _type_in(win, view, "link table")
    link = _table(win, "FlowInLinks").link_ids[1]
    boxes.press = (answer,) if answer else ()
    if save_as:
        monkeypatch.setattr(win, "_make_file_dialog", lambda *_a:
                            SimpleNamespace(
                                selectFile=lambda _n: None, exec=lambda: 1,
                                selectedFiles=lambda: [str(path)]))
        monkeypatch.setattr(win, "_ask_save_as_options", lambda *_a:
                            SimpleNamespace(include_results=True,
                                            copy_versions=False))
        assert win._save_file_as()
    else:
        win._current_file = str(path)
        assert win._save_file()
    kept = answer != "Discard results"
    saved = next(r["MaxFlow"] for r in
                 load_model_file(str(path)).sections["LINK_DATA"].rows
                 if int(r["ID"]) == link)
    assert saved == value() == ("1000" if kept else "371")
    assert win._results.has_results() == kept
    if suffix == ".rbdz":
        names = zipfile.ZipFile(path).namelist()
        assert any("results" in n for n in names) == kept
    QTest.qWait(150)                         # the question queued for later
    assert boxes == ["Results on screen"]
    assert value() == saved and not win._results_are_stale()
    assert not win._dirty


@pytest.mark.parametrize("answer", ["Discard results", "Keep results"])
def test_closing_asks_about_the_results_first(win, view, boxes, answer):
    _show_results(win)
    value = _type_in(win, view, "link table")
    win._dirty = False
    boxes.press = (answer, "Cancel")
    assert not win.close()
    assert boxes == ["Results on screen", "Unsaved Changes"]
    assert value() == ("371" if answer == "Discard results" else "1000")
    QTest.qWait(150)
    assert len(boxes) == 2


def test_save_during_a_run_does_not_write_an_edit_the_run_refuses(
        win, view, boxes, monkeypatch, tmp_path):
    value = _type_in(win, view, "link table")
    monkeypatch.setattr(win, "_run_or_step_active", lambda: True)
    win._note_run_basis()
    win._current_file = str(tmp_path / "typed.rbds")
    boxes.press = ("Continue run",)
    assert win._save_file()
    assert boxes == ["Simulation in progress"]
    assert value() == "1000"
    from raptor.core.fileio.model_file import load_model_file
    link = _table(win, "FlowInLinks").link_ids[1]
    assert next(r["MaxFlow"] for r in load_model_file(
        win._current_file).sections["LINK_DATA"].rows
        if int(r["ID"]) == link) == "1000"
    QTest.qWait(150)
    assert len(boxes) == 1


@pytest.mark.parametrize("text, box", [("9000", ["Not allowed"]),
                                       ("abc", [])])
def test_a_close_stops_at_a_refused_value(
        win, view, boxes, monkeypatch, tmp_path, text, box):
    """The window stays open to correct it, though nothing is unsaved.
    Save goes on, with the value the model has."""
    from raptor.gui.ui import msgbox
    refused = []
    monkeypatch.setattr(msgbox, "warning",
                        lambda _w, title, *_a: refused.append(title))
    model = win._rbd

    def type_it():
        _edit(win, _table(win, "FlowInLinks"), 1, 2).setText(text)
        win._dirty = False

    for close in (win.close, win._close_current_file):
        type_it()
        close()
        assert win.isVisible() and win._rbd is model
        QTest.qWait(150)
    assert refused == box * 2 and boxes == []
    type_it()
    win._current_file = str(tmp_path / "typed.rbds")
    assert win._save_file() and not win._dirty


def test_a_run_ends_an_edit_in_progress(win, view):
    table = _table(win, "FlowInLinks")
    _edit(win, table, 1, 3)
    win._inspector.set_read_only(True)
    assert table.state() != QAbstractItemView.State.EditingState
    win._inspector.set_read_only(False)


def test_rows_still_show_during_a_run_but_do_not_edit(win, view):
    win._inspector.set_read_only(True)
    table = _table(win, "FlowInLinks")
    assert table.isEnabled()
    assert table.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
    _click(table, 1)
    assert view.highlight is not None
    win._inspector.set_read_only(False)
    assert table.editTriggers() != QAbstractItemView.EditTrigger.NoEditTriggers


# -- when it ends ----------------------------------------------------------

@pytest.fixture
def shown(win, view):
    table = _table(win, "FlowOutLinks")
    _click(table, _row(table, "Tracker_06"))
    assert view.highlight is not None
    return view


def test_esc_ends_it_and_keeps_the_selection(win, shown):
    before = _selected(shown)
    win._handle_escape_activated()
    assert shown.highlight is None and _selected(shown) == before
    assert not _table(win, "FlowOutLinks").selectedItems()


def test_a_new_selection_ends_it(shown):
    shown._scene.clearSelection()
    shown._block_items[TRACKER].setSelected(True)
    assert shown.highlight is None


def test_a_click_on_empty_canvas_ends_it_with_nothing_selected(win, view):
    view._scene.clearSelection()
    view.show_highlight("block", TRACKER)
    corner = view._block_items[TRACKER].sceneBoundingRect().topRight()
    from PySide6.QtCore import QPointF
    empty = view.mapFromScene(corner + QPointF(60, -60))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=empty)
    assert view.highlight is None


def test_moving_many_elements_works_the_highlight_out_once(shown, monkeypatch):
    done = []
    refresh = type(shown).refresh_highlight
    monkeypatch.setattr(type(shown), "refresh_highlight",
                        lambda self: done.append(1) or refresh(self))
    before = shown._highlight_area
    for item in shown._block_items.values():
        item.setPos(item.pos().x() + 40, item.pos().y())
    assert not done
    QTest.qWait(20)
    assert len(done) == 1 and shown._highlight_area != before


def test_deleting_the_element_ends_it_and_undo_does_not_bring_it_back(shown):
    from raptor.gui.ui.diagram_commands import DeleteCmd
    sections = shown._rbd_ref.sections
    block = [r for r in sections["BLOCK_DATA"].rows if int(r["ID"]) == TRACKER]
    links = [r for r in sections["LINK_DATA"].rows
             if int(r["ID"]) in (VIA_TRACKER, 228)]
    shown._stack.push(DeleteCmd(shown, block, [], [], links))
    assert TRACKER not in shown._block_items and shown.highlight is None
    shown.grab()                             # paints without the lost items
    shown._stack.undo()
    assert TRACKER in shown._block_items and shown.highlight is None


def test_undoing_a_new_link_ends_its_highlight(shown):
    link = shown.connect_elements("Node", 22, "Node", ARRAY)
    assert link and shown.show_highlight("node", 22, link) == "element"
    shown._stack.undo()
    assert shown.highlight is None


def test_deleting_only_the_link_ends_it(shown):
    shown._remove_link(VIA_TRACKER)
    assert shown.highlight is None


def test_another_level_or_model_ends_it(win, shown):
    from raptor.core.fileio.rbds import load_rbds
    shown.go_home()
    assert shown.highlight is None
    assert shown.show_highlight("hier", STATION) == "element"
    win._load_into_app(load_rbds(MODEL), MODEL)
    assert shown.highlight is None


# -- where it is drawn -----------------------------------------------------

def test_exports_do_not_have_it(shown):
    with_it = _picture(shown)
    on_screen = shown.viewport().grab().toImage()
    shown.clear_highlight()
    assert _picture(shown) == with_it
    assert shown.viewport().grab().toImage() != on_screen


@pytest.mark.parametrize("dark", [False, True])
def test_it_is_a_shape_as_well_as_a_colour(shown, dark):
    """Brackets on a frame outside the element: not the selection's look, and
    not told by colour alone."""
    from raptor.gui.resources.design_tokens import DARK_COLOUR, LIGHT_COLOUR
    tokens = DARK_COLOUR if dark else LIGHT_COLOUR
    assert tokens["highlight"] not in (tokens["accent"], tokens["canvas"])
    outline, corners = shown._highlight_shapes()
    item = shown._block_items[TRACKER]
    assert outline.boundingRect().contains(item.sceneBoundingRect())
    assert corners.elementCount() == 12


def test_the_frame_has_a_smallest_size_on_screen(shown):
    shown.zoom_by(0.05)
    frame = shown._highlight_frame(shown._block_items[TRACKER])
    assert frame.width() * shown.transform().m11() >= 25


def test_the_frame_leaves_a_node_s_name_readable(win, view):
    view.show_highlight("node", ARRAY, DIRECT)
    item = view._node_items[ARRAY]
    label = item.mapRectToScene(
        item._name_label.mapRectToParent(item._name_label.boundingRect()))
    assert view._highlight_frame(item).contains(label)


def test_the_view_moves_only_when_the_element_is_out_of_sight(view):
    def bars():
        return (view.horizontalScrollBar().value(),
                view.verticalScrollBar().value())
    view.zoom_by(4)
    view.centerOn(view._node_items[ARRAY])
    zoom, start = view.transform().m11(), bars()
    view.show_highlight("node", ARRAY)
    assert bars() == start
    view.show_highlight("block", 49)
    assert bars() != start and view.transform().m11() == zoom
    centre = view.mapFromScene(
        view._block_items[49].sceneBoundingRect().center())
    assert view.viewport().rect().contains(centre)


def test_an_element_under_the_minimap_is_moved_clear_of_it(view):
    from PySide6.QtCore import QPoint, QRect
    minimap = view._minimap
    view.zoom_by(3)
    view.centerOn(view._node_items[ARRAY])
    QTest.qWait(50)
    minimap.show()

    def corner():
        return QRect(view.viewport().mapFromGlobal(
            minimap.mapToGlobal(QPoint(0, 0))), minimap.size())

    def element():
        return view.mapFromScene(view._highlight_frame(
            view._node_items[ARRAY])).boundingRect()
    away = corner().center() - element().center()
    view.horizontalScrollBar().setValue(
        view.horizontalScrollBar().value() - away.x())
    view.verticalScrollBar().setValue(
        view.verticalScrollBar().value() - away.y())
    assert corner().intersects(element())
    view.show_highlight("node", ARRAY)
    assert not corner().intersects(element())


# -- elements on other levels, and hidden ones -----------------------------

def test_an_element_in_a_hierarchy_highlights_the_hierarchy(win, view):
    view.go_home()
    win._show_on_canvas("block", TRACKER)
    assert view._highlight_items[0] is view._hier_items[STATION]
    assert "Tracker_06 is inside" in win._statusbar.currentMessage()
    assert view._current_parent == 0


def test_an_element_on_a_level_not_shown_says_so(win, view):
    win._show_on_canvas("block", 4)                      # in Station_01
    assert view.highlight is None
    assert "on another level" in win._statusbar.currentMessage()
    win._show_on_canvas("block", 99999)
    assert "Couldn't find" in win._statusbar.currentMessage()


def test_a_hidden_element_leaves_its_link_highlighted(view):
    view._block_items[TRACKER].setVisible(False)
    assert view.show_highlight("block", TRACKER) == ""
    assert view.highlight is None
    view.show_highlight("block", TRACKER, VIA_TRACKER)
    assert view._highlight_items[0] is None
    assert view._highlight_items[1]._link_num == VIA_TRACKER


def _message(win):
    return win._statusbar.currentMessage()


def test_every_highlight_says_so_and_how_to_end_it(win, view):
    view.go_home()
    win._show_on_canvas("block", 4)
    win._show_on_canvas("hier", STATION)
    assert "on another level" not in _message(win)
    assert _message(win).startswith("Showing Station_06. Esc clears it")
    view.clear_highlight()
    assert not _message(win)


def test_the_message_leaves_esc_to_a_run(win, view, monkeypatch):
    monkeypatch.setitem(win.__dict__, "_run_in_progress", True)
    win._run_action.setEnabled(False)
    assert win._run_owns_escape()
    win._show_on_canvas("block", TRACKER)
    assert _message(win).startswith("Showing Tracker_06. Right-click")


def test_a_result_name_that_is_not_in_the_model_says_so(win, view):
    win._show_on_canvas("block", TRACKER)
    win._show_named_on_canvas("block", "Nowhere")
    assert view.highlight is None
    assert _message(win) == "Couldn't find block 'Nowhere' in the model"


# -- the other tables ------------------------------------------------------

def _block_row(table, oid):
    return next(r for r in range(table.rowCount())
                if table.item(r, 1).text() == str(oid))


def test_a_data_tables_click_selects_by_id(win, view):
    for row in win._rbd.sections["BLOCK_DATA"].rows:     # two of one name
        if int(row["ID"]) == 55:
            row["blockName"] = "Tracker_06"
    view._rebuild_scene()
    dock, table = win._data_tables, win._data_tables._blocks_table
    dock.refresh()
    dock._goto_clicked_row(table.item(_block_row(table, 55), 0), "block")
    assert view._block_items[55].isSelected()


def test_the_arrow_keys_in_data_tables_take_the_inspector_along(win, view):
    dock, table = win._data_tables, win._data_tables._blocks_table
    dock.refresh()
    row = _block_row(table, 55)
    dock._goto_clicked_row(table.item(row, 0), "block")
    table.setCurrentCell(row, 0)
    for _step in range(2):
        QTest.keyClick(table, Qt.Key.Key_Up)
    oid = int(table.item(row - 2, 1).text())
    assert view._block_items[oid].isSelected() and view.highlight is None
    QTest.qWait(250)                         # the Inspector follows later
    assert win._inspector._current_block_id == oid
    assert table.currentRow() == row - 2


def test_whole_model_selects_on_the_open_level_and_only_there(win, view):
    dock, table = win._data_tables, win._data_tables._blocks_table
    dock._whole_box.setChecked(True)
    row = _block_row(table, TRACKER)
    dock._goto_clicked_row(table.item(row, 0), "block")
    assert view._block_items[TRACKER].isSelected()
    foreign = _row(table, "Feeder_A")
    dock._goto_clicked_row(table.item(foreign, 0), "block")
    assert view._current_parent == STATION
    assert view._block_items[TRACKER].isSelected()
    view.go_home()
    dock._goto_clicked_row(table.item(_block_row(table, TRACKER), 0), "block")
    assert view._current_parent == 0
    assert view.highlight == ("block", TRACKER, None)


def test_a_result_row_shows_a_name_of_any_kind(win, view):
    win._results.row_shown.emit("element", "Array_06")
    assert view.highlight == ("node", ARRAY, None)
    win._results.row_shown.emit("block", "Tracker_06")
    assert view.highlight == ("block", TRACKER, None)
    win._results.row_shown.emit("block", "no such block")
    assert view.highlight is None


@pytest.mark.parametrize("kind", ["block", "element"])
def test_a_result_row_shows_and_goes_to_the_same_element(win, view, kind):
    """A hierarchy among a ranking's "elements"."""
    view.go_home()
    win._show_named_on_canvas(kind, "Station_06")
    assert view.highlight == ("hier", STATION, None)
    if kind == "block":                      # what the charts send for one
        win._on_result_element_clicked(kind, "Station_06")
        assert view._hier_items[STATION].isSelected()


def test_an_element_can_have_the_name_of_a_remainder_row(win, view):
    """A result table's "other" row is the rest, unless an element is
    really called that."""
    win._statusbar.clearMessage()
    win._results.row_shown.emit("element", "other")
    win._on_result_element_clicked("hierarchy", "other")
    assert view.highlight is None and not win._statusbar.currentMessage()
    for r in win._rbd.sections["BLOCK_DATA"].rows:
        if int(r["ID"]) == TRACKER:
            r["blockName"] = "other"
    for r in win._rbd.sections["HIERARCHY_DATA"].rows:
        if int(r["ID"]) == STATION:
            r["hierarchyName"] = "other"
    win._results.row_shown.emit("element", "other")
    assert view.highlight == ("block", TRACKER, None)
    view.go_home()
    win._on_result_element_clicked("hierarchy", "other")
    assert view._current_parent == STATION


def test_a_path_tells_two_hierarchies_of_one_name_apart(win, view):
    rows = {int(r["ID"]): r for r in win._rbd.sections["HIERARCHY_DATA"].rows}
    rows[107]["hierarchyName"] = "Station_05"
    inner = view._LOCATE["hier"][1]
    rows[107][inner] = STATION                      # inside Station_06
    view.go_home()
    view._rebuild_scene()
    assert view.element_id("hier", "Station_05") == 105
    assert view.element_id("hier", "Station_06 > Station_05") == 107
    assert view.element_id("block", "Station_06 > Tracker_06") == TRACKER
    # A place that is no longer there: the name alone.
    assert view.element_id("hier", "Gone > Station_06") == STATION
    win._on_result_element_clicked("hierarchy", "Station_06 > Station_05")
    assert view._current_parent == 107


def test_a_tags_row_shows_and_a_double_click_selects(win, view):
    panel = win._tags_panel
    item = QTableWidgetItem("Tracker_06")
    item.setData(Qt.ItemDataRole.UserRole, f"block:{TRACKER}")
    panel._table.setRowCount(1)
    panel._table.setItem(0, 0, item)
    panel._table.cellClicked.emit(0, 0)
    assert view.highlight == ("block", TRACKER, None)
    assert not view._block_items[TRACKER].isSelected()
    panel._table.cellDoubleClicked.emit(0, 0)
    assert view._block_items[TRACKER].isSelected()


def test_a_failure_effects_row_shows_its_element(win, view):
    from raptor.gui.ui.fev_inspector import Row
    panel = win._fev_inspector
    table = next(t for t in panel.findChildren(QTableWidget))
    panel._rows = [Row("SYSTEM", "SYSTEM", heading=True),
                   Row("Failed components", "Tracker_06", "Repairing",
                       locator=("block", TRACKER))]
    table.cellClicked.emit(0, 0)                         # a heading
    assert view.highlight is None
    table.cellClicked.emit(1, 0)
    assert view.highlight == ("block", TRACKER, None)


def test_a_weak_link_row_shows_the_full_name(win, view):
    table = QTableWidget(1, 1)
    item = QTableWidgetItem("Tracker…")
    item.setData(Qt.ItemDataRole.UserRole, "Tracker_06")
    table.setItem(0, 0, item)
    win._results.attach_goto_menu(table, "block")
    table.cellClicked.emit(0, 0)
    assert view.highlight == ("block", TRACKER, None)


def test_a_phases_row_shows_its_element(win, view, monkeypatch):
    from raptor.gui.ui.phasing_dialog import PhasingDialog
    dialog = PhasingDialog(win)
    dialog._add_phase()
    table = dialog._tables["block"]
    row = next(r for r in range(table.rowCount())
               if dialog._row_oid(table, r) == TRACKER)
    table.cellClicked.emit(row, 0)
    assert view.highlight == ("block", TRACKER, None)
    offered = []
    monkeypatch.setattr(dialog, "_exec_cell_menu", lambda menu, _pos:
                        offered.extend(a.text() for a in menu.actions()))
    table.scrollToItem(table.item(row, 0))
    dialog._on_cell_menu(table, "block",
                         table.visualItemRect(table.item(row, 0)).center())
    assert offered == ["Go to element"]
    dialog.reject()


def test_a_node_on_another_level_keeps_its_own_k_in_phases(win, view):
    from raptor.gui.ui.phasing_dialog import PhasingDialog
    dialog = PhasingDialog(win)
    here = dialog._own_k(ARRAY)
    view.go_home()
    assert ARRAY not in view.nodes
    assert dialog._own_k(ARRAY) == here >= 1
    dialog.reject()


def test_optimise_maintenance_rows_show_their_block(win, view):
    from raptor.gui.ui.optimise_dialogs import PmDialog
    dialog = PmDialog(win)
    dialog.table.setRowCount(1)
    dialog.table.setItem(0, 0, QTableWidgetItem("Tracker_06"))
    dialog.table.cellClicked.emit(0, 0)
    assert view.highlight == ("block", TRACKER, None)
    dialog.close()


def test_a_top_level_hierarchy_is_not_its_namesake_on_the_open_level(
        win, view):
    from raptor.gui.ui.ranked_items_dialog import _where
    rows = {int(r["ID"]): r for r in win._rbd.sections["HIERARCHY_DATA"].rows}
    rows[107]["hierarchyName"] = "Station_05"
    rows[107][view._LOCATE["hier"][1]] = STATION       # inside Station_06
    view.enter_level(STATION)
    assert view.element_id("hier", "Station_05") == 107        # a bare name
    row = {"name": "Station_05", "path": "Station_05",
           "element_kind": "hierarchy"}
    win._on_result_element_clicked("hierarchy", _where(row))
    assert view._current_parent == 105
    # No longer at the top level: the name alone. Not in the model: no mark
    # of a path in the message.
    assert view.element_id("block", " > Tracker_06") == TRACKER
    win._show_named_on_canvas("hierarchy", " > Gone")
    assert "'Gone'" in win._statusbar.currentMessage()


def test_all_items_rows_show_and_go_to_their_element(win):
    from types import SimpleNamespace
    from raptor.api.insight.ranking import Column, RankedTable
    from raptor.gui.ui.ranked_items_dialog import (
        RankedItemsDialog, _canvas_kind)
    spec = SimpleNamespace(kind="pareto", provenance={})
    rows = [{"rank": 1, "name": "Array_06"}, {"rank": 2, "name": "Tracker_06"},
            {"rank": 3, "name": "Not in a hierarchy"},
            {"rank": 4, "name": "Array_06", "path": "Station_06 > Array_06"}]
    for row in rows:
        row["element_kind"] = _canvas_kind(spec, row)
    shown, gone = [], []
    dialog = RankedItemsDialog(
        RankedTable("t", [Column("rank", "rank", "count"),
                          Column("name", "name", "text")], rows), win,
        show_row=lambda *ref: shown.append(ref),
        go_to=lambda *ref: gone.append(ref))
    table = dialog.table_widget
    table.sortItems(0, Qt.SortOrder.DescendingOrder)
    table.cellClicked.emit(1, 0)                     # not on the canvas
    table.cellClicked.emit(2, 0)
    table.cellClicked.emit(0, 0)
    assert shown == [("element", "Tracker_06"),
                     ("element", "Station_06 > Array_06")]
    assert "Click a row to see it on the canvas" in dialog.summary.text()
    menu = dialog.rows_shown.menu(
        table.visualItemRect(table.item(2, 0)).center())
    menu.actions()[0].trigger()
    assert gone == [("element", "Tracker_06")]
    spec.provenance["row_kind"] = "phase"
    assert _canvas_kind(spec, {"name": "Cruise"}) is None


def test_cost_categories_are_not_elements(win, view):
    """Not in All items, and not on the chart either."""
    from raptor.api.insight import ranking
    from raptor.api.insight.charts import cost_categories
    from raptor.gui.ui.chart_widget import ChartWidget
    from raptor.gui.ui.ranked_items_dialog import (
        RankedItemsDialog, _canvas_kind)
    spec = cost_categories(None, {"capital": 100.0, "repair": 40.0}, 1)
    items = ranking.ranked_table(spec)
    for row in items.rows:
        row["element_kind"] = _canvas_kind(spec, row)
    shown = []
    dialog = RankedItemsDialog(items, win,
                               show_row=lambda *ref: shown.append(ref))
    dialog.table_widget.cellClicked.emit(0, 0)
    assert len(items.rows) == 2 and shown == []
    assert "Click a row" not in dialog.summary.text()
    chart = ChartWidget()
    chart.resize(600, 300)
    chart.set_spec(spec)
    chart.grab()
    assert {kind for _r, kind, _n in chart._hits} == {"category"}


def test_the_row_menu_and_tooltip_are_translated(win, view):
    from raptor.gui import i18n
    from raptor.gui.ui.row_highlight import RowShows
    i18n.install(QApplication.instance(), "de")
    try:
        win._inspector.show_node(BUS, view.nodes)
        table = _table(win, "FlowInLinks")
        assert "Verbindung" in table.item(0, 0).toolTip()
        menu = table.findChild(RowShows).menu(
            table.visualItemRect(table.item(0, 0)).center())
        assert menu.actions()[0].text() == "Zum Element gehen"
    finally:
        i18n.install(QApplication.instance(), "en")


# -- going to an element by its id -----------------------------------------

def test_focus_on_dependency_goes_to_the_master_not_its_namesake(win, view):
    """Two blocks have one name: the master is on Home, the other on the open
    level."""
    rows = {int(r["ID"]): r for r in win._rbd.sections["BLOCK_DATA"].rows}
    rows[1]["blockName"] = rows[49]["blockName"] = "Twin"
    view.set_block_dep_master(TRACKER, 1, "RBDBlock")
    view._rebuild_scene()
    assert view._current_parent == STATION
    view._on_dep_click(view._block_items[TRACKER])
    assert view._current_parent == 0
    assert view._block_items[1].isSelected()


# -- switchover values that are not used (#875) -----------------------------

def _standby_state(win):
    from PySide6.QtWidgets import QLabel
    table = _table(win, "StandbyLinks")
    k_star = next(e for e in win._inspector.findChildren(QLineEdit)
                  if e.accessibleName() == "k*")
    note = any(l.text().startswith("Used when standby")
               for l in win._inspector.findChildren(QLabel))
    open_ = table.editTriggers() != QAbstractItemView.EditTrigger.NoEditTriggers
    return open_, k_star.isEnabled(), not note


def test_switchover_follows_the_standby_tick(win, view):
    undo = view._stack.count()
    QTest.qWait(100)
    assert view._stack.count() == undo       # greying a cell is not an edit
    assert _standby_state(win) == (False, False, False)
    table = _table(win, "StandbyLinks")
    assert all(table.item(0, c).text() for c in range(table.columnCount()))
    view.set_node_cold_standby(BUS, True)
    QTest.qWait(100)
    assert _standby_state(win) == (True, True, True)
    view._stack.undo()
    QTest.qWait(100)
    assert _standby_state(win) == (False, False, False)


def test_the_end_of_a_run_does_not_open_unused_values(win, view):
    table = _table(win, "StandbyLinks")
    table.set_locked(True)
    table.set_locked(False)
    assert table.editTriggers() == \
        QAbstractItemView.EditTrigger.NoEditTriggers


# -- selected, pointed at, or both (#876) ------------------------------------

def _magenta(view, rect):
    """How many pixels of the canvas in `rect` are some shade of magenta
    (a thin line is never the exact colour)."""
    from PySide6.QtGui import QColor
    image = view.viewport().grab(rect).toImage()
    pixels = (QColor(image.pixel(x, y)) for x in range(image.width())
              for y in range(image.height()))
    return sum(c.red() > c.green() + 25 and c.blue() > c.green() + 12
               for c in pixels)


@pytest.mark.parametrize("dark", [False, True])
def test_a_selection_is_magenta_and_only_a_row_glows(win, view, dark):
    from raptor.gui.resources.design_tokens import ThemeManager
    ThemeManager.instance().set_dark(dark)
    try:
        item = view._block_items[TRACKER]
        view._scene.clearSelection()
        view.centerOn(item)
        QTest.qWait(50)
        box = view.mapFromScene(item.sceneBoundingRect()).boundingRect() \
            .adjusted(-18, -18, 18, 18)
        assert _magenta(view, box) < 15         # the colour fringe of text
        item.setSelected(True)
        selected = _magenta(view, box)
        assert selected > 50
        # Both at once: the ring stays, and the frame and glow join it.
        view.show_highlight("block", TRACKER)
        assert item.isSelected()
        assert _magenta(view, box) > 3 * selected
        view.clear_highlight()
        assert _magenta(view, box) == selected
    finally:
        ThemeManager.instance().set_dark(False)
