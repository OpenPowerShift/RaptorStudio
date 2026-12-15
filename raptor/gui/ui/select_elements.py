"""Select model elements by kind, tag and wildcard name.

The Model Explorer lists the whole model; this dialog narrows it to a
set the user can act on. It does not edit anything: the Explorer selects
the matching rows and emits their refs, and the existing Inspector,
Mass Edit, Tags and locate paths work from that selection.

The dialog shows the matches as a checklist. A count alone ("53 matching
elements") told the user nothing about *which* elements the filters had
chosen, so changing Kind or the level looked like it did nothing. The
list updates as the filters change, and only ticked rows are selected.
"""
from __future__ import annotations

import fnmatch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout,
)

from raptor.gui import i18n
from raptor.gui.resources.design_tokens import SPACING

#: (value, label) in the kind selector.
KINDS = (
    ("", "All elements"),
    ("block", "Blocks"),
    ("node", "Nodes"),
    ("event", "Events"),
    ("hier", "Hierarchies"),
)

#: Singular noun per element kind, for the list's Kind column.
_KIND_LABELS = {"block": "Block", "node": "Node", "event": "Event",
                "hier": "Hierarchy"}


def wildcard_match(name: str, pattern: str) -> bool:
    """Case-insensitive `*` / `?` match; an empty pattern matches all."""
    pattern = (pattern or "").strip()
    if not pattern:
        return True
    return fnmatch.fnmatchcase(str(name).casefold(), pattern.casefold())


class SelectElementsDialog(QDialog):
    """Kind + tag + wildcard name, with a live, tickable match list."""

    def __init__(self, parent, elements: list[dict], tags: list[str],  # noqa: PLR0915
                 current_level: int = 0):
        super().__init__(parent)
        self._elements = list(elements)
        #: Refs the user has ticked. Newly matching rows start ticked, so
        #: the dialog's default is still "select every match"; narrowing
        #: and widening the filters keeps the user's explicit choices.
        self._checked: set[str] = set()
        self._seen: set[str] = set()
        #: filter result reused by selected()/checkbox clicks until a
        #: filter actually changes; 10k-element models are why.
        self._matches_cache: list[dict] | None = None
        self._pattern_timer = QTimer(self)
        self._pattern_timer.setSingleShot(True)
        self._pattern_timer.setInterval(150)
        self._pattern_timer.timeout.connect(self._refresh_list)
        self.setWindowTitle("Select Elements")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setSpacing(SPACING["md"])
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"],
                                  SPACING["lg"], SPACING["lg"])
        intro = QLabel(
            "Select elements by kind, tag and name. Use * for any text and "
            "? for one character. Ticked rows are selected in the Model "
            "Explorer, ready to inspect, mass-edit, tag or locate.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        form.setHorizontalSpacing(SPACING["md"])
        form.setVerticalSpacing(SPACING["sm"])
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.kind = QComboBox()
        for value, label in KINDS:
            self.kind.addItem(label, value)
        self.kind.setMinimumWidth(220)
        self.tag = QComboBox()
        self.tag.addItem("Any tag", "")
        for tag in tags:
            self.tag.addItem(tag, tag)
        self.tag.setMinimumWidth(220)
        self.pattern = QLineEdit()
        self.pattern.setPlaceholderText("Pump*")
        self.pattern.setMinimumWidth(300)
        self.pattern.setToolTip(
            "* matches any text, ? matches one character; leave empty for "
            "every name.")
        self.within = QCheckBox("Only the level shown on the canvas")
        form.addRow("Kind:", self.kind)
        form.addRow("Tag:", self.tag)
        form.addRow("Name pattern:", self.pattern)
        form.addRow("", self.within)
        layout.addLayout(form)

        self.count = QLabel("")
        self.count.setWordWrap(True)
        layout.addWidget(self.count)
        choose = QHBoxLayout()
        choose.addStretch(1)
        tick_all = QPushButton("Tick all")
        tick_none = QPushButton("Untick all")
        tick_all.clicked.connect(lambda: self._check_all(True))
        tick_none.clicked.connect(lambda: self._check_all(False))
        choose.addWidget(tick_all)
        choose.addWidget(tick_none)
        layout.addLayout(choose)

        self.list = QTreeWidget()
        self.list.setHeaderLabels(["Name", "Kind"])
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setMinimumHeight(240)
        header = self.list.header()
        header.setStretchLastSection(False)
        from PySide6.QtWidgets import QHeaderView
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.list.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.list, 1)

        # The primary action belongs on the right (the platform's Cancel
        # then OK order), and OK is the default: the old box put OK on the
        # left, which read as a different dialog from the rest of the app.
        buttons = QHBoxLayout()
        from raptor.gui.ui.dialog_help import add_help_button
        add_help_button(self, buttons)
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        ok = QPushButton("OK")
        ok.setDefault(True)
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        self._ok = ok
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        layout.addLayout(buttons)

        self.within.setChecked(False)
        self._current_level = int(current_level or 0)
        for widget in (self.kind, self.tag):
            widget.currentIndexChanged.connect(self._filters_changed)
        self.pattern.textChanged.connect(self._pattern_changed)
        self.within.toggled.connect(self._filters_changed)
        self._refresh_list()
        self.pattern.setFocus()

    def _pattern_changed(self, *_args) -> None:
        self._matches_cache = None
        self._pattern_timer.start()

    def _filters_changed(self, *_args) -> None:
        self._matches_cache = None
        self._refresh_list()

    def matches(self) -> list[dict]:
        if self._matches_cache is not None:
            return list(self._matches_cache)
        kind = str(self.kind.currentData() or "")
        tag = str(self.tag.currentData() or "")
        pattern = self.pattern.text()
        within = self.within.isChecked()
        out: list[dict] = []
        for entry in self._elements:
            if kind and entry["kind"] != kind:
                continue
            if tag and tag not in entry.get("tags", ()):
                continue
            if within and entry.get("parent", 0) != self._current_level:
                continue
            if not wildcard_match(entry.get("name", ""), pattern):
                continue
            out.append(entry)
        self._matches_cache = out
        return list(out)

    def selected(self) -> list[dict]:
        """The currently matching rows the user has ticked."""
        return [m for m in self.matches()
                if _ref(m) in self._checked]

    def _refresh_list(self, *_args) -> None:
        self._matches_cache = None
        matches = self.matches()
        # Newly matching rows start ticked; a row the user cleared stays
        # cleared while it remains in view. Rebuilding the list with
        # signals blocked keeps those explicit choices.
        block = self.list.blockSignals(True)
        self.list.clear()
        try:
            for entry in matches:
                ref = _ref(entry)
                if ref not in self._seen:
                    self._seen.add(ref)
                    self._checked.add(ref)
                kind = _KIND_LABELS.get(
                    str(entry.get("kind")), str(entry.get("kind")))
                item = QTreeWidgetItem([
                    str(entry.get("name", "") or f"{ref}"),
                    i18n.tr(kind)])
                item.setData(0, Qt.ItemDataRole.UserRole, ref)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    0, Qt.CheckState.Checked if ref in self._checked
                    else Qt.CheckState.Unchecked)
                if entry.get("parent", 0):
                    item.setToolTip(
                        0, f"{ref} — inside hierarchy "
                           f"{entry.get('parent')}")
                else:
                    item.setToolTip(0, str(ref))
                self.list.addTopLevelItem(item)
        finally:
            self.list.blockSignals(block)
        n = len(matches)
        ticked = len(self.selected())
        if n == 0:
            self.count.setText("No elements match these filters.")
        else:
            self.count.setText(
                f"{n} matching element{'s' if n != 1 else ''}; "
                f"{ticked} ticked.")
        self._ok.setEnabled(ticked > 0)

    def _check_all(self, on: bool) -> None:
        for entry in self.matches():
            ref = _ref(entry)
            if on:
                self._checked.add(ref)
            else:
                self._checked.discard(ref)
        block = self.list.blockSignals(True)
        try:
            for i in range(self.list.topLevelItemCount()):
                item = self.list.topLevelItem(i)
                if item is not None:
                    item.setCheckState(
                        0, Qt.CheckState.Checked if on
                        else Qt.CheckState.Unchecked)
        finally:
            self.list.blockSignals(block)
        self._refresh_list()

    def _on_item_changed(self, item: QTreeWidgetItem, _column: int) -> None:
        role = item.data(0, Qt.ItemDataRole.UserRole)
        if not role:
            return
        if item.checkState(0) == Qt.CheckState.Checked:
            self._checked.add(str(role))
        else:
            self._checked.discard(str(role))
        ticked = len(self.selected())
        self.count.setText(
            f"{self.list.topLevelItemCount()} matching element"
            f"{'s' if self.list.topLevelItemCount() != 1 else ''}; "
            f"{ticked} ticked.")
        self._ok.setEnabled(ticked > 0)


def _ref(entry: dict) -> str:
    return f"{entry.get('kind')}:{entry.get('id')}"
