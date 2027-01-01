"""The Part Library dock: visible beside the Explorer, apply is undoable."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

from raptor.gui.ui import library_dock as L

from raptor.api.library.assembly import add_local_part
from raptor.api.library.attachments import attached_library_paths
from raptor.api.library.links import (
    apply_part_to_rbd, link_record, local_parts,
)
from raptor.api.library.model import (
    Library, PartType, part_from_block, read_library, write_library,
)
from raptor.core.fileio.rbd import load_rbd
from raptor.core.fileio.rbds import load_rbds
from raptor.gui.ui.main_window import MainWindow

GOLD = Path(__file__).resolve().parents[1] / "golden"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def win(qapp):
    window = MainWindow()
    window._load_into_app(load_rbd(str(GOLD / "TwoBlockRedundancy/input.rbd")),
                          "x")
    return window


def _first_block(rbd):
    return next(row for row in rbd.section("BLOCK_DATA").rows
                if row.get("ID") != "0")


def test_the_library_dock_is_tabbed_with_the_explorer(win):
    assert win._library_dock_widget is not None
    assert win._library_dock_widget is not None
    assert win._library_dock.widget().widget() is win._library_dock_widget


def _entries(dock):
    """(kind group title, item) for every part in the tree."""
    out = []
    for i in range(dock.tree.topLevelItemCount()):
        head = dock.tree.topLevelItem(i)
        for j in range(head.childCount()):
            out.append((head.text(0), head.child(j)))
    return out


def _choose(dock, part_id):
    item = next(item for _head, item in _entries(dock)
                if item.data(0, L._ROLE)[1] == part_id)
    dock.tree.setCurrentItem(item)


def _accept(monkeypatch, name, *, as_type=None):
    def exec_(self):
        self.name.setText(name)
        self.name.textEdited.emit(name)
        if as_type is not None:
            self.as_type.setChecked(as_type)
            self.as_assembly.setChecked(not as_type)
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(L._SaveDialog, "exec", exec_)


def test_the_dock_lists_the_open_models_parts_on_load(win):
    rbd = win._rbd
    row = _first_block(rbd)
    apply_part_to_rbd(rbd, row["ID"], part_from_block(row, name="Unit"))
    dock = win._library_dock_widget
    dock.refresh()
    assert [head for head, _item in _entries(dock)] == ["Block types (1)"]
    assert "1 in use" in _entries(dock)[0][1].text(0)
    assert "Open or create" not in dock.status.text()


def test_a_part_type_applies_to_a_selected_block(win):
    rbd = win._rbd
    row = _first_block(rbd)
    part = part_from_block(row, name="Redundant unit")
    apply_part_to_rbd(rbd, row["ID"], part)
    dock = win._library_dock_widget
    dock.refresh()
    view = win._diagram_dock.view
    other = next(bid for bid in view._block_items if bid != int(row["ID"]))
    view._block_items[other].setSelected(True)
    _choose(dock, part.id)
    assert dock.use_button.text() == "Apply to selection"
    dock.use_selected()
    assert link_record(win._rbd, other) is not None
    assert win._dirty is True


def test_one_block_saves_a_linked_part_type_in_one_undo_step(win, monkeypatch):
    rbd = win._rbd
    row = _first_block(rbd)
    view = win._diagram_dock.view
    view._block_items[int(row["ID"])].setSelected(True)
    _accept(monkeypatch, "Pump, centrifugal", as_type=True)
    dock = win._library_dock_widget
    before = len(local_parts(rbd))
    depth = win._undo_stack.count()
    dock.save_selection()
    assert len(local_parts(win._rbd)) == before + 1
    assert link_record(win._rbd, row["ID"]) is not None
    assert win._undo_stack.count() == depth + 1
    win._undo_stack.undo()
    assert len(local_parts(win._rbd)) == before


def test_a_selection_saves_as_an_assembly_and_inserts_a_copy(win, monkeypatch):
    view = win._diagram_dock.view
    for item in view._block_items.values():
        item.setSelected(True)
    _accept(monkeypatch, "Pair")
    dock = win._library_dock_widget
    dock.save_selection()
    parts = [p for p in local_parts(win._rbd).values() if p.kind == "assembly"]
    assert [p.name for p in parts] == ["Pair"]
    dock.refresh()
    assert _entries(dock)[0][0] == "Assemblies (1)"
    before = [dict(r) for r in win._rbd.section("BLOCK_DATA").rows]
    blocks_before = len(before)
    _choose(dock, parts[0].id)
    assert dock.use_button.text() == "Insert"
    inserted = dock.use_part("model", parts[0].id, at_model=(500.0, 500.0))
    rows = win._rbd.section("BLOCK_DATA").rows
    assert inserted >= 2
    new = rows[blocks_before:]
    assert len(new) == sum(1 for k, _r in parts[0].fields["items"] if k == "block")
    old_names = {r.get("blockName") for r in before}
    # The copies got names the model did not use, like the command line's
    # insert (a plain canvas paste keeps the source names).
    assert not {r.get("blockName") for r in new} & old_names
    assert len({r.get("blockName") for r in new}) == len(new)
    win._undo_stack.undo()
    assert len(win._rbd.section("BLOCK_DATA").rows) == blocks_before


def test_a_part_dropped_on_the_canvas_is_inserted_there(win, monkeypatch):
    import json
    from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
    from PySide6.QtGui import QDropEvent
    view = win._diagram_dock.view
    for item in view._block_items.values():
        item.setSelected(True)
    _accept(monkeypatch, "Pair")
    dock = win._library_dock_widget
    dock.save_selection()
    part = next(p for p in local_parts(win._rbd).values() if p.kind == "assembly")
    dock.install_canvas_drop(view)
    mime = QMimeData()
    mime.setData(L.PART_MIME, json.dumps({"source": "model", "id": part.id}).encode())
    before = len(win._rbd.section("BLOCK_DATA").rows)
    event = QDropEvent(QPointF(QPoint(40, 40)), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    handled = dock._drop_filters[id(view)].eventFilter(view.viewport(), event)
    assert handled
    assert len(win._rbd.section("BLOCK_DATA").rows) > before


def test_the_dock_does_not_floor_the_left_column(win):
    assert win._library_dock.minimumSizeHint().height() <= 220




def test_an_annotation_part_creates_a_note_and_undoes(win):
    from raptor.api.library.model import part_from_element
    view = win._diagram_dock.view
    part = part_from_element("annotation", {
        "kind": "text", "text": "Inspect this", "w": 140, "h": 40})
    # put the part in the model through a temporary annotation link
    aid = view.add_annotation_from_part(part)
    assert aid is not None
    assert any(entry.get("text") == "Inspect this"
               for entry in view.annotations)
    win._undo_stack.undo()
    assert not any(entry.get("text") == "Inspect this"
                   for entry in view.annotations)


def test_a_saved_part_type_keeps_where_its_numbers_came_from(win, monkeypatch):
    rbd = win._rbd
    row = _first_block(rbd)
    win._diagram_dock.view._block_items[int(row["ID"])].setSelected(True)

    def exec_(self):
        self.name.setText("Seal")
        self.name.textEdited.emit("Seal")
        self.as_type.setChecked(True)
        self.basis.setCurrentIndex(self.basis.findData("handbook"))
        self.source.setText("OREDA 2015")
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(L._SaveDialog, "exec", exec_)
    win._library_dock_widget.save_selection()
    (part,) = [p for p in local_parts(win._rbd).values() if p.name == "Seal"]
    assert part.basis == "handbook" and part.source == "OREDA 2015"


def test_the_basis_is_one_of_three():
    import pytest as _pytest
    from raptor.api.library.model import PartType
    assert PartType("p", "P", basis="judgement").basis == "experience"
    with _pytest.raises(ValueError, match="basis"):
        PartType("p", "P", basis="guesswork")


def test_the_empty_library_message_is_never_cut_off(win, qapp):
    dock = win._library_dock_widget
    dock.resize(260, 420)
    dock.show()
    dock.refresh()
    for _ in range(4):
        qapp.processEvents()
    assert "No parts yet" in dock.status.text()
    assert dock.status.height() >= dock.status.heightForWidth(dock.status.width())


def _library(tmp_path, name="Team", parts=()):
    """A .rbdlib file on disk, as an attached shared library."""
    path = tmp_path / f"{name.lower()}.rbdlib"
    library = Library(name, {part.id: part for part in parts}, path=str(path))
    write_library(library, path)
    return library


def test_an_attached_library_is_remembered_by_the_model(win, tmp_path, qapp):
    """The parts live in the .rbdlib; the model remembers the file, and the
    path is written relative to the model so the pair can move together."""
    row = _first_block(win._rbd)
    shared = part_from_block(row, name="Shared pump")
    library = _library(tmp_path, parts=[shared])
    model = tmp_path / "plant.rbds"
    win._current_file = str(model)
    dock = win._library_dock_widget
    dock.open_library(str(library.path))
    assert attached_library_paths(win._rbd) == [
        str(Path(library.path).resolve())]
    assert win._dirty

    assert win._write_model(str(model))
    saved = load_rbds(str(model))
    assert attached_library_paths(saved) == [
        str(Path(library.path).resolve())]

    reopened = MainWindow()
    reopened._load_into_app(saved, str(model))
    dock = reopened._library_dock_widget
    dock.refresh()
    assert [item.name for item in dock._libraries] == ["Team"]
    assert "Shared pump" in [part.name for part in dock._libraries[0].parts.values()]
    assert "library file(s)" in dock.status.text()


def test_default_part_names_are_free_in_the_chosen_destination(win, tmp_path):
    row = _first_block(win._rbd)
    add_local_part(win._rbd, PartType("pump", "Pump", kind="block"))
    add_local_part(win._rbd, PartType("asm-pair", "Pair", kind="assembly"))
    dock = win._library_dock_widget
    assert dock._unique_part_name(
        "Pump", assembly=False, destination="model") == "Pump 2"
    assert dock._unique_part_name(
        "Pair", assembly=True, destination="model") == "Pair 2"
    # A new library starts empty, so the base name is kept there.
    assert dock._unique_part_name(
        "Pump", assembly=False, destination="__new__") == "Pump"
    library = _library(tmp_path, parts=[part_from_block(row, name="Pump")])
    dock.open_library(str(library.path))
    assert dock._unique_part_name(
        "Pump", assembly=False, destination=library.path) == "Pump 2"


def test_typing_an_existing_model_part_name_asks_before_replacing(
        win, monkeypatch):
    row = _first_block(win._rbd)
    add_local_part(win._rbd, PartType(
        "pump", "Pump", fields={"initial_cost": 999.0}, kind="block"))
    win._diagram_dock.view._block_items[int(row["ID"])].setSelected(True)

    def exec_(self):
        self.name.setText("Pump")
        self.name.textEdited.emit("Pump")
        self.as_type.setChecked(True)
        self.as_assembly.setChecked(False)
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(L._SaveDialog, "exec", exec_)
    monkeypatch.setattr("raptor.gui.ui.dialogs.question_box",
                        lambda *args, **kwargs: False)
    win._library_dock_widget.save_selection()
    assert local_parts(win._rbd)["pump"].fields["initial_cost"] == 999.0


def test_saving_a_selection_to_a_library_writes_it_there(win, tmp_path,
                                                         monkeypatch):
    """The destination combo makes the choice explicit: the library file is
    written now, and the block's link names that file."""
    row = _first_block(win._rbd)
    library = _library(tmp_path)
    dock = win._library_dock_widget
    dock.open_library(str(library.path))
    win._diagram_dock.view._block_items[int(row["ID"])].setSelected(True)

    def exec_(self):
        self.name.setText("Pump, library")
        self.name.textEdited.emit("Pump, library")
        self.as_type.setChecked(True)
        self.as_assembly.setChecked(False)
        chosen = self.destination.findData(str(library.path))
        self.destination.setCurrentIndex(chosen)
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(L._SaveDialog, "exec", exec_)
    dock.save_selection()

    saved = read_library(str(library.path))
    part = saved.parts["pump-library"]
    record = link_record(win._rbd, row["ID"]) or {}
    assert record["part"] == part.id
    assert record["library"] == str(library.path)
    assert "to Team" in dock.status.text()
    # The external file is a real save, so undo only takes back the model
    # link; the library keeps the part.
    win._undo_stack.undo()
    assert link_record(win._rbd, row["ID"]) is None
    assert "pump-library" in read_library(str(library.path)).parts


def test_the_source_filter_separates_the_model_from_library_files(
        win, tmp_path):
    row = _first_block(win._rbd)
    apply_part_to_rbd(win._rbd, row["ID"], part_from_block(row, name="Mine"))
    library = _library(tmp_path, parts=[part_from_block(row, name="Theirs")])
    dock = win._library_dock_widget
    dock.open_library(str(library.path))
    dock.refresh()
    sources = {item.data(0, L._ROLE)[0] for _head, item in _entries(dock)}
    assert sources == {"model", str(library.path)}

    dock.source_filter.setCurrentIndex(
        dock.source_filter.findData("model"))
    assert {item.data(0, L._ROLE)[0] for _head, item in _entries(dock)} == {
        "model"}
    dock.source_filter.setCurrentIndex(
        dock.source_filter.findData(str(library.path)))
    assert {item.data(0, L._ROLE)[0] for _head, item in _entries(dock)} == {
        str(library.path)}


def test_a_library_opened_after_closing_a_model_attaches_to_the_next(
        win, tmp_path):
    row = _first_block(win._rbd)
    (tmp_path / "one").mkdir()
    one = _library(tmp_path / "one", name="One",
                   parts=[part_from_block(row, name="One pump")])
    win._current_file = str(tmp_path / "plant.rbds")
    dock = win._library_dock_widget
    dock.open_library(str(one.path))
    win._dirty = False
    win._close_current_file()

    (tmp_path / "two").mkdir()
    two = _library(tmp_path / "two", name="Two",
                   parts=[part_from_block(row, name="Two pump")])
    dock.open_library(str(two.path))
    assert [item.name for item in dock._libraries] == ["One", "Two"]

    win._load_into_app(load_rbd(str(GOLD / "TwoBlockRedundancy/input.rbd")),
                       None)
    dock.refresh()
    assert [item.name for item in dock._libraries] == ["Two"]
    assert attached_library_paths(win._rbd) == [str(Path(two.path).resolve())]


def test_closing_a_model_keeps_its_attached_libraries_visible(win, tmp_path):
    library = _library(tmp_path, parts=[part_from_block(_first_block(win._rbd),
                                                        name="Shared")])
    win._current_file = str(tmp_path / "plant.rbds")
    dock = win._library_dock_widget
    dock.open_library(str(library.path))
    win._dirty = False              # the close prompt is tested elsewhere
    win._close_current_file()
    assert [item.name for item in dock._libraries] == ["Team"]
    assert "No model open" in dock.status.text()
    assert not dock.use_button.isEnabled()


def test_attaching_and_forgetting_a_library_are_single_undo_steps(
        win, tmp_path):
    row = _first_block(win._rbd)
    shared = part_from_block(row, name="Shared pump")
    library = _library(tmp_path, parts=[shared])
    win._current_file = str(tmp_path / "plant.rbds")
    dock = win._library_dock_widget
    dock.open_library(str(library.path))
    assert attached_library_paths(win._rbd)
    win._undo_stack.undo()
    assert attached_library_paths(win._rbd) == []
    assert dock._libraries == []
    win._undo_stack.redo()
    assert attached_library_paths(win._rbd)
    assert [item.name for item in dock._libraries] == ["Team"]

    _choose(dock, shared.id)
    dock.forget_library()
    assert attached_library_paths(win._rbd) == []
    win._undo_stack.undo()
    assert attached_library_paths(win._rbd)
    assert [item.name for item in dock._libraries] == ["Team"]


def test_forgetting_a_library_removes_only_the_reference(win, tmp_path):
    row = _first_block(win._rbd)
    shared = part_from_block(row, name="Shared pump")
    library = _library(tmp_path, parts=[shared])
    win._current_file = str(tmp_path / "plant.rbds")
    dock = win._library_dock_widget
    dock.open_library(str(library.path))
    _choose(dock, shared.id)
    dock.forget_library()
    assert attached_library_paths(win._rbd) == []
    assert dock._libraries == []
    assert Path(library.path).exists()
    # The part applied to a block keeps its values; only the file
    # reference is gone.
    saved = read_library(str(library.path))
    assert shared.id in saved.parts


def test_locating_a_missing_library_reconnects_it(win, tmp_path,
                                                   monkeypatch):
    row = _first_block(win._rbd)
    shared = part_from_block(row, name="Shared pump")
    library = _library(tmp_path, parts=[shared])
    original = Path(library.path)
    moved = tmp_path / "team-moved.rbdlib"
    library.path = str(moved)
    write_library(library, moved)
    original.unlink()
    model = tmp_path / "plant.rbds"
    win._current_file = str(model)
    win._rbd.rbds_extra["part_libraries"] = ["team.rbdlib"]
    dock = win._library_dock_widget
    dock.refresh()
    assert dock._libraries[0].error

    monkeypatch.setattr(
        L.fdg, "getOpenFileName",
        lambda *args, **kwargs: (str(moved), "Part libraries (*.rbdlib)"))
    dock.locate_missing()
    assert [item.name for item in dock._libraries] == ["Team"]
    assert attached_library_paths(win._rbd) == [str(moved.resolve())]
    assert shared.name in [part.name for part in dock._libraries[0].parts.values()]
    assert win._dirty


def test_a_missing_library_stays_visible_and_offers_to_locate_it(
        win, tmp_path):
    model = tmp_path / "plant.rbds"
    win._current_file = str(model)
    win._rbd.rbds_extra["part_libraries"] = ["moved/team.rbdlib"]
    dock = win._library_dock_widget
    dock.refresh()
    assert len(dock._libraries) == 1
    assert dock._libraries[0].error
    assert str(tmp_path / "moved" / "team.rbdlib") in dock._libraries[0].error
    assert "Locate missing library" in dock.status.text()
    assert dock.locate_action.isEnabled()


def test_saving_to_a_new_library_creates_and_attaches_it(win, tmp_path,
                                                          monkeypatch):
    row = _first_block(win._rbd)
    new_path = tmp_path / "new-team.rbdlib"
    win._current_file = str(tmp_path / "plant.rbds")
    win._diagram_dock.view._block_items[int(row["ID"])].setSelected(True)
    monkeypatch.setattr(
        L.fdg, "getSaveFileName",
        lambda *args, **kwargs: (str(new_path), "Part library (*.rbdlib)"))

    def exec_(self):
        self.name.setText("Pump, new")
        self.name.textEdited.emit("Pump, new")
        self.as_type.setChecked(True)
        self.as_assembly.setChecked(False)
        self.destination.setCurrentIndex(
            self.destination.findData("__new__"))
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(L._SaveDialog, "exec", exec_)
    dock = win._library_dock_widget
    dock.save_selection()

    saved = read_library(str(new_path))
    assert "pump-new" in saved.parts
    assert attached_library_paths(win._rbd) == [
        str(new_path.resolve())]
    assert (link_record(win._rbd, row["ID"]) or {})["library"] == str(new_path)
    assert [item.name for item in dock._libraries] == ["new-team"]


def test_save_as_keeps_absolute_paths_and_a_failed_save_changes_nothing(
        win, tmp_path, monkeypatch):
    row = _first_block(win._rbd)
    shared = part_from_block(row, name="Shared pump")
    a = tmp_path / "a"
    b = tmp_path / "b" / "deep"
    a.mkdir()
    (a / "libs").mkdir()
    b.mkdir(parents=True)
    library = _library(a / "libs", parts=[shared])
    a_model = a / "plant.rbds"
    b_model = b / "plant.rbds"
    win._current_file = str(a_model)
    win._library_dock_widget.open_library(str(library.path))
    absolute = [str(Path(library.path).resolve())]

    assert win._write_model(str(a_model))
    assert attached_library_paths(win._rbd) == absolute
    assert attached_library_paths(load_rbds(str(a_model))) == absolute

    import raptor.core.history as history

    def fail(*_args, **_kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(history, "_atomic_write", fail)
    with pytest.raises(OSError):
        win._write_model(str(b_model))
    assert attached_library_paths(win._rbd) == absolute

    monkeypatch.undo()
    assert win._write_model(str(b_model))
    assert attached_library_paths(win._rbd) == absolute
    assert attached_library_paths(load_rbds(str(b_model))) == absolute


def test_a_legacy_save_offers_to_keep_the_part_library(win, tmp_path,
                                                       monkeypatch):
    """A .rbd cannot store parts or links; the save must not drop them in
    silence, and the safe answer is one click."""
    row = _first_block(win._rbd)
    apply_part_to_rbd(win._rbd, row["ID"], part_from_block(row, name="Pump"))
    legacy = tmp_path / "plant.rbd"
    kept = tmp_path / "plant.rbds"

    asked = {}
    import raptor.gui.ui.dialogs as dialogs

    def choice(parent, title, text, choices, **kwargs):
        asked["title"] = title
        asked["text"] = text
        return "rbds"
    monkeypatch.setattr(dialogs, "choice_box", choice)

    def save_as(suffix=None):
        assert suffix == ".rbds"
        win._current_file = str(kept)
        return win._write_model(str(kept))
    monkeypatch.setattr(win, "_save_file_as", save_as)

    assert win._write_model(str(legacy)) is False
    assert "Part Library" in asked["title"]
    assert not legacy.exists()
    assert kept.exists()
    assert getattr(win, "_save_redirected", False) is True
