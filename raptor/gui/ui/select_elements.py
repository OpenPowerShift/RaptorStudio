"""Select model elements by kind, tag and wildcard name.

The Model Explorer lists the whole model; this dialog narrows it to a
set the user can act on. It does not edit anything: the Explorer selects
the matching rows and emits their refs, and the existing Inspector,
Mass Edit, Tags and locate paths work from that selection.
"""
from __future__ import annotations

import fnmatch

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
    QLineEdit, QVBoxLayout,
)

from raptor.gui.resources.design_tokens import SPACING

#: (value, label) in the kind selector.
KINDS = (
    ("", "All elements"),
    ("block", "Blocks"),
    ("node", "Nodes"),
    ("event", "Events"),
    ("hier", "Hierarchies"),
)


def wildcard_match(name: str, pattern: str) -> bool:
    """Case-insensitive `*` / `?` match; an empty pattern matches all."""
    pattern = (pattern or "").strip()
    if not pattern:
        return True
    return fnmatch.fnmatchcase(str(name).casefold(), pattern.casefold())


class SelectElementsDialog(QDialog):
    """Kind + tag + wildcard name, with a live match count."""

    def __init__(self, parent, elements: list[dict], tags: list[str],
                 current_level: int = 0):
        super().__init__(parent)
        self._elements = list(elements)
        self.setWindowTitle("Select Elements")
        layout = QVBoxLayout(self)
        layout.setSpacing(SPACING["md"])
        intro = QLabel(
            "Select elements by kind, tag and name. Use * for any text and "
            "? for one character. The selected rows can then be inspected, "
            "mass-edited, tagged or located.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        form.setHorizontalSpacing(SPACING["md"])
        self.kind = QComboBox()
        for value, label in KINDS:
            self.kind.addItem(label, value)
        self.tag = QComboBox()
        self.tag.addItem("Any tag", "")
        for tag in tags:
            self.tag.addItem(tag, tag)
        self.pattern = QLineEdit()
        self.pattern.setPlaceholderText("Pump*")
        self.pattern.setToolTip(
            "* matches any text, ? matches one character; leave empty for "
            "every name.")
        self.within = QCheckBox("Only the level shown on the canvas")
        self.count = QLabel("")
        form.addRow("Kind:", self.kind)
        form.addRow("Tag:", self.tag)
        form.addRow("Name pattern:", self.pattern)
        form.addRow("", self.within)
        layout.addLayout(form)
        self.count.setWordWrap(True)
        layout.addWidget(self.count)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.within.setChecked(False)
        self.within.setEnabled(True)
        self._current_level = int(current_level or 0)
        for widget in (self.kind, self.tag):
            widget.currentIndexChanged.connect(self._update_count)
        self.pattern.textChanged.connect(self._update_count)
        self.within.toggled.connect(self._update_count)
        self._update_count()

    def matches(self) -> list[dict]:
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
        return out

    def _update_count(self, *_args) -> None:
        n = len(self.matches())
        self.count.setText(
            "No elements match." if n == 0 else
            f"{n} matching element{'s' if n != 1 else ''}.")
        buttons = self.findChild(QDialogButtonBox)
        if buttons is not None:
            ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
            if ok is not None:
                ok.setEnabled(n > 0)
