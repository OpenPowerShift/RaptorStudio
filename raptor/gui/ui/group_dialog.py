"""Create or edit an AND/OR group of breakpoints."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget,
)

from raptor.gui.ui.breakpoint_labels import name_label
from raptor.gui.ui.modality import fit_dialog


class GroupDialog(QDialog):
    """Name, match mode and member conditions for a breakpoint group."""

    def __init__(self, parent: QWidget, *, specs: list, selected_ids: set[str],
                 group: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit group" if group else "New group")
        self.setMinimumWidth(460)
        self._specs = list(specs)
        self._result: dict | None = None
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(
            str(group.get("name") or "") if group else "")
        self.name_edit.setPlaceholderText("Optional; e.g. Power fault while pumping")
        form.addRow("Name:", self.name_edit)
        self.enabled_box = QCheckBox("Enabled")
        self.enabled_box.setChecked(
            bool(group.get("enabled", True)) if group else True)
        form.addRow("", self.enabled_box)
        self.match_combo = QComboBox()
        self.match_combo.addItem("All conditions are true (AND)", "all")
        self.match_combo.addItem("Any condition is true (OR)", "any")
        if group is not None:
            i = self.match_combo.findData(group.get("match", "all"))
            if i >= 0:
                self.match_combo.setCurrentIndex(i)
        form.addRow("Match:", self.match_combo)
        lay.addLayout(form)
        note = QLabel(
            "Grouped breakpoints become condition-only: the group owns when "
            "it pauses. Members do not pause on their own.")
        note.setWordWrap(True)
        note.setObjectName("SectionNote")
        lay.addWidget(note)
        self.member_list = QListWidget()
        self.member_list.setAccessibleName("Group members")
        for spec in self._specs:
            item = QListWidgetItem(name_label(spec))
            item.setData(Qt.ItemDataRole.UserRole, spec.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if spec.id in selected_ids
                else Qt.CheckState.Unchecked)
            self.member_list.addItem(item)
        lay.addWidget(self.member_list, 1)
        self.error = QLabel("")
        self.error.setStyleSheet("color: #B00020;")
        lay.addWidget(self.error)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self._accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        fit_dialog(self, 500, 420)

    def _accept(self) -> None:
        ids = []
        for i in range(self.member_list.count()):
            item = self.member_list.item(i)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                ids.append(str(item.data(Qt.ItemDataRole.UserRole)))
        if not ids:
            self.error.setText("Choose at least one member breakpoint.")
            return
        self._result = {
            "name": self.name_edit.text().strip(),
            "enabled": self.enabled_box.isChecked(),
            "match": str(self.match_combo.currentData() or "all"),
            "member_ids": ids,
        }
        self.accept()

    def result_group(self) -> dict | None:
        return self._result
