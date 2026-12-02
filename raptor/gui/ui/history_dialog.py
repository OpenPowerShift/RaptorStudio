"""Version History: browse, preview, open, restore or delete snapshots.

Two stores back it. An `.rbdz` keeps its versions inside the file
(`raptor.core.fileio.rbdz_versions.ArchiveHistory`): a version may keep its
results, and the file's size and what its versions take are shown. Every
other format keeps them in the per-user history folder (`HistoryStore`).
"""
from __future__ import annotations

import html
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QHBoxLayout,
    QInputDialog, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit,
    QPushButton, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
    QVBoxLayout,
)

from raptor.gui import i18n
from raptor.api.history import store as history_store
from raptor.core.history import (
    HistoryError, HistoryStore, Snapshot, format_bytes)
from raptor.gui.ui.history_description import DescriptionPanel


_CANCELLED: Any = object()


def version_label(shot: Any) -> str:
    """A version's label, or the default name of one the program took
    ("Before restore"); "" for an unlabelled version of your own."""
    if shot.label:
        return str(shot.label)
    return i18n.tr("Before restore") if shot.reason == "before restore" \
        else ""


def version_name(shot: Any) -> str:
    """How everything names a version: ``Baseline 10 runs (2026-12-02
    14:25:42)``, or just the time when it has no label. The one time format
    (with seconds) is the one the History rows use."""
    when = shot.time_text()
    label = version_label(shot)
    return f"{label} ({when})" if label else when

#: Item data for a version row: what the delegate paints.
_ROW_ROLE = Qt.ItemDataRole.UserRole + 1


class _VersionDelegate(QStyledItemDelegate):
    """Paints a version as two lines: label and right-aligned size, then the
    date, an "auto" tag when the program took it and a paragraph mark when it
    has a description. The Current row (no row data) is the stock text row
    with a separator under it."""

    _PAD = 5

    def sizeHint(self, option: QStyleOptionViewItem, index: Any) -> QSize:  # noqa: N802
        data = index.data(_ROW_ROLE)
        if data is None:
            base = super().sizeHint(option, index)
            return QSize(base.width(), base.height() + 2 * self._PAD)
        height = option.fontMetrics.height() * 2 + 2 * self._PAD + 2
        return QSize(option.rect.width(), height)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem,
              index: Any) -> None:
        data = index.data(_ROW_ROLE)
        if data is None:
            super().paint(painter, option, index)
            painter.save()
            rule = option.palette.color(
                option.palette.ColorRole.PlaceholderText)
            rule.setAlpha(110)
            painter.setPen(QPen(rule, 1))
            y = option.rect.bottom()
            painter.drawLine(option.rect.left(), y, option.rect.right(), y)
            painter.restore()
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter,
                          widget)
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        group = opt.palette.currentColorGroup()
        strong = opt.palette.color(
            group, opt.palette.ColorRole.HighlightedText if selected
            else opt.palette.ColorRole.Text)
        muted = opt.palette.color(
            group, opt.palette.ColorRole.HighlightedText if selected
            else opt.palette.ColorRole.PlaceholderText)
        if selected:
            muted.setAlpha(190)
        self._paint_texts(painter, opt, data, strong, muted)

    def _paint_texts(self, painter: QPainter, opt: QStyleOptionViewItem,
                     data: dict[str, Any], strong: Any, muted: Any) -> None:
        painter.save()
        fm = opt.fontMetrics
        box = opt.rect.adjusted(8, self._PAD, -8, -self._PAD)
        line = fm.height()
        size_w = fm.horizontalAdvance(data["size"])
        painter.setPen(muted)
        painter.drawText(QRect(box.right() - size_w, box.top(), size_w, line),
                         int(Qt.AlignmentFlag.AlignRight
                             | Qt.AlignmentFlag.AlignVCenter), data["size"])
        right = box.right() - size_w - 8
        if data["has_description"]:
            mark_w = fm.horizontalAdvance("¶")
            painter.drawText(QRect(right - mark_w, box.top(), mark_w, line),
                             int(Qt.AlignmentFlag.AlignCenter), "¶")
            right -= mark_w + 6
        font = QFont(opt.font)
        font.setBold(bool(data["label"]))
        font.setItalic(not data["label"])
        painter.setFont(font)
        painter.setPen(strong if data["label"] else muted)
        label = data["label"] or i18n.tr("(no label)")
        painter.drawText(
            QRect(box.left(), box.top(), max(10, right - box.left()), line),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            fm.elidedText(label, Qt.TextElideMode.ElideRight,
                          max(10, right - box.left())))
        painter.setFont(opt.font)
        painter.setPen(muted)
        top2 = box.top() + line + 2
        when_w = fm.horizontalAdvance(data["when"])
        painter.drawText(QRect(box.left(), top2, when_w + 4, line),
                         int(Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignVCenter), data["when"])
        if data["auto"]:
            tag = i18n.tr("auto")
            tag_w = fm.horizontalAdvance(tag) + 10
            tag_rect = QRect(box.left() + when_w + 12, top2 + 1, tag_w,
                             line - 2)
            painter.setPen(QPen(muted, 1))
            painter.drawRoundedRect(tag_rect, 3, 3)
            painter.drawText(tag_rect, int(Qt.AlignmentFlag.AlignCenter), tag)
        painter.restore()


@dataclass
class CurrentState:
    """The working state the Current row stands for.

    `model` is the open model as Save would write it. `run_id` identifies
    the result set on screen (None: no results); versions keep the model
    only, so it is not compared. `dirty` is the window's unsaved-changes
    flag.
    """
    model: Any
    dirty: bool = False
    run_id: str | None = None


class HistoryDialog(QDialog):
    """Browse the saved versions of one model file.

    `action` is ``"open"`` (open the snapshot as an unsaved model),
    ``"restore"`` (write it over the file) or ``"delete"`` (remove it and
    stay open). The caller performs the action; the dialog only chooses.

    The first row, Current, is not a version: it is the working state (the
    open model as Save would write it), compared with the newest version.
    Save Version Now turns it into one. The dialog is modal, so the state
    cannot change under it except through that button.
    """

    def __init__(self, parent: Any, file: str | Path,
                 store: HistoryStore | None = None, *,
                 current_model: Any = None,
                 save_current: Callable[[], bool] | None = None,
                 current_state: Callable[[], CurrentState | None] | None = None,
                 start_save: bool = False,
                 save_version: Callable[[str, str, bool], str | None]
                 | None = None,
                 version_info: Callable[[], dict[str, Any]] | None = None,
                 edit_versions: Callable[..., bool] | None = None,
                 version_saved: Callable[[str], None] | None = None,
                 versions_changed: Callable[[], None] | None = None):
        super().__init__(parent)
        #: Told when a version was renamed or deleted, so the window can
        #: refresh the title.
        self._versions_changed = versions_changed
        #: Told the id of the version a Save Version here made (or named),
        #: so the window can show which version its model is based on.
        self._version_saved = version_saved
        #: The versions are inside the file (an .rbdz): they may keep
        #: results, and changing them rewrites the file.
        self._in_file = bool(getattr(store, "keeps_results", False))
        #: In-file: the window saves the file with a new version
        #: (label, description, include results) -> its id, or None.
        self._save_version = save_version
        #: In-file: what the Save Version dialog shows (runs, size, the
        #: file's results setting, unsaved changes).
        self._version_info = version_info
        #: In-file: apply a `VersionEdits` (delete a version or its
        #: results); the window decides how to write the file.
        self._edit_versions = edit_versions
        #: The error from reading the history index, shown in the dialog.
        self._index_error = ""
        self._start_save = start_save
        self._current_state_fn = current_state
        self._state: CurrentState | None = None
        self._current_matches = False
        self.file = str(file)
        self._store: Any = store or history_store()
        #: The model as it is open now (with any unsaved edits): what a
        #: version is compared with in the preview.
        self._current_model = current_model
        #: Saves unsaved edits before "Save Version Now" records the file;
        #: returns False when the user cancelled the save.
        self._save_current = save_current
        #: Loaded snapshots by id: a version is read once per dialog.
        self._loaded: dict[str, Any] = {}
        self._snapshots: list[Snapshot] = []
        self.action: str | None = None
        #: True while the model is being saved or a version copied in.
        self._working = False
        self._busy = False                      # `run_blocking`'s flag
        self._phase_bar: Any = None
        self.snapshot: Snapshot | None = None
        self.setWindowTitle(i18n.tr("Version History — {name}").format(
            name=Path(file).name))
        self.setMinimumSize(860, 520)
        self._build()
        self.reload()
        if start_save:
            # The "Save Version Now" command: go straight to the save.
            QTimer.singleShot(0, self._snapshot_now)

    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        intro = QLabel(i18n.tr(
            "Versions are snapshots you save yourself; saving the model "
            "does not add one, except an automatic Before restore version "
            "when you restore."))
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self._where = QLabel(self._where_text())
        self._where.setObjectName("SectionNote")
        self._where.setAccessibleName("Where versions are kept")
        self._where.setTextFormat(Qt.TextFormat.PlainText)
        self._where.setWordWrap(True)
        lay.addWidget(self._where)
        self._build_results_note(lay)
        self._build_body(lay)

    def _where_text(self) -> str:
        # Where they are: users took the versions to travel with the file.
        # Only an .rbdz's do; say so where it matters.
        if self._in_file:
            where = i18n.tr(
                "Versions of {name} are kept inside the file: copying or "
                "emailing it takes them along. A version keeps the model, "
                "and its results when you choose; delete a version's "
                "results to make the file smaller."
            ).format(name=Path(self.file).name)
        else:
            where = i18n.tr(
                "Versions of {name} are kept on this computer in your "
                "private RAPTOR Studio folder, tied to where the file is. "
                "They are not inside the file: copying or emailing it does "
                "not take them along, and Save As offers to bring them to "
                "the new file."
            ).format(name=Path(self.file).name)
            # Versions keep the model only; results live in the model files.
            where += " " + i18n.tr("A version keeps the model only, not its "
                                   "results.")
        return where

    def _build_results_note(self, lay: QVBoxLayout) -> None:
        # Shown once, after older versions had their results removed.
        self._results_note = QLabel(i18n.tr(
            "Saved versions no longer keep results; results are kept only "
            "in your model files."))
        self._results_note.setObjectName("HistoryResultsNote")
        self._results_note.setAccessibleName("Versions keep no results")
        self._results_note.setWordWrap(True)
        from raptor.gui.resources.design_tokens import active_colour
        self._results_note.setStyleSheet(
            f"color: {active_colour()['warn']}; font-weight: bold;")
        self._results_note.hide()
        lay.addWidget(self._results_note)

    def _build_body(self, lay: QVBoxLayout) -> None:
        body = QHBoxLayout()
        body.setSpacing(10)
        self._list = QListWidget()
        self._list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self._list.setItemDelegate(_VersionDelegate(self._list))
        self._list.setWordWrap(True)       # a long Current line wraps
        self._list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self._list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.currentRowChanged.connect(self._row_changed)
        body.addLayout(self._build_list_column(), 2)

        body.addLayout(self._build_right_column(), 3)
        lay.addLayout(body, 1)
        lay.addLayout(self._build_actions())
        # "Saving version… 45 %" appears here while a save or copy runs.
        self._progress_slot = QVBoxLayout()
        lay.addLayout(self._progress_slot)

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        self._close_box = box
        lay.addWidget(box)
        # Enter must only ever close: no action button (and not the
        # description's Edit) may be the default.
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
            button.setDefault(False)
        close = box.button(QDialogButtonBox.StandardButton.Close)
        close.setAutoDefault(True)
        close.setDefault(True)
        if not Path(self.file).is_file():
            self._snapshot_btn.setEnabled(False)
            self._snapshot_btn.setToolTip(
                "The model file is missing; there is nothing to record")

    def _build_right_column(self) -> QVBoxLayout:
        right = QVBoxLayout()
        self._details = QLabel("Select a version.")
        self._details.setWordWrap(True)
        right.addWidget(self._details)
        self._note = QLabel("")
        self._note.setWordWrap(True)
        # Exception text lands here: never interpret it as rich text.
        self._note.setTextFormat(Qt.TextFormat.PlainText)
        right.addWidget(self._note)
        # Model statistics, then this version's Markdown description, then
        # the results and the comparison with the open model.
        self._stats = QLabel("")
        self._stats.setWordWrap(True)
        self._stats.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self._stats.setAccessibleName("Model statistics")
        mono_stats = QFont("monospace")
        mono_stats.setStyleHint(QFont.StyleHint.Monospace)
        self._stats.setFont(mono_stats)
        right.addWidget(self._stats)
        self._desc = DescriptionPanel(self._save_description)
        self._desc.saved.connect(lambda _id: self._after_description_saved())
        right.addWidget(self._desc, 2)
        self._current_hint = QLabel(
            "Add a description when you save a version.")
        self._current_hint.setWordWrap(True)
        self._current_hint.setObjectName("SectionNote")
        self._current_hint.hide()
        right.addWidget(self._current_hint)
        self._preview = QPlainTextEdit()
        self._preview.setReadOnly(True)
        self._preview.setAccessibleName("What this version contains")
        mono = QFont("monospace")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self._preview.setFont(mono)
        self._preview.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.NoWrap)
        right.addWidget(self._preview, 3)
        return right

    def _build_list_column(self) -> QVBoxLayout:
        left = QVBoxLayout()
        left.addWidget(self._list, 1)
        self._empty_hint = QLabel(self._list.viewport())
        self._empty_hint.setWordWrap(True)
        self._empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_hint.setObjectName("SectionNote")
        self._empty_hint.setText(i18n.tr(
            "No versions yet. Save Version Now keeps the current state."))
        self._empty_hint.hide()
        self._list.viewport().installEventFilter(self)
        self._total = QLabel("")
        self._total.setWordWrap(True)
        self._total.setAccessibleName("History size")
        left.addWidget(self._total)
        self._warning = QLabel("")
        self._warning.setWordWrap(True)
        self._warning.setAccessibleName("History size warning")
        self._warning.hide()
        left.addWidget(self._warning)
        return left

    def _build_actions(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self._open_btn = QPushButton(i18n.tr("Open as Copy"))
        self._open_btn.setToolTip(i18n.tr(
            "Open this version in a new window as an unsaved model") + (
            " (" + i18n.tr("with its results, if it kept them") + ")"
            if self._in_file else ""))
        self._open_btn.clicked.connect(self._open)
        self._restore_btn = QPushButton(i18n.tr("Restore…"))
        self._restore_btn.setToolTip(
            "Write this version over the model file (asks first)")
        self._restore_btn.clicked.connect(self._restore)
        self._label_btn = QPushButton(i18n.tr("Label…"))
        self._label_btn.setToolTip("Name this version to find it again")
        self._label_btn.clicked.connect(self._label_selected)
        self._snapshot_btn = QPushButton(i18n.tr("Save Version Now…"))
        self._snapshot_btn.setToolTip(
            "Save the current state as a version (saves unsaved edits first)")
        self._snapshot_btn.clicked.connect(self._snapshot_now)
        self._delete_btn = QPushButton(i18n.tr("Delete Version…"))
        self._delete_btn.clicked.connect(self._delete)
        self._delete_results_btn = QPushButton(
            i18n.tr("Delete Version's Results…"))
        self._delete_results_btn.setToolTip(i18n.tr(
            "Remove this version's results from the file; its model stays"))
        self._delete_results_btn.clicked.connect(self._delete_results)
        self._delete_results_btn.setVisible(self._in_file)
        if self._in_file:
            self._snapshot_btn.setToolTip(i18n.tr(
                "Save the file and keep this state as a version inside it"))
        row.addWidget(self._open_btn)
        row.addWidget(self._restore_btn)
        row.addWidget(self._label_btn)
        row.addStretch(1)
        row.addWidget(self._snapshot_btn)
        row.addWidget(self._delete_results_btn)
        row.addWidget(self._delete_btn)
        for button in (self._open_btn, self._restore_btn, self._label_btn,
                       self._delete_btn, self._delete_results_btn):
            button.setEnabled(False)
        return row

    def eventFilter(self, obj: Any, event: Any) -> bool:  # noqa: N802
        if obj is self._list.viewport() and event.type() == QEvent.Type.Resize:
            self._place_empty_hint()
        return super().eventFilter(obj, event)

    def _place_empty_hint(self) -> None:
        """Centre the "no versions yet" hint in the space under Current."""
        show = not self._snapshots and not self._index_error
        self._empty_hint.setVisible(show)
        if not show or self._list.count() == 0:
            return
        view = self._list.viewport()
        top = self._list.visualItemRect(self._list.item(0)).bottom() + 12
        self._empty_hint.setGeometry(
            16, top, max(40, view.width() - 32), max(40, view.height() - top))

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        self._place_empty_hint()

    def reload(self) -> None:
        selected = self._selected_id()
        self._index_error = ""
        try:
            self._snapshots = self._store.snapshots(self.file)
            if self._store.results_note_pending(self.file):
                self._results_note.show()
                self._store.clear_results_note(self.file)
        except HistoryError as exc:
            self._snapshots = []
            self._index_error = str(exc)
        self._refresh_state()
        self._list.blockSignals(True)
        self._list.clear()
        bold = QFont(self._list.font())
        bold.setBold(True)
        head = QListWidgetItem(self._current_text())
        head.setData(Qt.ItemDataRole.UserRole, None)
        head.setFont(bold)
        self._list.addItem(head)
        for shot in self._snapshots:
            when = shot.time_text()
            size = self._size_text(shot)
            label = version_label(shot)
            item = QListWidgetItem(
                f"{label or i18n.tr('(no label)')} · {when} · {size}")
            item.setData(Qt.ItemDataRole.UserRole, shot.id)
            item.setData(_ROW_ROLE, {
                "label": label, "when": when, "size": size,
                "auto": shot.is_automatic(),
                "has_description": bool(shot.description)})
            tip = f"{shot.time_text()} · {size} · {shot.sha256[:16]}"
            if shot.description:
                first = next((ln.strip() for ln in
                              shot.description.splitlines() if ln.strip()), "")
                tip += ("\n¶ " + i18n.tr("Has a description") + ": "
                        + first[:120])
            item.setToolTip(tip)
            self._list.addItem(item)
        self._show_usage()
        row = next((i + 1 for i, s in enumerate(self._snapshots)
                    if s.id == selected), 0)
        # One selection, one refresh: the comparison with the newest
        # version is not cheap, so it must not run for each signal.
        self._list.setCurrentRow(row)
        self._list.blockSignals(False)
        self._place_empty_hint()
        self._show_selected(row)

    def _size_text(self, shot: Snapshot) -> str:
        """A row's size: in the file, whether the version keeps results."""
        if not self._in_file:
            return shot.size_text()
        if getattr(shot, "has_results", False):
            return i18n.tr("with results ({size})").format(
                size=format_bytes(int(getattr(shot, "results_stored_bytes",
                                              0))))
        return i18n.tr("model only")

    def _show_usage(self) -> None:
        if self._in_file:
            self._show_file_usage()
            return
        try:
            total = self._store.usage(self.file)
        except HistoryError:
            total = 0
        count = len(self._snapshots)
        text = (i18n.tr("History size: %1 for %2 version. Identical files "
                        "are stored once.") if count == 1 else
                i18n.tr("History size: %1 for %2 versions. Identical files "
                        "are stored once."))
        self._total.setText(text.replace("%1", format_bytes(total))
                            .replace("%2", str(count)))
        over = total > self._store.max_bytes
        self._warning.setVisible(over)
        if over:
            self._warning.setText(
                i18n.tr("This history is over %1. Versions you save are "
                        "never deleted automatically; remove ones you no "
                        "longer need with Delete version.")
                .replace("%1", format_bytes(self._store.max_bytes)))
            from raptor.gui.resources.design_tokens import active_colour
            self._warning.setStyleSheet(
                f"color: {active_colour()['warn']}; font-weight: bold;")

    def _show_file_usage(self) -> None:
        """An .rbdz: the file's size and what its versions take of it."""
        from raptor.core.fileio.rbdz_versions import usage
        use = usage(self.file)
        if not self._snapshots:
            self._total.setText(i18n.tr(
                "File size: {total}. No saved versions.").format(
                    total=format_bytes(use.file_bytes)))
            self._warning.setVisible(False)
            return
        self._total.setText(i18n.tr(
            "File size: {total}. Versions: {versions} ({n}), of which "
            "results: {results}.").format(
                total=format_bytes(use.file_bytes),
                versions=format_bytes(use.versions_bytes),
                n=len(self._snapshots),
                results=format_bytes(use.version_results_bytes)))
        self._warning.setVisible(False)

    # -- the Current row -----------------------------------------------
    def _refresh_state(self) -> None:
        """Re-read the working state and compare it with the newest version."""
        state: CurrentState | None = None
        try:
            if self._current_state_fn is not None:
                state = self._current_state_fn()
            elif self._current_model is not None:
                state = CurrentState(self._current_model)
            elif Path(self.file).is_file():
                from raptor.core.fileio.model_file import load_model_file
                state = CurrentState(load_model_file(self.file))
        except Exception:  # noqa: BLE001 - the row then says it cannot compare
            state = None
        self._state = state
        self._current_matches = (state is not None and bool(self._snapshots)
                                 and self._matches(self._snapshots[0], state))

    def _matches(self, newest: Snapshot, state: CurrentState) -> bool:
        """True when Save would write what the newest version holds.

        Both sides go through the one writer, so formatting never counts as
        a difference but layout does; the zoom and pan the canvas happens to
        have are not part of the model and are ignored. Results are not part
        of a version (versions keep the model only), so they never count.
        """
        try:
            mine = _comparable(state.model)
            theirs = _comparable(self._load_snapshot(newest))
        except Exception:  # noqa: BLE001
            return False
        return mine == theirs

    def _current_text(self) -> str:
        if self._index_error:
            text = i18n.tr("Current — the version list could not be read")
        elif self._current_matches:
            text = i18n.tr("Current — same as %1").replace(
                "%1", version_name(self._snapshots[0]))
        elif not self._snapshots:
            text = i18n.tr("Current — no versions yet. Use Save Version Now "
                           "to keep this state.")
        else:
            text = i18n.tr("Current — not saved as a version")
        if self._state is not None and self._state.dirty:
            text += " · " + i18n.tr("unsaved changes")
        return text

    def _show_current(self) -> None:
        self._details.setText(f"<b>{html.escape(self._current_text())}</b>")
        self._desc.hide()
        self._current_hint.show()
        self._desc.show_version(None, "")
        state = self._state
        if state is None:
            self._stats.clear()
            self._preview.setPlainText(i18n.tr(
                "The open model could not be read for comparison."))
            return
        self._stats.setText(_contents_line(state.model))
        if self._index_error:
            self._preview.setPlainText(self._index_error)
            return
        if not self._snapshots:
            self._preview.setPlainText(i18n.tr(
                "No version to compare with yet. Save Version Now makes "
                "this the first one."))
            return
        newest = self._snapshots[0]
        lines: list[str] = []
        try:
            from raptor.api.model_diff import diff_models
            diff = diff_models(self._load_snapshot(newest), state.model)
        except Exception as exc:  # noqa: BLE001 - the comparison is an extra
            self._preview.setPlainText(
                i18n.tr("Could not compare with the newest version:")
                + f" {exc}")
            return
        if diff.get("identical"):
            lines.append(i18n.tr(
                "The model content is the same as the newest version "
                "(layout aside)."))
            if not self._current_matches:
                lines.append(i18n.tr("Only the layout differs."))
        else:
            lines.append(i18n.tr("Changes from the newest version to the "
                                 "current model (%1):").replace(
                "%1", _connectivity_text(diff["summary"]["connectivity"])))
            lines += _diff_lines(diff)
        self._preview.setPlainText("\n".join(lines).strip("\n"))

    def current_id(self) -> str | None:
        """The version the Current row matches, if it matches one."""
        return self._snapshots[0].id if self._current_matches else None

    def _selected_id(self) -> str | None:
        item = self._list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _confirm_save_description(self) -> bool:
        """Ask what to do with an unsaved description edit: True saves it,
        False discards it. A separate method so tests can replace it."""
        from raptor.gui.ui.dialogs import question_box
        return question_box(
            self, i18n.tr("Unsaved Description"),
            i18n.tr("The description of this version has unsaved changes."
                    "\n\nSave them?"), yes_text=i18n.tr("Save description"),
            no_text=i18n.tr("Discard changes"), default_yes=True)

    def _save_description(self, snapshot_id: str, text: str) -> bool:
        ok = self._store.set_description(self.file, snapshot_id, text)
        if not ok:
            self._note.setText(i18n.tr("That version no longer exists; the "
                                      "description was not saved."))
        return ok

    def _after_description_saved(self) -> None:
        self._note.setText(i18n.tr("Description saved."))
        self.reload()

    def _settle_description(self, next_id: str | None) -> None:
        """Before another version is shown, save or drop a pending edit."""
        desc = self._desc
        if not desc.editing or desc.snapshot_id == next_id:
            return
        if desc.is_dirty() and self._confirm_save_description():
            desc.save()

    def done(self, result: int) -> None:
        if self._working:
            # A save or a copy into History is running: closing now would
            # abandon it half done. The dialog closes once it has finished.
            self._note.setText(
                i18n.tr("Saving — the dialog can be closed when it finishes."))
            return
        self._settle_description(None)
        super().done(result)

    def _row_changed(self, row: int) -> None:
        """The user chose another row: the note about the last action
        (saved, deleted, ...) is about the old one, so it goes."""
        self._note.setText("")
        self._show_selected(row)

    def _show_selected(self, row: int) -> None:
        is_current = row == 0
        index = row - 1
        exists = 0 <= index < len(self._snapshots)
        self._settle_description(
            self._snapshots[index].id if exists else None)
        for button in (self._open_btn, self._restore_btn, self._label_btn,
                       self._delete_btn):
            button.setEnabled(exists)
        self._delete_results_btn.setEnabled(
            exists and bool(getattr(self._snapshots[index], "has_results",
                                    False)))
        self._gate_restore(self._snapshots[index] if exists else None)
        self._current_hint.setVisible(is_current)
        self._desc.setVisible(not is_current)
        if is_current:
            self._show_current()
            return
        if not exists:
            self._details.setText(i18n.tr("Select a version."))
            self._preview.clear()
            self._stats.clear()
            self._desc.show_version(None, "")
            return
        shot = self._snapshots[index]
        auto = f" · {html.escape(i18n.tr('auto'))}" if shot.is_automatic() \
            else ""
        shown_label = version_label(shot)
        self._details.setText(
            (f"<b>{html.escape(shown_label)}</b><br>" if shown_label
             else "")
            + f"{shot.time_text()} · {html.escape(self._size_text(shot))}"
            f"{auto}")
        stats, rest = self._describe_parts(shot)
        self._stats.setText(stats)
        self._preview.setPlainText(rest)
        if self._desc.snapshot_id == shot.id:
            self._desc.update_text(shot.description)
        else:
            self._desc.show_version(shot.id, shot.description)

    def _gate_restore(self, shot: Snapshot | None) -> None:
        """Restore writes the version's bytes over the file, so a version in
        another format (an .rbds under an .rbdz's history) is refused."""
        other = (shot is not None and not self._in_file
                 and shot.path.suffix.lower()
                 != Path(self.file).suffix.lower())
        if other:
            assert shot is not None
            self._restore_btn.setEnabled(False)
            self._restore_btn.setToolTip(i18n.tr(
                "This version was saved as a {ext} file; use Open as copy, "
                "then Save As.").format(ext=shot.path.suffix.lower()))
        elif self._in_file:
            self._restore_btn.setToolTip(i18n.tr(
                "Load this version, and its results if it kept them, into "
                "the window; Save writes it to the file (asks first)"))
        else:
            self._restore_btn.setToolTip(i18n.tr(
                "Write this version over the model file (asks first)"))

    def _load_snapshot(self, shot: Snapshot) -> Any:
        """The snapshot as a model, read once; raises on a damaged file."""
        if shot.id not in self._loaded:
            from raptor.core.fileio.model_file import load_model_file
            self._loaded[shot.id] = load_model_file(str(shot.path))
        return self._loaded[shot.id]

    def _describe(self, shot: Snapshot) -> str:
        stats, rest = self._describe_parts(shot)
        return stats + ("\n" + rest if rest else "")

    def _describe_parts(self, shot: Snapshot) -> tuple[str, str]:
        """(statistics line, results and comparison) for one version.

        What a version holds and how it differs from the open model.

        Never the raw file: an `.rbdz` is a zip, and its bytes decoded as
        text were shown as noise (and made Qt search every installed font
        for Syriac, Thaana and N'Ko glyphs).
        """
        try:
            model = self._load_snapshot(shot)
        except Exception as exc:  # noqa: BLE001 - a damaged snapshot is shown, not raised
            return "", (i18n.tr("This version could not be read as a model:")
                    + f" {exc}\n\n"
                    + i18n.tr("It is kept unchanged; Open as copy or "
                              "Restore will report the same problem."))
        stats = _contents_line(model)
        lines: list[str] = []
        current = (self._state.model if self._state is not None
                   else self._current_model)
        if current is None:
            return stats, "\n".join(lines)
        try:
            from raptor.api.model_diff import diff_models
            diff = diff_models(model, current)
        except Exception as exc:  # noqa: BLE001 - the comparison is an extra
            lines += ["", i18n.tr("Could not compare with the open model:")
                  + f" {exc}"]
            return stats, "\n".join(lines)
        if lines:
            lines.append("")
        if diff.get("identical"):
            lines.append(i18n.tr("Same as the model that is open now "
                                 "(layout aside)."))
        else:
            lines.append(i18n.tr("Changes from this version to the model "
                                 "open now (%1):").replace(
                "%1", _connectivity_text(diff["summary"]["connectivity"])))
            lines += _diff_lines(diff)
        return stats, "\n".join(lines).strip("\n")

    # -- progress host (see `save_progress.run_blocking`) -----------------
    def add_progress_widget(self, widget: Any) -> None:
        self._progress_slot.addWidget(widget)

    def remove_progress_widget(self, widget: Any) -> None:
        self._progress_slot.removeWidget(widget)

    def show_hint(self, text: str) -> None:
        self._note.setText(text)

    def _set_working(self, working: bool) -> None:
        """Lock the buttons while a save/copy runs; restore them after."""
        self._working = working
        for button in (self._snapshot_btn, self._open_btn, self._restore_btn,
                       self._label_btn, self._delete_btn,
                       self._delete_results_btn):
            button.setEnabled(False)
        self._list.setEnabled(not working)
        self._close_box.setEnabled(not working)
        if not working:
            self._snapshot_btn.setEnabled(Path(self.file).is_file())
            self._show_selected(self._list.currentRow())

    def _save_with_progress(self) -> bool:
        """Run the host's save of unsaved edits, mirroring its progress in
        this dialog (the save itself runs on a worker; see `save_progress`)."""
        from PySide6.QtCore import QTimer
        from raptor.gui.ui.save_progress import SHOW_AFTER_MS, SaveProgressBar
        from raptor.gui.ui.save_progress import save_progress_sinks
        host = self.parent()
        sinks = save_progress_sinks(host) if host is not None else None
        latest: list[Any] = [0, None]

        def sink(done: int, total: int | None) -> None:
            latest[:] = [done, total]
            if self._phase_bar is not None:
                self._phase_bar.update_progress(done, total)

        def show() -> None:
            bar = SaveProgressBar(Path(self.file).name, self)
            bar.update_progress(*latest)
            self._progress_slot.addWidget(bar)
            self._phase_bar = bar

        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(show)
        if sinks is not None:
            sinks.append(sink)
        timer.start(SHOW_AFTER_MS)
        try:
            return bool(self._save_current())  # type: ignore[misc]
        finally:
            timer.stop()
            if sinks is not None and sink in sinks:
                sinks.remove(sink)
            if self._phase_bar is not None:
                self._progress_slot.removeWidget(self._phase_bar)
                self._phase_bar.deleteLater()
                self._phase_bar = None

    def _ask_rbds_label(self) -> tuple[str, bool] | None:
        """The label for a version of an .rbds, and whether results are on
        screen (they stay out of it); None when cancelled. With results on
        screen the Save Version dialog says up front that a version keeps
        the model only."""
        info = self._version_info() if self._version_info is not None else {}
        from raptor.gui.ui import save_version_dialog
        choice = save_version_dialog.ask_save_version(
            self, file_name=Path(self.file).name, runs=0,
            dirty=bool(info.get("dirty")), model_only=True)
        if choice is None:
            return None
        return choice.label, int(info.get("runs") or 0) > 0

    def _note_snapshot(self, shot: Any, newest: list[Snapshot],
                       results_on_screen: bool) -> Any:
        """Say in the note what a Save Version of an .rbds did; the version
        concerned (the newest one when the model had not changed)."""
        if shot is None:
            shot = newest[0] if newest else None
            when = shot.time_text() if shot is not None else ""
            self._note.setText(
                i18n.tr("The model has not changed since the version "
                        "saved %1; that version is selected. Type a label "
                        "to name it.").replace("%1", when) if when else
                i18n.tr("The model has not changed; no version was added."))
        elif newest and newest[0].id == shot.id:
            self._note.setText(
                i18n.tr("Named the newest version saved %1.").replace(
                    "%1", shot.time_text()))
        elif newest and newest[0].sha256 == shot.sha256:
            self._note.setText(
                i18n.tr("Added a version (%1); the model has not changed, "
                        "so the earlier one saved %2 keeps its label.")
                .replace("%1", shot.size_text())
                .replace("%2", newest[0].time_text()))
        else:
            self._note.setText(
                (i18n.tr("Saved %1 (%2, model only).") if results_on_screen
                 else i18n.tr("Saved %1 (%2).")
                 ).replace("%1", shot.time_text())
                .replace("%2", shot.size_text()))
        return shot

    def _snapshot_now(self) -> None:
        """Turn the Current state into a version, with an optional label.

        Unsaved edits are saved first (a save writes the file and records
        nothing), then the file is checkpointed. When the newest version
        has the same bytes and no name yet, the label names it; otherwise a
        new entry is added (sharing the stored bytes).
        """
        if self._in_file:
            self._snapshot_in_file()
            return
        asked = self._ask_rbds_label()
        if asked is None:
            return
        label, results_on_screen = asked
        self._set_working(True)
        try:
            shot, newest = self._save_and_record(label)
        except Exception as exc:  # noqa: BLE001 - say so in the dialog
            self._set_working(False)
            self._note.setText(
                i18n.tr("Could not save the version: %1").replace(
                    "%1", str(exc)))
            return
        self._set_working(False)
        if shot is _CANCELLED:
            self._note.setText(
                i18n.tr("Saving was cancelled; no version recorded."))
            return
        shot = self._note_snapshot(shot, newest, results_on_screen)
        if shot is not None and self._version_saved is not None:
            self._version_saved(shot.id)
        note = self._note.text()
        self.reload()
        row = next((i + 1 for i, s in enumerate(self._snapshots)
                    if shot is not None and s.id == shot.id), -1)
        if row >= 0:
            self._list.setCurrentRow(row)
            self._note.setText(note)      # about this save, not the old row
            # Offer the description right away: the person who just
            # recorded a version usually has a reason to note why.
            if shot is not None and not shot.description:
                self._desc.begin_edit()

    def _save_and_record(self, label: str) -> tuple[Any, list[Snapshot]]:
        """Save unsaved edits, then copy the file into History (both off the
        GUI thread, with progress shown here)."""
        from raptor.gui.ui.save_progress import run_blocking
        if self._save_current is not None and not self._save_with_progress():
            return _CANCELLED, []
        newest = self._store.snapshots(self.file)[:1]
        shot = run_blocking(
            self, self,
            lambda progress: self._store.record(
                self.file, reason="manual", label=label, progress=progress),
            kind="version", flag="_busy")
        return shot, newest

    def _snapshot_in_file(self) -> None:
        """An .rbdz: label, description and results in one dialog, then the
        window saves the file with the version inside it."""
        if self._save_version is None:
            return
        from raptor.gui.ui import save_version_dialog
        info = self._version_info() if self._version_info is not None else {}
        choice = save_version_dialog.ask_save_version(
            self, file_name=Path(self.file).name,
            runs=int(info.get("runs") or 0),
            size_text=str(info.get("size_text") or ""),
            default_include=bool(info.get("default_include")),
            dirty=bool(info.get("dirty")),
            results_stale=bool(info.get("results_stale")))
        if choice is None:
            return
        self._set_working(True)
        try:
            new_id = self._save_version(choice.label, choice.description,
                                        choice.include_results)
        except Exception as exc:  # noqa: BLE001 - say so in the dialog
            self._set_working(False)
            self._note.setText(i18n.tr("Could not save the version: %1")
                               .replace("%1", str(exc)))
            return
        self._set_working(False)
        if not new_id:
            self._note.setText(i18n.tr(
                "Saving was cancelled; no version recorded."))
            return
        self.reload()
        row = next((i + 1 for i, s in enumerate(self._snapshots)
                    if s.id == new_id), -1)
        if row >= 0:
            self._list.setCurrentRow(row)
            shot = self._snapshots[row - 1]
            if getattr(shot, "has_results", False):
                self._note.setText(
                    i18n.tr("Saved {when} — with results, {size}.").format(
                        when=shot.time_text(), size=format_bytes(int(getattr(
                            shot, "results_stored_bytes", 0)))))
            else:
                self._note.setText(i18n.tr(
                    "Saved {when} — model only.").format(
                        when=shot.time_text()))

    def _label_selected(self) -> None:
        shot = self._selected_snapshot()
        if shot is None:
            return
        label, ok = QInputDialog.getText(
            self, i18n.tr("Label Version"),
            i18n.tr("Label (leave empty to clear):"),
            text=shot.label)
        if not ok:
            return
        if self._store.set_label(self.file, shot.id, label):
            self._note.setText(i18n.tr("Label updated."))
            self.reload()
            if self._versions_changed is not None:
                self._versions_changed()

    def _open(self) -> None:
        shot = self._selected_snapshot()
        if shot is not None:
            self.action, self.snapshot = "open", shot
            self.accept()

    def _restore(self) -> None:
        shot = self._selected_snapshot()
        if shot is not None and (self._in_file or shot.path.suffix.lower()
                                 == Path(self.file).suffix.lower()):
            self.action, self.snapshot = "restore", shot
            self.accept()

    def _delete(self) -> None:
        shot = self._selected_snapshot()
        if shot is None:
            return
        if self._in_file:
            self._delete_in_file(shot, results_only=False)
            return
        from raptor.gui.ui.dialogs import question_box
        if not question_box(
                self, i18n.tr("Delete Version"),
                i18n.tr("Delete the version %1?\n\nThe model file is "
                        "not changed.").replace("%1", version_name(shot)),
                yes_text=i18n.tr("Delete Version"),
                no_text=i18n.tr("Cancel")):
            return
        self._store.discard(self.file, shot.id)
        self.reload()
        if self._versions_changed is not None:
            self._versions_changed()

    def _delete_results(self) -> None:
        shot = self._selected_snapshot()
        if shot is not None and self._in_file and \
                getattr(shot, "has_results", False):
            self._delete_in_file(shot, results_only=True)

    def _delete_in_file(self, shot: Snapshot, *, results_only: bool) -> None:
        """Delete a version kept in the file, or only its results: asks,
        then the window rewrites the file (see `edit_versions`)."""
        from raptor.core.fileio.rbdz_versions import VersionEdits
        from raptor.gui.ui.dialogs import question_box
        name = version_name(shot)
        size = format_bytes(int(getattr(shot, "results_stored_bytes", 0)
                                if results_only else shot.bytes))
        info = self._version_info() if self._version_info is not None else {}
        dirty = bool(info.get("dirty"))
        if results_only:
            title = i18n.tr("Delete Version's Results")
            text = i18n.tr(
                "Delete the results kept with the version {name}? The "
                "version keeps its model. {name_file} gets about {size} "
                "smaller.")
            yes = i18n.tr("Delete results")
            edits = VersionEdits(drop_results={shot.id})
        else:
            title = i18n.tr("Delete Version")
            text = i18n.tr(
                "Delete the version {name} from {name_file}? Its model "
                "and any results kept with it are removed; the file gets "
                "about {size} smaller.")
            yes = i18n.tr("Delete Version")
            edits = VersionEdits(delete={shot.id})
        text = text.format(name=name, name_file=Path(self.file).name,
                           size=size)
        if dirty:
            # One question, not two: deleting writes the file, with the
            # edits.
            text += "\n\n" + i18n.tr(
                "{name_file} has unsaved changes. Deleting saves the "
                "file, including your unsaved changes.").format(
                    name_file=Path(self.file).name)
            yes = i18n.tr("Save and delete")
        if not question_box(self, title, text, yes_text=yes,
                            no_text=i18n.tr("Cancel")):
            return
        try:
            if self._edit_versions is not None:
                done = self._edit_versions(edits, title, True)
            else:
                done = bool(self._store._apply(self.file, edits))
        except Exception as exc:  # noqa: BLE001 - say so in the dialog
            self._note.setText(i18n.tr("Could not change the versions: %1")
                               .replace("%1", str(exc)))
            return
        if done:
            self._note.setText(i18n.tr("Results deleted.") if results_only
                               else i18n.tr("Version deleted."))
        self.reload()
        if done and self._versions_changed is not None:
            self._versions_changed()

    def _selected_snapshot(self) -> Snapshot | None:
        row = self._list.currentRow() - 1        # row 0 is Current
        return self._snapshots[row] if 0 <= row < len(self._snapshots) else None


def _contents_line(model: Any) -> str:
    """`13 blocks · 15 nodes · 0 events · 3 hierarchies` for one model."""
    sections = getattr(model, "sections", None) or {}

    def count(name: str) -> int:
        section = sections.get(name)
        return len(section.rows) if section is not None else 0

    # Each word is a literal tr() call so the catalogue scan finds it.
    parts = ((count("BLOCK_DATA"),
              i18n.tr("block"), i18n.tr("blocks")),
             (count("NODE_DATA"),
              i18n.tr("node"), i18n.tr("nodes")),
             (count("EVENT_DATA"),
              i18n.tr("event"), i18n.tr("events")),
             (count("HIERARCHY_DATA"),
              i18n.tr("hierarchy"), i18n.tr("hierarchies")))
    text = " · ".join(f"{n:,} {one if n == 1 else many}"
                      for n, one, many in parts)
    return f"{i18n.tr('Model:')} {text}"


def _comparable(model: Any) -> dict[str, Any]:
    """The model as Save would write it, minus what is not model content."""
    import json
    from raptor.core.fileio.rbds import render_for_save
    doc = json.loads(render_for_save(model))
    for key in ("view", "view_transform", "meta"):
        doc.pop(key, None)
    return doc


def _connectivity_text(text: Any) -> str:
    return (i18n.tr("same wiring") if str(text) == "same wiring"
            else str(text))


def _diff_title(group: str) -> str:
    """The comparison's group heading in the GUI language (literal tr()
    calls, so the catalogue scan sees each one)."""
    titles = {
        "elements": i18n.tr("Elements"), "links": i18n.tr("Connections"),
        "structure": i18n.tr("Structure"),
        "system": i18n.tr("System settings"), "rates": i18n.tr("Rates"),
        "spare_pools": i18n.tr("Spare pools"),
        "resources": i18n.tr("Resources"), "triggers": i18n.tr("Triggers"),
        "phases": i18n.tr("Phases"), "project": i18n.tr("Project")}
    return titles.get(group, group)


def _diff_word(text: str) -> str:
    """The markers the comparison puts in a cell, in the GUI language."""
    words = {"(added)": i18n.tr("(added)"), "(removed)": i18n.tr("(removed)"),
             "(renamed)": i18n.tr("(renamed)"),
             "present": i18n.tr("present")}
    return words.get(text, text)


def _diff_lines(diff: dict[str, Any]) -> list[str]:
    """One aligned table per changed group, headed in plain words."""
    from raptor.api.model_diff import GROUPS, flatten
    from raptor.cli.cmd_tools import _table_text
    rows = flatten(diff)
    out: list[str] = []
    for group in GROUPS:
        mine = [r for r in rows if r["group"] == group]
        if not mine:
            continue
        body = [[f"{r['kind']} {r['path']}".strip(), _diff_word(r["field"]),
                 _diff_word(r["a"]) if r["a"] else "—",
                 _diff_word(r["b"]) if r["b"] else "—"] for r in mine]
        out += ["", f"{_diff_title(group)}:",
                _table_text([i18n.tr("Element"), i18n.tr("Field"), i18n.tr("This version"),
                             i18n.tr("Open now")],
                            body)]
    return out
