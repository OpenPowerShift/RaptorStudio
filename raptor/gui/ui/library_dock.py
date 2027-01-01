"""The Part Library dock: reusable assemblies and part types (WP-4.3).

Two kinds of entry, grouped in one tree:

* **Assemblies** -- structure: any selection (a hierarchy with everything
  inside it, a redundant group with its nodes, an event) saved with its
  internal links.  Drag one onto the canvas, or double-click it, to insert
  a fresh copy (new ids, free names).
* **Part types** -- values: a block's (or node's, event's) data applied to
  elements that already exist, which then follow the part when it changes.

Every action is one undo step.  The engine never sees anything but ordinary
elements.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QMimeData, QObject, Qt
from PySide6.QtGui import QDrag, QUndoCommand
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox,
    QPushButton, QRadioButton, QToolButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from raptor.gui.ui import filedialogs as fdg
from raptor.api.library.assembly import (
    ASSEMBLY, add_local_part, adapted_buffer, assembly_from_buffer, describe,
    renamed_buffer,
)
from raptor.api.library.attachments import (
    attach_library, attached_library_paths, detach_library,
    resolve_library_path,
)
from raptor.api.library.links import (
    all_links, apply_part_to_rbd, detach_element_rbd, element_record,
    local_parts, pending_updates,
)
from raptor.api.library.model import (
    Library, part_from_element, part_id, read_library, write_library,
)
from raptor.core.images import carry
from raptor.gui.resources.design_tokens import SPACING
from raptor.gui.ui import msgbox
from raptor.gui.ui.diagram_commands import _ViewCmd

#: Drag payload: {"source": ..., "id": ...} as JSON.
PART_MIME = "application/x-raptor-studio-part"

#: Tree groups, in display order: (kind, heading).
GROUPS = (
    (ASSEMBLY, "Assemblies"),
    ("block", "Block types"),
    ("node", "Node types"),
    ("event", "Event types"),
    ("hierarchy", "Hierarchy types"),
    ("annotation", "Notes"),
)
_ROLE = Qt.ItemDataRole.UserRole


class _PartSnapshotCmd(_ViewCmd):
    """One undoable part action: restore the block rows and link record."""

    def __init__(self, view: Any, before: tuple[Any, Any],
                 after: tuple[Any, Any], text: str) -> None:
        super().__init__(view, text)
        self._before = (copy.deepcopy(before[0]), copy.deepcopy(before[1]))
        self._after = (copy.deepcopy(after[0]), copy.deepcopy(after[1]))

    def _apply(self, state: tuple[Any, Any]) -> None:
        rows, extra = state
        rbd = self._v.rbd
        rbd.section("BLOCK_DATA").rows[:] = copy.deepcopy(rows)
        rbd.rbds_extra = copy.deepcopy(extra)
        self._v.load_rbd(rbd, keep_history=True)
        self._done()

    def redo(self) -> None:
        self._apply(self._after)

    def undo(self) -> None:
        self._apply(self._before)


class _LibraryRefCmd(QUndoCommand):
    """One undoable attachment change: the model's library reference list."""

    def __init__(self, dock: LibraryDock, before: dict[str, Any],
                 after: dict[str, Any], text: str) -> None:
        super().__init__(text)
        self._dock = dock
        self._before = copy.deepcopy(before)
        self._after = copy.deepcopy(after)

    def _apply(self, extra: dict[str, Any]) -> None:
        rbd = self._dock._rbd()
        if rbd is None:
            return
        rbd.rbds_extra = copy.deepcopy(extra)
        self._dock._mark_model_dirty()
        self._dock.refresh()

    def redo(self) -> None:
        self._apply(self._after)

    def undo(self) -> None:
        self._apply(self._before)


class _PartTree(QTreeWidget):
    """The grouped part list; dragging an entry carries its identity."""

    def mimeData(self, items):  # noqa: N802 - Qt name
        mime = QMimeData()
        data = items[0].data(0, _ROLE) if items else None
        if data:
            mime.setData(PART_MIME, json.dumps(
                {"source": data[0], "id": data[1]}).encode("utf-8"))
        return mime

    def mimeTypes(self):  # noqa: N802 - Qt name
        return [PART_MIME]

    def startDrag(self, actions):  # noqa: N802 - Qt name
        item = self.currentItem()
        if item is None or not item.data(0, _ROLE):
            return
        drag = QDrag(self)
        drag.setMimeData(self.mimeData([item]))
        drag.exec(Qt.DropAction.CopyAction)


class _CanvasDrop(QObject):
    """Accepts a part dropped on the canvas viewport."""

    def __init__(self, dock: LibraryDock, view: Any) -> None:
        super().__init__(view)
        self._dock, self._view = dock, view

    def eventFilter(self, _obj, event) -> bool:  # noqa: N802 - Qt name
        kind = event.type()
        if kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
            if event.mimeData().hasFormat(PART_MIME):
                event.acceptProposedAction()
                return True
        elif kind == QEvent.Type.Drop and event.mimeData().hasFormat(PART_MIME):
            try:
                data = json.loads(bytes(event.mimeData().data(PART_MIME).data()))
            except ValueError:
                return False
            scene = self._view.mapToScene(event.position().toPoint())
            self._dock.use_part(str(data.get("source")), str(data.get("id")),
                                at_model=self._view.scene_to_model(scene))
            event.acceptProposedAction()
            return True
        return False


#: (stored basis, what the save dialog shows) for a part type's numbers.
BASIS_CHOICES = (("data", "Data — measured on our own equipment"),
                 ("handbook", "Handbook — a published source"),
                 ("experience", "Experience — the team's estimate"))


class _SaveDialog(QDialog):
    """Name the new entry, choose where it lives, and its kind."""

    def __init__(self, parent: QWidget, default: str, single_block: bool,
                 destinations: list[tuple[str, str]] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Save to Part Library")
        form = QFormLayout(self)
        self.name = QLineEdit(default)
        form.addRow("Name:", self.name)
        self.category = QLineEdit()
        self.category.setPlaceholderText("optional, e.g. Pumps")
        form.addRow("Category:", self.category)
        # Where the part lives decides whether the model's own save/close
        # prompt protects it. This model is the safe default; a shared
        # library file is written immediately.
        self.destination = QComboBox()
        # These two are direct literals so the locale catalogue scan sees
        # them; library names are data and stay as the user named them.
        self.destination.addItem("This model (saved with the model)", "model")
        for key, label in destinations or ():
            if key not in ("model", "__new__"):
                self.destination.addItem(label, key)
                self.destination.setItemData(
                    self.destination.count() - 1, str(key),
                    Qt.ItemDataRole.ToolTipRole)
        self.destination.addItem("New library file…", "__new__")
        self.destination.setToolTip(
            "This model: saved when you save the model. A library file: "
            "written now, and shared with every model that attaches it.")
        self.destination.setAccessibleName("Save to")
        form.addRow("Save to:", self.destination)
        self.as_assembly = QRadioButton(
            "Assembly — a copy of the selection to insert anywhere")
        self.as_type = QRadioButton(
            "Part type — this block's values; the block follows it")
        self.as_assembly.setChecked(not single_block)
        self.as_type.setChecked(single_block)
        self.as_type.setEnabled(single_block)
        form.addRow(self.as_assembly)
        form.addRow(self.as_type)
        # where a part type's numbers came from: the reviewer's first question
        self.basis = QComboBox()
        for key, text in BASIS_CHOICES:
            self.basis.addItem(text, key)
        self.basis.setCurrentIndex(len(BASIS_CHOICES) - 1)
        self.basis.setToolTip("Where the failure and repair numbers came from; "
                              "kept with the part type")
        form.addRow("Numbers from:", self.basis)
        self.source = QLineEdit()
        self.source.setPlaceholderText("optional, e.g. OREDA 2015 table 4.2")
        form.addRow("Source:", self.source)
        for widget in (self.basis, self.source):
            widget.setEnabled(single_block)
        self.as_type.toggled.connect(
            lambda on: [w.setEnabled(on) for w in (self.basis, self.source)])
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        from raptor.gui.ui.dialog_help import add_help_button
        add_help_button(self, buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)


class LibraryDock(QWidget):
    """Assemblies and part types from the model and attached libraries."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._libraries: list[Library] = []
        #: The model the attachment list above came from. A dock keeps its
        #: libraries visible with no model open; opening a DIFFERENT model
        #: replaces them with that model's own attachments.
        self._synced_model: Any = None
        #: Libraries opened while no model was open: keep and attach them
        #: to the next model rather than let the close lose them.
        self._session_paths: set[str] = set()
        self._drop_filters: dict[int, _CanvasDrop] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACING["sm"], SPACING["sm"],
                               SPACING["sm"], SPACING["sm"])
        lay.setSpacing(SPACING["sm"])
        lay.addLayout(self._build_header())
        lay.addWidget(self._build_source_filter())
        self._build_tree(lay)
        lay.addLayout(self._build_buttons())
        self._sync_buttons()

    def _build_header(self) -> QHBoxLayout:
        """The search box and the ⋯ menu of library actions."""
        top = QHBoxLayout()
        top.setSpacing(SPACING["xs"])
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search parts…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh)
        top.addWidget(self.search, 1)
        self.more = QToolButton()
        self.more.setText("⋯")
        self.more.setToolTip("Libraries, sync and detach")
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more.setStyleSheet(
            "QToolButton::menu-indicator { image: none; width: 0; }")
        self.more.setFixedWidth(self.search.sizeHint().height())
        menu = QMenu(self.more)
        menu.addAction("Open library file…", self.add_library)
        self.locate_action = menu.addAction("Locate missing library…",
                                            self.locate_missing)
        self.reload_action = menu.addAction("Reload attached libraries",
                                            self.reload_libraries)
        menu.addAction("Export model parts to a library file…",
                       self.export_library)
        menu.addSeparator()
        menu.addAction("Sync linked elements with their part types",
                       self.sync_parts)
        menu.addAction("Detach the selection from its part types",
                       self.detach_selected)
        menu.addSeparator()
        self.forget_action = menu.addAction("Forget this library",
                                            self.forget_library)
        menu.addAction("Remove this entry from the model", self.remove_selected)
        self.more.setMenu(menu)
        top.addWidget(self.more)
        return top

    def _build_source_filter(self) -> QComboBox:
        """All parts, the model's own, or one attached library."""
        self.source_filter = QComboBox()
        self.source_filter.setObjectName("LibrarySourceFilter")
        self.source_filter.setAccessibleName("Part source filter")
        self.source_filter.setToolTip(
            "Which parts the list shows. Entries marked 'this model' are "
            "saved with the model; library files are shared with every "
            "model that attaches them.")
        self.source_filter.currentIndexChanged.connect(lambda _i: self.refresh())
        self.source_filter.setVisible(False)
        return self.source_filter

    def _build_tree(self, lay: QVBoxLayout) -> None:
        self.tree = _PartTree()
        self.tree.setAccessibleName("Part Library")
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        # Name and "in use" in the first column; where the part lives in a
        # narrow second one, so a long part name can never push the storage
        # marker out of view.
        self.tree.setColumnCount(2)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Fixed)
        self.tree.setColumnWidth(1, 58)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.tree.setMinimumHeight(60)
        self.tree.itemDoubleClicked.connect(lambda _i, _c: self.use_selected())
        self.tree.currentItemChanged.connect(lambda *_: self._sync_buttons())
        self.list = self.tree           # the name older callers use
        lay.addWidget(self.tree, 1)

        self.status = QLabel("")
        self.status.setObjectName("SectionNote")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.status)
        self.follows = self.status      # the name older callers use

    def _build_buttons(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(SPACING["sm"])
        self.use_button = QPushButton("Insert")
        self.use_button.setToolTip(
            "Insert an assembly at the view centre, or apply a part type to "
            "the selected elements (you can also drag an entry onto the "
            "canvas)")
        self.use_button.clicked.connect(self.use_selected)
        self.save_button = QPushButton("Save selection…")
        self.save_button.setToolTip(
            "Save the selected elements as an assembly, or one block's "
            "values as a part type")
        self.save_button.clicked.connect(self.save_selection)
        row.addWidget(self.save_button, 1)
        row.addWidget(self.use_button, 1)
        return row

    # -- context --------------------------------------------------------

    def _window(self) -> Any:
        return self.window()

    def _view(self) -> Any:
        dock = getattr(self._window(), "_diagram_dock", None)
        return getattr(dock, "view", None)

    def _rbd(self) -> Any:
        # The window owns the open model; the view also keeps a reference
        # for element creation, but during File > Close it briefly holds
        # an empty placeholder. Preferring the window keeps the library
        # list alive across that transition instead of treating the
        # placeholder as a different model.
        rbd = getattr(self._window(), "_rbd", None)
        if rbd is not None:
            return rbd
        view = self._view()
        if view is not None and getattr(view, "has_model", True):
            return getattr(view, "_rbd_ref", None)
        return None

    def _model_path(self) -> str | None:
        return getattr(self._window(), "_current_file", None)

    def _library_key(self, path: str) -> str:
        return os.path.normcase(os.path.abspath(str(path)))

    def _attached_library(self, stored: str, model_path: str | None,
                          loaded: dict[str, Library]
                          ) -> tuple[str, Library]:
        path = resolve_library_path(stored, model_path)
        key = self._library_key(path)
        library = loaded.get(key)
        if library is None:
            try:
                library = read_library(path)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                library = Library(Path(path).stem, {}, path=path,
                                  error=str(exc))
        return key, library

    def _loaded_libraries(self, first: bool, same: bool) -> dict[str, Library]:
        """The displayed libraries that still belong to this model."""
        loaded: dict[str, Library] = {}
        for library in self._libraries:
            if not library.path:
                continue
            key = self._library_key(library.path)
            if first or same or key in self._session_paths:
                loaded[key] = library
        return loaded

    def _sync_libraries(self, rbd: Any) -> bool:
        """Bring `_libraries` in line with the model's attachment list.

        Stored libraries are read (or kept as a visible missing entry);
        a library opened before the model was is attached rather than
        dropped. Returns True when the model's list had to change.
        """
        if rbd is None:
            return False
        first_for_this_dock = self._synced_model is None
        same_model = self._synced_model is rbd
        self._synced_model = rbd
        model_path = self._model_path()
        loaded = self._loaded_libraries(first_for_this_dock, same_model)
        ordered: list[Library] = []
        seen: set[str] = set()
        changed = False
        for stored in attached_library_paths(rbd):
            key, library = self._attached_library(stored, model_path, loaded)
            if key in seen:
                continue
            seen.add(key)
            ordered.append(library)
        for key, library in loaded.items():
            if key in seen:
                continue
            if first_for_this_dock or key in self._session_paths:
                # Opened before any model: keep it and attach it now
                # rather than drop it.
                if attach_library(rbd, library.path):
                    changed = True
                self._session_paths.discard(key)
                ordered.append(library)
            # Otherwise it belongs to a different model, or an undo
            # removed its attachment: drop it from this model's view.
        self._libraries = ordered
        return changed

    def _mark_model_dirty(self) -> None:
        """An attachment list change is document data, not a simulation
        edit; mark it dirty so closing asks before losing it."""
        win = self._window()
        if getattr(win, "_loading_model", False):
            return
        mark = getattr(win, "_mark_view_dirty", None) or \
            getattr(win, "_mark_dirty", None)
        if callable(mark):
            mark()

    def _sync_source_filter(self) -> None:
        previous = self.source_filter.currentData()
        self.source_filter.blockSignals(True)
        self.source_filter.clear()
        self.source_filter.addItem("All sources", None)
        self.source_filter.addItem("This model", "model")
        self.source_filter.setItemData(
            self.source_filter.count() - 1,
            "Parts saved in this model; they travel with the model.",
            Qt.ItemDataRole.ToolTipRole)
        for library in self._libraries:
            label = library.name + (" (missing)" if library.error else "")
            self.source_filter.addItem(label, library.path)
            tip = library.path
            if library.error:
                tip += "\n" + library.error
            self.source_filter.setItemData(
                self.source_filter.count() - 1, tip,
                Qt.ItemDataRole.ToolTipRole)
        index = self.source_filter.findData(previous)
        self.source_filter.setCurrentIndex(index if index >= 0 else 0)
        self.source_filter.blockSignals(False)
        self.source_filter.setVisible(bool(self._libraries))

    def _show_destination(self, library: Library | None) -> None:
        """Switch the filter to where the new part just went."""
        key = "model" if library is None else library.path
        index = self.source_filter.findData(key)
        if index >= 0 and index != self.source_filter.currentIndex():
            self.source_filter.setCurrentIndex(index)

    def _parts(self) -> list[tuple[str, Any]]:
        """(source, PartType) for the model and every attached library."""
        out: list[tuple[str, Any]] = []
        rbd = self._rbd()
        if rbd is not None:
            out.extend(("model", part) for part in local_parts(rbd).values())
        for library in self._libraries:
            out.extend((library.path or library.name, part)
                       for part in library.parts.values())
        return out

    def _find(self, source: str, part_id: str) -> Any:
        for candidate_source, part in self._parts():
            if candidate_source == source and part.id == part_id:
                return part
        return None

    def install_canvas_drop(self, view: Any) -> None:
        """Let parts be dropped on `view`'s canvas (once per view)."""
        if id(view) in self._drop_filters:
            return
        view.setAcceptDrops(True)
        view.viewport().setAcceptDrops(True)
        flt = _CanvasDrop(self, view)
        view.viewport().installEventFilter(flt)
        self._drop_filters[id(view)] = flt

    def showEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().showEvent(event)
        view = self._view()
        if view is not None:
            self.install_canvas_drop(view)
        self.refresh()

    # -- listing --------------------------------------------------------

    def _library_for(self, path: str) -> Library | None:
        key = self._library_key(path)
        return next((library for library in self._libraries
                     if self._library_key(library.path) == key), None)

    def _part_for_entry(self, rbd: Any, entry: dict[str, Any]) -> Any:
        """The part a pending update should read, preferring its recorded
        library so two libraries with the same part id cannot cross wires."""
        record = element_record(rbd, entry["kind"], entry["element"]) or {}
        recorded = str(record.get("library") or "")
        if recorded:
            library = self._library_for(recorded)
            if library is not None:
                found = library.parts.get(entry["part"])
                if found is not None:
                    return found
        local = local_parts(rbd).get(entry["part"])
        if local is not None:
            return local
        return next((part for library in self._libraries
                     for part in library.parts.values()
                     if part.id == entry["part"]), None)

    def _source_label(self, source: str) -> str:
        if source == "model":
            return "this model"
        library = self._library_for(source)
        name = library.name if library is not None else Path(source).stem
        return name + (" (missing)" if library is not None and library.error
                       else "")

    def _matches_source(self, source: str, chosen: Any) -> bool:
        if chosen == "model":
            return source == "model"
        if chosen in (None, ""):
            return True
        return self._library_key(source) == self._library_key(str(chosen))

    def _part_item(self, source: str, part: Any,
                   counts: dict[str, int]) -> QTreeWidgetItem:
        where = self._source_label(source)
        detail = (describe(part) if part.kind == ASSEMBLY
                  else f"{counts.get(part.id, 0)} in use")
        marker = "model" if source == "model" else where
        item = QTreeWidgetItem([f"{part.name} · {detail}", marker])
        item.setData(0, _ROLE, (source, part.id))
        storage = ("Stored in this model; saved with it." if source == "model"
                   else f"From library file {source}; not copied into the "
                        "model until applied.")
        tooltip = "\n".join(filter(None, (
            part.name, part.category or None,
            describe(part) if part.kind == ASSEMBLY else
            f"{part.kind} part type, {len(part.fields)} field(s); "
            f"numbers from {part.basis}",
            part.source or None, storage,
            "Drag onto the canvas or double-click to "
            + ("insert a copy" if part.kind == ASSEMBLY
               else "apply it to the selection"))))
        item.setToolTip(0, tooltip)
        item.setToolTip(1, storage)
        return item

    def _empty_status(self, rbd: Any, needle: str) -> str:
        chosen = self.source_filter.currentData()
        if rbd is not None and chosen not in (None, "", "model"):
            library = self._library_for(str(chosen))
            if library is not None and library.error:
                return (f"{library.name} could not be found. Use "
                        "⋯ ▸ Locate missing library…")
        if needle:
            return "Nothing matches the search."
        if rbd is None and self._libraries:
            library_count = sum(len(library.parts)
                                for library in self._libraries)
            return (f"No model open. {library_count} part(s) in "
                    f"{len(self._libraries)} library file(s); open or "
                    "create a model to use them.")
        if rbd is None:
            return "Open or create a model to use the library."
        if chosen == "model":
            return ("No parts saved in this model yet. Select elements and "
                    "choose Save selection…, or switch the source filter to "
                    "All sources.")
        if chosen not in (None, ""):
            library = self._library_for(str(chosen))
            if library is not None:
                return f"{library.name} has no parts."
        return ("No parts yet. Select elements on the canvas and choose "
                "Save selection… — a hierarchy brings everything inside "
                "it. Parts are saved with this model.")

    def _refresh_status(self, rbd: Any, follows: list[Any],
                        has_heads: bool, needle: str) -> None:
        missing = [library for library in self._libraries if library.error]
        library_count = sum(len(library.parts) for library in self._libraries)
        local_count = len(local_parts(rbd)) if rbd is not None else 0
        if not has_heads:
            text = self._empty_status(rbd, needle)
        else:
            pending = (sum(len(pending_updates(rbd, library))
                           for library in self._libraries)
                       if rbd is not None else 0)
            notes = []
            if rbd is None:
                notes.append("No model open; open one to use these parts")
            if follows:
                notes.append(f"{len(follows)} element(s) follow a part type")
            if pending:
                notes.append(f"{pending} change(s) to sync")
            if local_count:
                notes.append(f"{local_count} part(s) saved in this model")
            if self._libraries:
                notes.append(f"{library_count} in {len(self._libraries)} "
                             "library file(s)")
            text = "; ".join(notes)
        if missing and "Locate missing library" not in text:
            names = ", ".join(library.name for library in missing)
            action = ("Use ⋯ ▸ Locate missing library…" if rbd is not None
                      else "Open a model to reconnect it.")
            text += ("  " if text else "") + f"Not found: {names}. {action}"
        self.status.setText(text)

    def refresh(self) -> None:
        rbd = self._rbd()
        if self._sync_libraries(rbd):
            self._mark_model_dirty()
        self._sync_source_filter()
        self.tree.clear()
        follows = all_links(rbd) if rbd is not None else []
        counts: dict[str, int] = {}
        for _kind, _element, record in follows:
            counts[record.get("part", "")] = \
                counts.get(record.get("part", ""), 0) + 1
        chosen = self.source_filter.currentData()
        needle = self.search.text().strip().lower()
        heads: dict[str, QTreeWidgetItem] = {}
        for source, part in self._parts():
            if not self._matches_source(source, chosen):
                continue
            where = self._source_label(source)
            haystack = " ".join((part.id, part.name, part.category,
                                 part.source, part.kind, where)).lower()
            if needle and needle not in haystack:
                continue
            head = heads.get(part.kind)
            if head is None:
                title = dict(GROUPS).get(part.kind, part.kind.title())
                head = QTreeWidgetItem([title])
                head.setFlags(Qt.ItemFlag.ItemIsEnabled)
                font = head.font(0)
                font.setBold(True)
                head.setFont(0, font)
                heads[part.kind] = head
            head.addChild(self._part_item(source, part, counts))
        order = [kind for kind, _title in GROUPS]
        for kind in sorted(heads,
                           key=lambda k: order.index(k) if k in order else 99):
            head = heads[kind]
            head.setText(0, f"{head.text(0)} ({head.childCount()})")
            self.tree.addTopLevelItem(head)
            head.setExpanded(True)
        self._refresh_status(rbd, follows, bool(heads), needle)
        self._fit_status()
        self._sync_buttons()

    def _fit_status(self) -> None:
        """Keep the whole message: a dock's layout does not give a wrapped
        label the height its text needs, so the empty-library message was
        cut off after two lines."""
        width = self.status.width()
        self.status.setMinimumHeight(
            self.status.heightForWidth(width) if self.status.text() and width > 0 else 0)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().resizeEvent(event)
        self._fit_status()

    def _selected_part(self) -> tuple[str, Any] | None:
        item = self.tree.currentItem()
        data = item.data(0, _ROLE) if item is not None else None
        if not data:
            return None
        part = self._find(data[0], data[1])
        return (data[0], part) if part is not None else None

    def _forget_source(self) -> str | None:
        """The library the Forget action would remove.

        A selected library part names it; with no rows (empty or missing
        library) the source filter's own library selection does.
        """
        chosen = self._selected_part()
        if chosen is not None and chosen[0] != "model":
            return chosen[0]
        filtered = self.source_filter.currentData()
        if filtered not in (None, "", "model"):
            return str(filtered)
        return None

    def _sync_buttons(self) -> None:
        chosen = self._selected_part()
        self.use_button.setEnabled(chosen is not None
                                   and self._rbd() is not None)
        if chosen is None or chosen[1].kind in (ASSEMBLY, "annotation"):
            self.use_button.setText("Insert")
        else:
            self.use_button.setText("Apply to selection")
        self.save_button.setEnabled(self._rbd() is not None)
        self.forget_action.setEnabled(
            self._rbd() is not None and self._forget_source() is not None)
        self.locate_action.setEnabled(
            any(library.error for library in self._libraries)
            and self._rbd() is not None)
        self.reload_action.setEnabled(bool(self._libraries))

    def _selected(self, kind: str) -> list[int]:
        blocks, nodes, events, hiers = self._view().selected_elements()
        return {"block": blocks, "node": nodes, "event": events,
                "hierarchy": hiers}.get(kind, [])

    def _selected_annotation(self) -> tuple[int, dict[str, Any]] | None:
        view = self._view()
        chosen = [aid for aid, item in getattr(view, "_anno_items", {}).items()
                  if item.isSelected()]
        if not chosen:
            return None
        for entry in getattr(view, "annotations", []) or []:
            if int(entry.get("id", 0)) in chosen:
                return int(entry["id"]), carry(entry, self._rbd().images)
        return None

    # -- undo -----------------------------------------------------------

    def _snapshot(self) -> tuple[Any, Any]:
        rbd = self._rbd()
        return (copy.deepcopy(rbd.section("BLOCK_DATA").rows),
                copy.deepcopy(getattr(rbd, "rbds_extra", None) or {}))

    def _commit(self, before: tuple[Any, Any], text: str) -> None:
        win = self._window()
        stack = getattr(win, "_undo_stack", None)
        if stack is not None:
            stack.push(_PartSnapshotCmd(self._view(), before,
                                        self._snapshot(), text))
        elif hasattr(win, "_mark_dirty"):
            win._mark_dirty()
        explorer = getattr(win, "_explorer", None)
        if explorer is not None:
            explorer.refresh()
        self.refresh()

    def _extra_snapshot(self) -> dict[str, Any]:
        return copy.deepcopy(getattr(self._rbd(), "rbds_extra", None) or {})

    def _commit_extra(self, before: dict[str, Any], text: str) -> None:
        """Record one attachment change, so a later Undo cannot half-revert
        it by restoring an older `rbds_extra` snapshot."""
        rbd = self._rbd()
        if rbd is None:
            return
        after = copy.deepcopy(getattr(rbd, "rbds_extra", None) or {})
        stack = getattr(self._window(), "_undo_stack", None)
        if stack is None:
            self._mark_model_dirty()
            self.refresh()
        elif after != before:
            stack.push(_LibraryRefCmd(self, before, after, text))
        else:
            self.refresh()

    # -- actions --------------------------------------------------------

    def use_selected(self) -> None:
        chosen = self._selected_part()
        if chosen is None:
            self.status.setText("Choose an entry in the library first.")
            return
        self.use_part(chosen[0], chosen[1].id)

    def use_part(self, source: str, part_id: str,
                 at_model: tuple[float, float] | None = None) -> int:
        """Insert an assembly (at `at_model`, else the view centre) or apply
        a part type to the selection.  Returns how many elements changed."""
        part = self._find(source, part_id)
        rbd, view = self._rbd(), self._view()
        if part is None or rbd is None or view is None:
            if rbd is None:
                self.status.setText(
                    "Open a model first; parts stay listed so you can see "
                    "which libraries the next model can attach.")
            return 0
        if part.kind == ASSEMBLY:
            buffer, notes = adapted_buffer(rbd, part)
            buffer = renamed_buffer(rbd, buffer)
            if at_model is None:
                centre = view.mapToScene(view.viewport().rect().center())
                at_model = view.scene_to_model(centre)
            n = int(view.paste(at_model=at_model, buffer=buffer) or 0)
            self.status.setText(
                f"Inserted {part.name} ({n} element(s)); connect it in."
                + (" " + " ".join(notes) if notes else ""))
            return n
        before = self._snapshot()
        if part.kind == "annotation":
            view.add_annotation_from_part(part)
            self._commit(before, f"Add note from {part.name}")
            self.status.setText(f"Added a note from {part.name}.")
            return 1
        elements = self._selected(part.kind)
        if not elements:
            self.status.setText(
                f"Select the {part.kind}s to apply {part.name} to.")
            return 0
        for element_id in elements:
            apply_part_to_rbd(rbd, f"{part.kind}:{element_id}", part,
                              library=source if source != "model" else "")
        self._commit(before, f"Apply part type {part.name}")
        self.status.setText(f"Applied {part.name} to {len(elements)} {part.kind}(s).")
        return len(elements)

    def _destination_choices(self) -> list[tuple[str, str]]:
        """Where a new part can go, in the Save dialog's combo.

        The model is first and is the default: it is what the document's
        own save and close prompt protect. A library file is written
        immediately and shared by every model that attaches it.
        """
        from raptor.gui import i18n
        choices = [("model", "This model (saved with the model)")]
        suffix = i18n.tr("library file")
        for library in self._libraries:
            if library.error:
                continue
            choices.append((library.path, f"{library.name} ({suffix})"))
        choices.append(("__new__", "New library file…"))
        return choices

    def _unique_part_name(self, base: str, *, assembly: bool,
                          destination: Any) -> str:
        """A default name whose id is free in the chosen destination.

        Two parts with the same id replace each other, so "Pump" then
        "Pump" must become "Pump" then "Pump 2" before the user ever
        presses Save.
        """
        base = (base or "Part").strip() or "Part"
        taken: set[str] = set()
        if destination in (None, "", "model"):
            rbd = self._rbd()
            taken = set(local_parts(rbd)) if rbd is not None else set()
        elif destination != "__new__":
            library = self._library_for(str(destination))
            if library is not None:
                taken = set(library.parts)
        name = base
        number = 2
        while part_id(name, assembly=assembly) in taken:
            name = f"{base} {number}"
            number += 1
        return name

    def _confirm_model_replace(self, part: Any) -> bool:
        rbd = self._rbd()
        if rbd is None:
            return True
        existing = local_parts(rbd).get(part.id)
        if existing is None:
            return True
        from raptor.gui.ui.dialogs import question_box
        replace = question_box(
            self, "Replace part in model",
            f"This model already has a part named “{existing.name}”. "
            f"Replace it with “{part.name}”?")
        if not replace:
            self.status.setText(
                "Kept the existing part in this model; nothing was saved.")
        return replace

    def _new_library(self) -> Library | None:
        path, _ = fdg.getSaveFileName(
            self, "New part library", "", "Part library (*.rbdlib)")
        if not path:
            return None
        if not path.lower().endswith(".rbdlib"):
            path += ".rbdlib"
        resolved = Path(path).expanduser().resolve()
        if resolved.is_file():
            # Never overwrite a library with an empty one: opening an
            # existing file here is a merge, exactly like Export.
            try:
                library = read_library(resolved)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                msgbox.warning(
                    self, "Library",
                    f"{resolved.name} exists but is not a part library; "
                    f"choose another name.\n{exc}")
                return None
            return library
        # The file is written when the part is stored, so a cancelled save
        # leaves no empty library behind.
        return Library(resolved.stem, {}, path=str(resolved))

    def _attach_now(self, library: Library, *, undoable: bool = True) -> None:
        rbd = self._rbd()
        if rbd is None:
            return
        before = self._extra_snapshot()
        if not attach_library(rbd, library.path):
            return
        if undoable:
            self._commit_extra(before, f"Attach library {library.name}")
        else:
            # The caller records one command for the whole save, so the
            # new attachment and the part are a single undo step.
            self._mark_model_dirty()

    def _store_in_library(self, library: Library, part: Any) -> bool:
        """Add/replace `part` in the library file; False if not written.

        The file is re-read first: another window or person may have added
        parts to it since this dock loaded it, and writing this dock's
        stale snapshot would erase them.
        """
        target = library
        if Path(library.path).is_file():
            try:
                target = read_library(library.path)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                msgbox.warning(
                    self, "Library",
                    f"{Path(library.path).name} is not a valid part library; "
                    f"it was not overwritten.\n{exc}")
                return False
        existing = target.parts.get(part.id)
        if existing is not None:
            from raptor.gui.ui.dialogs import question_box
            if not question_box(
                    self, "Replace part in library",
                    f"{target.name} already has a part named "
                    f"“{existing.name}”. Replace it with “{part.name}”?"):
                self.status.setText(
                    f"Kept the existing part in {target.name}; nothing "
                    "was saved.")
                return False
        previous = target.parts.get(part.id)
        target.parts[part.id] = part
        try:
            write_library(target, target.path)
        except (OSError, ValueError) as exc:
            if previous is None:
                target.parts.pop(part.id, None)
            else:
                target.parts[part.id] = previous
            msgbox.warning(self, "Library",
                           f"Could not write {Path(target.path).name}:\n{exc}")
            return False
        library.parts = dict(target.parts)
        library.name = target.name
        library.error = ""
        if self._library_for(library.path) is None:
            self._libraries.append(library)
        self._attach_now(library, undoable=False)
        return True

    def _resolve_destination(self, dialog: _SaveDialog) -> tuple[bool, Library | None]:
        """(go ahead, library). `library` None means this model; False
        means the chosen destination is unavailable or was cancelled."""
        destination = str(dialog.destination.currentData() or "model")
        if destination == "model":
            return True, None
        if destination == "__new__":
            library = self._new_library()
            if library is None:
                self.status.setText(
                    "No library file chosen; nothing was saved.")
            return library is not None, library
        library = self._library_for(destination)
        if library is None or library.error:
            self.status.setText(
                f"{Path(destination).name} is not available; save to this "
                "model or a new library file instead.")
            return False, None
        return True, library

    def _save_part_type(self, rbd: Any, dialog: _SaveDialog, block_id: int,
                        name: str, library: Library | None,
                        before: tuple[Any, Any]) -> None:
        row = next(r for r in rbd.section("BLOCK_DATA").rows
                   if str(r.get("ID")) == str(block_id))
        part = part_from_element("block", row, name=name,
                                 category=dialog.category.text().strip(),
                                 source=dialog.source.text().strip(),
                                 basis=str(dialog.basis.currentData()))
        if library is not None and not self._store_in_library(library, part):
            return
        if library is None and not self._confirm_model_replace(part):
            return
        apply_part_to_rbd(rbd, f"block:{block_id}", part,
                          library=library.path if library is not None else "")
        self._commit(before, f"Save part type {part.name}")
        self._show_destination(library)
        where = f"to {library.name}" if library is not None else "in this model"
        self.status.setText(
            f"Saved part type {part.name} {where}; the block follows it."
            + (" Saved with the model." if library is None else ""))

    def _save_assembly(self, rbd: Any, view: Any, dialog: _SaveDialog,
                       name: str, library: Library | None,
                       before: tuple[Any, Any]) -> None:
        buffer = list(view.selection_buffer() or [])
        # Comments live in their own section, not in the element row, so
        # an assembly built from the rows alone lost them. Carry each
        # selected element's comment in the assembly buffer, as a plain
        # copy/paste does.
        from raptor.core.edit import paste_special
        buffer += paste_special.comment_items(rbd, buffer)
        from raptor.core import tags as tag_model
        buffer += tag_model.buffer_items(rbd, buffer)
        # and the rate links, with the rates they use (#824)
        from raptor.core import rate_links
        buffer += rate_links.buffer_items(rbd, buffer)
        try:
            part = assembly_from_buffer(buffer, name=name,
                                        category=dialog.category.text().strip())
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        if library is not None:
            attached_before = self._snapshot()
            if not self._store_in_library(library, part):
                return
            # A new library (or a new attachment) is a change to the model
            # document even though the assembly itself lives in the file.
            if self._snapshot() != attached_before:
                self._commit(before, f"Save assembly {part.name}")
            else:
                self.refresh()
            self._show_destination(library)
            self.status.setText(
                f"Saved assembly {part.name} to {library.name}: "
                f"{describe(part)}.")
            return
        if not self._confirm_model_replace(part):
            return
        add_local_part(rbd, part)
        self._commit(before, f"Save assembly {part.name}")
        self._show_destination(None)
        self.status.setText(
            f"Saved assembly {part.name} in this model: {describe(part)}. "
            "Saved with the model.")

    def save_selection(self) -> None:
        rbd, view = self._rbd(), self._view()
        if rbd is None or view is None:
            return
        blocks, nodes, events, hiers = view.selected_elements()
        note = self._selected_annotation()
        total = len(blocks) + len(nodes) + len(events) + len(hiers)
        if not total and note is None:
            self.status.setText(
                "Select elements on the canvas first (a hierarchy brings "
                "everything inside it).")
            return
        single_block = total == 1 and len(blocks) == 1 and note is None
        default = "Part"
        row: dict[str, Any] = {}
        if single_block:
            row = next((r for r in rbd.section("BLOCK_DATA").rows
                        if str(r.get("ID")) == str(blocks[0])), {})
            default = str(row.get("blockName") or default)
        elif len(hiers) == 1 and total == 1:
            row = next((r for r in rbd.section("HIERARCHY_DATA").rows
                        if str(r.get("ID")) == str(hiers[0])), {})
            default = str(row.get("hierarchyName") or default)
        base = default[:40]
        dialog = _SaveDialog(self, base, single_block,
                             self._destination_choices())
        edited = {"by_user": False}
        dialog.name.textEdited.connect(
            lambda _text: edited.__setitem__("by_user", True))

        def pick_default(*_args) -> None:
            if edited["by_user"]:
                return
            as_type = single_block and dialog.as_type.isChecked()
            dialog.name.setText(self._unique_part_name(
                base, assembly=not as_type,
                destination=dialog.destination.currentData()))
        dialog.destination.currentIndexChanged.connect(pick_default)
        dialog.as_type.toggled.connect(pick_default)
        pick_default()
        from raptor.gui import i18n
        if i18n.exec_translated(dialog) != QDialog.DialogCode.Accepted:
            return
        before = self._snapshot()
        go_ahead, library = self._resolve_destination(dialog)
        if not go_ahead:
            return
        name = dialog.name.text().strip() or default
        if dialog.as_type.isChecked() and single_block:
            self._save_part_type(rbd, dialog, blocks[0], name, library, before)
        else:
            self._save_assembly(rbd, view, dialog, name, library, before)

    def remove_selected(self) -> None:
        chosen = self._selected_part()
        if chosen is None or chosen[0] != "model":
            self.status.setText("Choose an entry stored in the model.")
            return
        from raptor.api.library.assembly import remove_local_part
        before = self._snapshot()
        remove_local_part(self._rbd(), chosen[1].id)
        self._commit(before, f"Remove {chosen[1].name} from the library")

    def sync_parts(self) -> None:
        rbd = self._rbd()
        if rbd is None or not self._libraries:
            self.status.setText("Open a library file before syncing.")
            return
        pending = []
        for library in self._libraries:
            pending.extend(pending_updates(rbd, library))
        if not pending:
            self.status.setText("Every linked element matches its part type.")
            return
        answer = QMessageBox.question(
            self, "Sync part types",
            f"{len(pending)} element(s) follow parts that have changed. "
            "Apply the changes, leaving overrides alone?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        before = self._snapshot()
        for entry in pending:
            part = self._part_for_entry(rbd, entry)
            if part is None:
                continue
            record = element_record(rbd, entry["kind"], entry["element"]) or {}
            apply_part_to_rbd(rbd, entry["element"], part,
                              overrides=list(record.get("overrides") or ()),
                              library=record.get("library", ""))
        self._commit(before, "Sync part types")
        self.status.setText(f"Applied {len(pending)} part update(s).")

    def detach_selected(self) -> None:
        rbd = self._rbd()
        if rbd is None:
            return
        before = self._snapshot()
        changed = 0
        note = self._selected_annotation()
        if note is not None and detach_element_rbd(rbd, "annotation", note[0])["detached"]:
            changed += 1
        for kind in ("block", "node", "event", "hierarchy"):
            for element_id in self._selected(kind):
                if detach_element_rbd(rbd, kind, element_id)["detached"]:
                    changed += 1
        if not changed:
            self.status.setText("The selection has no part links.")
            return
        self._commit(before, "Detach part types")
        self.status.setText(f"Detached {changed} element(s); values kept.")

    def add_library(self) -> None:
        path, _ = fdg.getOpenFileName(
            self, "Open part library", "", "Part libraries (*.rbdlib *.json)")
        if path:
            self.open_library(path)

    def open_library(self, path: str) -> Library | None:
        path = str(Path(path).expanduser().resolve())
        try:
            library = read_library(path)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            msgbox.warning(self, "Library", str(exc))
            return None
        key = self._library_key(path)
        self._libraries = [lib for lib in self._libraries
                           if self._library_key(lib.path) != key]
        self._libraries.append(library)
        attached = False
        rbd = self._rbd()
        if rbd is None:
            self._session_paths.add(key)
            self.refresh()
        else:
            before = self._extra_snapshot()
            if attach_library(rbd, path):
                attached = True
                self._commit_extra(before, f"Attach library {library.name}")
            else:
                self.refresh()
        self.status.setText(
            f"Opened {Path(path).name}: {len(library.parts)} part(s)."
            + (" Attached to this model; save the model to keep the "
               "attachment." if attached else ""))
        return library

    def reload_libraries(self) -> None:
        """Re-read every attached library file; missing ones are retried."""
        refreshed = []
        for library in self._libraries:
            try:
                refreshed.append(read_library(library.path))
            except (OSError, ValueError, TypeError, KeyError) as exc:
                replacement = Library(library.name, {}, path=library.path,
                                      error=str(exc))
                refreshed.append(replacement)
        self._libraries = refreshed
        self.refresh()
        if not any(library.error for library in self._libraries):
            self.status.setText(
                f"Reloaded {len(self._libraries)} library file(s).")
        # A missing file keeps the dock's own status: it names the
        # Locate action, which a "reloaded" message would hide.

    def forget_library(self) -> None:
        source = self._forget_source()
        if source is None:
            self.status.setText(
                "Choose a library part, or a library in the source filter, "
                "first.")
            return
        rbd = self._rbd()
        library = self._library_for(source)
        name = library.name if library is not None else Path(source).name
        key = self._library_key(source)
        self._libraries = [item for item in self._libraries
                           if self._library_key(item.path) != key]
        self._session_paths.discard(key)
        before = self._extra_snapshot()
        if rbd is not None and detach_library(
                rbd, source, model_path=self._model_path()):
            self._commit_extra(before, f"Forget library {name}")
        else:
            self.refresh()
        self.status.setText(
            f"Forgot {name}. Its parts stay in the library file; parts "
            "already applied keep their values.")

    def locate_missing(self) -> None:
        rbd = self._rbd()
        missing = [library for library in self._libraries if library.error]
        if rbd is None or not missing:
            return
        for library in missing:
            path, _ = fdg.getOpenFileName(
                self, f"Locate {library.name}", library.path,
                "Part libraries (*.rbdlib *.json)")
            if not path:
                break
            path = str(Path(path).expanduser().resolve())
            try:
                found = read_library(path)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                msgbox.warning(self, "Library", str(exc))
                continue
            before = self._extra_snapshot()
            detach_library(rbd, library.path, model_path=self._model_path())
            attach_library(rbd, path)
            self._libraries = [item for item in self._libraries
                               if item is not library]
            self._libraries.append(found)
            self._commit_extra(before, f"Locate library {found.name}")
            self.status.setText(
                f"Located {Path(path).name}: {len(found.parts)} part(s).")

    def export_library(self) -> None:
        rbd = self._rbd()
        if rbd is None:
            return
        parts = local_parts(rbd)
        if not parts:
            self.status.setText("The model holds no parts to export.")
            return
        path, _ = fdg.getSaveFileName(
            self, "Export parts to a library", "", "Part library (*.rbdlib)")
        if not path:
            return
        if not path.lower().endswith(".rbdlib"):
            path += ".rbdlib"
        path = str(Path(path).expanduser().resolve())
        try:
            library = read_library(path)
        except (OSError, ValueError, TypeError, KeyError):
            library = Library(Path(path).stem, {}, path=path)
        library.parts.update(parts)
        try:
            write_library(library, path)
        except (OSError, ValueError) as exc:
            msgbox.warning(self, "Library",
                           f"Could not write {Path(path).name}:\n{exc}")
            return
        self.open_library(path)
