"""Simple breakpoint editor for phase 1a."""
from __future__ import annotations

from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
    QLineEdit, QListWidget, QSpinBox, QVBoxLayout, QWidget,
)

from raptor.core.debug.breakpoints import (
    BreakpointMode, BreakpointSpec, MODE_LABELS, validate_spec,
)
from raptor.core.debug.refs import ElementKind, ElementRef, state_labels
from raptor.gui.ui.element_picker import searchable


_KIND_LABEL = {
    ElementKind.BLOCK: "Block",
    ElementKind.NODE: "Node",
    ElementKind.EVENT: "Event",
    ElementKind.HIER: "Hierarchy",
}


class BreakpointDialog(QDialog):
    """Create or edit one structured breakpoint."""

    def __init__(self, parent: QWidget, *, spec: BreakpointSpec | None = None,  # noqa: PLR0915
                 targets: list[ElementRef] | None = None,
                 all_refs: list[ElementRef] | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit breakpoint" if spec is not None
                            else "New breakpoint")
        self.setMinimumWidth(520)
        self._spec = spec
        self._all_refs = list(all_refs or [])
        initial = list(targets or (spec.targets if spec is not None else ()))
        lay = QVBoxLayout(self)
        form = QFormLayout()

        self.name_edit = QLineEdit(spec.name if spec is not None else "")
        self.name_edit.setPlaceholderText("Optional; defaults to the condition")
        form.addRow("Name:", self.name_edit)
        self.enabled_box = QCheckBox("Enabled")
        self.enabled_box.setChecked(spec.enabled if spec is not None else True)
        form.addRow("", self.enabled_box)

        self.element_combo = searchable(QComboBox())
        self.element_combo.setAccessibleName("Breakpoint element")
        for ref in self._all_refs:
            self.element_combo.addItem(
                f"{_KIND_LABEL.get(ref.kind, ref.kind.value)} — {ref.label()}",
                ref)
        form.addRow("Element:", self.element_combo)

        self.targets_list = QListWidget()
        self.targets_list.setMaximumHeight(90)
        self.targets_list.setVisible(bool(len(initial) > 1))
        self.element_combo.setVisible(not self.targets_list.isVisible())
        for ref in initial:
            self._add_target(ref)
        if initial:
            self._select_ref(initial[0])
        form.addRow("Selected:", self.targets_list)

        self.mode_combo = QComboBox()
        for mode in (BreakpointMode.ENTERS, BreakpointMode.ANY_CHANGES,
                     BreakpointMode.ANY_STATE, BreakpointMode.ALL_STATE):
            self.mode_combo.addItem(MODE_LABELS[mode], mode)
        if spec is not None:
            self.mode_combo.setCurrentIndex(
                max(0, self.mode_combo.findData(spec.mode.value)))
        form.addRow("When:", self.mode_combo)

        self.state_combo = QComboBox()
        self.state_combo.setEditable(False)
        form.addRow("State:", self.state_combo)

        self.ignore_spin = QSpinBox()
        self.ignore_spin.setRange(0, 1_000_000)
        self.ignore_spin.setValue(spec.ignore_first if spec is not None else 0)
        form.addRow("Ignore first:", self.ignore_spin)

        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color: #b91c1c;")
        form.addRow("", self.error)
        lay.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        from raptor.gui.ui.dialog_help import add_help_to_box
        add_help_to_box(self, buttons)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.mode_combo.currentIndexChanged.connect(self._refresh_states)
        self.element_combo.currentIndexChanged.connect(self._refresh_states)
        self._sync_mode()
        self._refresh_states()

    def _add_target(self, ref: ElementRef) -> None:
        if not any(t.key == ref.key for t in self._targets()):
            self.targets_list.addItem(
                f"{_KIND_LABEL.get(ref.kind, ref.kind.value)} — {ref.label()}")
            self.targets_list.item(self.targets_list.count() - 1).setData(
                Qt.ItemDataRole.UserRole, ref)

    def _targets(self) -> list[ElementRef]:
        if self.targets_list.isVisible():
            return [self.targets_list.item(i).data(
                Qt.ItemDataRole.UserRole)
                for i in range(self.targets_list.count())]
        ref = self.element_combo.currentData()
        return [ref] if ref is not None else []

    def _select_ref(self, ref: ElementRef) -> None:
        for i in range(self.element_combo.count()):
            item = self.element_combo.itemData(i)
            if item is not None and item.key == ref.key:
                self.element_combo.setCurrentIndex(i)
                return

    def _sync_mode(self) -> None:
        multi = self.targets_list.isVisible()
        mode = BreakpointMode(str(self.mode_combo.currentData()))
        if mode is BreakpointMode.ENTERS and multi:
            self.mode_combo.setCurrentIndex(
                self.mode_combo.findData(BreakpointMode.ANY_CHANGES.value))

    def _refresh_states(self) -> None:
        self._sync_mode()
        refs = self._targets()
        mode = BreakpointMode(str(self.mode_combo.currentData()))
        state_mode = mode in (BreakpointMode.ENTERS,
                              BreakpointMode.ANY_STATE,
                              BreakpointMode.ALL_STATE)
        self.state_combo.setEnabled(bool(refs) and state_mode)
        self.state_combo.clear()
        if not refs or not state_mode:
            return
        kinds = {r.kind for r in refs}
        if len(kinds) != 1:
            self.state_combo.addItem("(mixed element kinds have no common state)")
            self.state_combo.setEnabled(False)
            return
        for label, token in state_labels(next(iter(kinds))):
            self.state_combo.addItem(label, token)
        if self._spec is not None and self._spec.state:
            idx = self.state_combo.findData(self._spec.state)
            if idx >= 0:
                self.state_combo.setCurrentIndex(idx)

    def _accept(self) -> None:
        refs = self._targets()
        mode = BreakpointMode(str(self.mode_combo.currentData()))
        state = (str(self.state_combo.currentData() or "")
                 if refs else "")
        spec = BreakpointSpec(
            id=(self._spec.id if self._spec is not None else uuid4().hex),
            name=self.name_edit.text().strip(),
            enabled=self.enabled_box.isChecked(),
            mode=mode, targets=tuple(refs), state=state,
            ignore_first=self.ignore_spin.value())
        error = validate_spec(spec)
        if error:
            self.error.setText(error)
            return
        self._result = spec
        self.accept()

    def result_spec(self) -> BreakpointSpec | None:
        return getattr(self, "_result", None)
