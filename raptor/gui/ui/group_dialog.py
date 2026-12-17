"""Create or edit an AND/OR group of breakpoints."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QSpinBox, QVBoxLayout, QWidget,
)

from raptor.gui.i18n import tr
from raptor.gui.resources.design_tokens import active_colour
from raptor.gui.ui.breakpoint_labels import name_label
from raptor.gui.ui.modality import fit_dialog


def _safe_int(value, default: int, low: int, high: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
        if not (number == number and abs(number) != float("inf")):
            return default
        return max(low, min(high, int(number)))
    except (TypeError, ValueError, OverflowError):
        return default


class GroupDialog(QDialog):
    """Name, match mode, policy and member conditions for a breakpoint group."""

    def __init__(  # noqa: C901, PLR0912, PLR0915
            self, parent: QWidget, *, specs: list, selected_ids: set[str],
            group: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Edit group") if group else tr("New group"))
        self.setMinimumWidth(480)
        self._specs = list(specs)
        self._result: dict | None = None
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(
            str(group.get("name") or "") if group else "")
        self.name_edit.setAccessibleName(tr("Group name"))
        self.name_edit.setPlaceholderText(
            tr("Optional; e.g. Power fault while pumping"))
        form.addRow(tr("Name:"), self.name_edit)
        self.enabled_box = QCheckBox(tr("Enabled"))
        self.enabled_box.setChecked(
            bool(group.get("enabled", True)) if group else True)
        form.addRow("", self.enabled_box)
        self.match_combo = QComboBox()
        self.match_combo.setAccessibleName(tr("Group match"))
        self.match_combo.addItem(tr("All conditions are true (AND)"), "all")
        self.match_combo.addItem(tr("Any condition is true (OR)"), "any")
        if group is not None:
            i = self.match_combo.findData(group.get("match", "all"))
            if i >= 0:
                self.match_combo.setCurrentIndex(i)
        form.addRow(tr("Match:"), self.match_combo)
        self.fire_combo = QComboBox()
        self.fire_combo.setAccessibleName(tr("Group trigger"))
        self.fire_combo.addItem(tr("When it becomes true (rising edge)"),
                                "rising_edge")
        self.fire_combo.addItem(tr("Every entry while it stays true"), "level")
        if group is not None:
            i = self.fire_combo.findData(group.get("fire_on", "rising_edge"))
            if i >= 0:
                self.fire_combo.setCurrentIndex(i)
        form.addRow(tr("Trigger:"), self.fire_combo)
        self.timing_combo = QComboBox()
        self.timing_combo.setAccessibleName(tr("Group check timing"))
        self.timing_combo.addItem(tr("After every scheduler entry"), "entry")
        self.timing_combo.addItem(tr("End of each time instant"), "instant")
        if group is not None:
            i = self.timing_combo.findData(group.get("timing", "entry"))
            if i >= 0:
                self.timing_combo.setCurrentIndex(i)
        form.addRow(tr("Check timing:"), self.timing_combo)
        self.ignore_spin = QSpinBox()
        self.ignore_spin.setRange(0, 1_000_000)
        self.ignore_spin.setAccessibleName(tr("Group ignore first matches"))
        self.ignore_spin.setValue(_safe_int(
            group.get("ignore_first", 0) if group else 0, 0, 0, 1_000_000))
        form.addRow(tr("Ignore first:"), self.ignore_spin)
        self.every_spin = QSpinBox()
        self.every_spin.setRange(1, 1_000_000)
        self.every_spin.setAccessibleName(tr("Group every Nth match"))
        self.every_spin.setValue(_safe_int(
            group.get("every_n", 1) if group else 1, 1, 1, 1_000_000))
        form.addRow(tr("Act on every Nth match:"), self.every_spin)
        self.runs_combo = QComboBox()
        self.runs_combo.setAccessibleName(tr("Group run scope"))
        self.runs_combo.addItem(tr("All runs"), "all")
        self.runs_combo.addItem(tr("Only run…"), "only")
        self.runs_combo.addItem(tr("From run…"), "from")
        self.runs_combo.addItem(tr("Up to run…"), "upto")
        self.runs_combo.addItem(tr("Runs … to …"), "range")
        self.run_from_spin = QSpinBox()
        self.run_from_spin.setRange(1, 1_000_000)
        self.run_from_spin.setAccessibleName(tr("Group run scope from"))
        self.run_to_spin = QSpinBox()
        self.run_to_spin.setRange(1, 1_000_000)
        self.run_to_spin.setAccessibleName(tr("Group run scope to"))
        self.run_to_spin.setValue(2)
        if group is not None:
            rf, rt = group.get("run_from"), group.get("run_to")
            if rf is not None and rt is not None and rf != rt:
                self.runs_combo.setCurrentIndex(
                    self.runs_combo.findData("range"))
                self.run_from_spin.setValue(_safe_int(rf, 1, 1, 1_000_000))
                self.run_to_spin.setValue(_safe_int(rt, 2, 1, 1_000_000))
            elif rf is not None and rt is not None:
                self.runs_combo.setCurrentIndex(
                    self.runs_combo.findData("only"))
                self.run_from_spin.setValue(_safe_int(rf, 1, 1, 1_000_000))
                self.run_to_spin.setValue(_safe_int(rt, 1, 1, 1_000_000))
            elif rf is not None:
                self.runs_combo.setCurrentIndex(
                    self.runs_combo.findData("from"))
                self.run_from_spin.setValue(_safe_int(rf, 1, 1, 1_000_000))
            elif rt is not None:
                self.runs_combo.setCurrentIndex(
                    self.runs_combo.findData("upto"))
                self.run_to_spin.setValue(_safe_int(rt, 2, 1, 1_000_000))
        runs_row = QWidget()
        from PySide6.QtWidgets import QHBoxLayout
        rl = QHBoxLayout(runs_row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.runs_combo)
        rl.addWidget(self.run_from_spin)
        self.run_to_label = QLabel(tr("to"))
        rl.addWidget(self.run_to_label)
        rl.addWidget(self.run_to_spin)
        form.addRow(tr("Runs:"), runs_row)
        self.runs_combo.currentIndexChanged.connect(self._runs_sync)
        self._runs_sync()
        lay.addLayout(form)
        note = QLabel(tr(
            "Grouped breakpoints become condition-only: the group owns when "
            "it pauses. Members do not pause on their own."))
        note.setWordWrap(True)
        note.setObjectName("SectionNote")
        lay.addWidget(note)
        member_heading = QLabel(tr("Members (tick the breakpoints to include):"))
        member_heading.setObjectName("SectionNote")
        lay.addWidget(member_heading)
        self.member_list = QListWidget()
        self.member_list.setAccessibleName(tr("Group members"))
        self.member_list.setToolTip(tr(
            "Tick each breakpoint that belongs to this group"))
        for spec in self._specs:
            label = name_label(spec)
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, spec.id)
            item.setToolTip(label)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if spec.id in selected_ids
                else Qt.CheckState.Unchecked)
            self.member_list.addItem(item)
        lay.addWidget(self.member_list, 1)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setStyleSheet(f"color: {active_colour()['stop']};")
        lay.addWidget(self.error)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        from raptor.gui.ui.dialog_help import add_help_to_box
        add_help_to_box(self, box)
        box.accepted.connect(self._accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.member_list.itemChanged.connect(self._clear_error)
        for widget in (self.runs_combo, self.run_from_spin,
                       self.run_to_spin, self.match_combo, self.fire_combo,
                       self.timing_combo, self.ignore_spin, self.every_spin):
            if hasattr(widget, "currentIndexChanged"):
                widget.currentIndexChanged.connect(self._clear_error)
            if hasattr(widget, "valueChanged"):
                widget.valueChanged.connect(self._clear_error)
        fit_dialog(self, 520, 520)

    def _runs_sync(self) -> None:
        mode = str(self.runs_combo.currentData() or "all")
        self.run_from_spin.setVisible(mode in ("only", "range", "from"))
        self.run_to_spin.setVisible(mode in ("range", "upto"))
        if hasattr(self, "run_to_label"):
            self.run_to_label.setVisible(mode == "range")

    def _clear_error(self) -> None:
        if hasattr(self, "error"):
            self.error.setText("")

    def _accept(self) -> None:
        ids = []
        for i in range(self.member_list.count()):
            item = self.member_list.item(i)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                ids.append(str(item.data(Qt.ItemDataRole.UserRole)))
        if not ids:
            self.error.setText(tr("Choose at least one member breakpoint."))
            return
        mode = str(self.runs_combo.currentData() or "all")
        run_from = run_to = None
        if mode == "only":
            run_from = run_to = int(self.run_from_spin.value())
        elif mode == "from":
            run_from = int(self.run_from_spin.value())
            run_to = None
        elif mode == "upto":
            run_from = None
            run_to = int(self.run_to_spin.value())
        elif mode == "range":
            run_from = int(self.run_from_spin.value())
            run_to = int(self.run_to_spin.value())
        if run_from is not None and run_to is not None and run_from > run_to:
            self.error.setText(
                tr("Run scope start cannot be after its end."))
            return
        self._result = {
            "name": self.name_edit.text().strip(),
            "enabled": self.enabled_box.isChecked(),
            "match": str(self.match_combo.currentData() or "all"),
            "fire_on": str(self.fire_combo.currentData() or "rising_edge"),
            "timing": str(self.timing_combo.currentData() or "entry"),
            "ignore_first": int(self.ignore_spin.value()),
            "every_n": int(self.every_spin.value()),
            "run_from": run_from,
            "run_to": run_to,
            "member_ids": ids,
        }
        self.accept()

    def result_group(self) -> dict | None:
        return self._result
