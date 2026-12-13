"""Simple breakpoint editor for phase 1a."""
from __future__ import annotations

from collections import Counter
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from raptor.core.debug.breakpoints import (
    BreakpointMode, BreakpointSpec, validate_spec,
)
from raptor.core.debug.refs import ElementKind, ElementRef
from raptor.gui.ui.breakpoint_labels import mode_label, state_pairs
from raptor.gui.ui.element_picker import searchable


_KIND_LABEL = {
    ElementKind.BLOCK: "Block",
    ElementKind.NODE: "Node",
    ElementKind.EVENT: "Event",
    ElementKind.HIER: "Hierarchy",
}


class BreakpointDialog(QDialog):
    """Create or edit one structured breakpoint."""

    def __init__(self, parent: QWidget, *, spec: BreakpointSpec | None = None,
                 targets: list[ElementRef] | None = None,
                 all_refs: list[ElementRef] | None = None):
        super().__init__(parent)
        if spec is not None:
            self.setWindowTitle("Edit breakpoint")
        else:
            self.setWindowTitle("New breakpoint")
        self.setMinimumWidth(520)
        self._spec = spec
        self._all_refs = list(all_refs or [])
        counts = Counter(ref.label() for ref in self._all_refs)
        self._duplicate_labels = {
            label for label, count in counts.items() if count > 1}
        initial = list(targets or (spec.targets if spec is not None else ()))
        self._multi = len(initial) > 1
        self._default_state_pending = spec is None
        lay = QVBoxLayout(self)
        self._build_form(lay, initial, spec)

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


    def _build_form(self, lay: QVBoxLayout, initial: list[ElementRef],
                    spec: BreakpointSpec | None) -> None:
        form = QFormLayout()
        self.name_edit = QLineEdit(spec.name if spec is not None else "")
        self.name_edit.setPlaceholderText("Optional; defaults to the condition")
        form.addRow("Name:", self.name_edit)
        self.enabled_box = QCheckBox("Enabled")
        self.enabled_box.setChecked(spec.enabled if spec is not None else True)
        form.addRow("", self.enabled_box)

        self.element_combo = searchable(QComboBox())
        self.element_combo.setAccessibleName("Breakpoint element")
        self.element_combo.addItem("Choose an element…", None)
        for ref in self._all_refs:
            self.element_combo.addItem(self._ref_text(ref), ref)
        form.addRow("Element:", self.element_combo)

        self.element_combo.setVisible(not self._multi)
        if initial:
            self._select_ref(initial[0])
        else:
            self.element_combo.setCurrentIndex(0)
        form.addRow("Selected:", self._build_targets(initial))

        self.mode_combo = self._build_mode_combo()
        if spec is not None:
            self.mode_combo.setCurrentIndex(
                max(0, self.mode_combo.findData(spec.mode.value)))
        form.addRow("When:", self.mode_combo)

        self.state_combo = QComboBox()
        self.state_combo.setEditable(False)
        form.addRow("State:", self.state_combo)
        self.state_hint = QLabel("")
        self.state_hint.setObjectName("SectionNote")
        self.state_hint.setWordWrap(True)
        form.addRow("", self.state_hint)

        self.ignore_spin = QSpinBox()
        self.ignore_spin.setRange(0, 1_000_000)
        self.ignore_spin.setValue(spec.ignore_first if spec is not None else 0)
        form.addRow("Ignore first:", self.ignore_spin)

        self.error = QLabel("")
        self.error.setWordWrap(True)
        from raptor.gui.resources.design_tokens import active_colour
        self.error.setStyleSheet(
            f"color: {active_colour()['failed']};")
        form.addRow("", self.error)
        lay.addLayout(form)
        # Keep the inactive target control and its label out of the form.
        try:
            form.setRowVisible(2, not self._multi)
            form.setRowVisible(3, self._multi)
        except AttributeError:
            pass



    def _build_targets(self, initial: list[ElementRef]) -> QWidget:
        self.targets_list = QListWidget()
        self.targets_list.setMaximumHeight(90)
        self.targets_list.setToolTip(
            "Targets come from the canvas selection; cancel and select "
            "again to change them")
        self.targets_box = QWidget()
        targets_lay = QVBoxLayout(self.targets_box)
        targets_lay.setContentsMargins(0, 0, 0, 0)
        targets_lay.addWidget(self.targets_list)
        add_row = QHBoxLayout()
        self.target_add_combo = searchable(QComboBox())
        self.target_add_combo.addItem("Choose an element…", None)
        for ref in self._all_refs:
            self.target_add_combo.addItem(self._ref_text(ref), ref)
        self.target_add_button = QPushButton("Add")
        self.target_remove_button = QPushButton("Remove")
        self.target_add_button.clicked.connect(self._add_target_from_combo)
        self.target_remove_button.clicked.connect(self._remove_target)
        add_row.addWidget(self.target_add_combo, 1)
        add_row.addWidget(self.target_add_button)
        add_row.addWidget(self.target_remove_button)
        targets_lay.addLayout(add_row)
        self.targets_box.setVisible(self._multi)
        for ref in initial:
            self._add_target(ref)
        return self.targets_box

    def _build_mode_combo(self) -> QComboBox:
        combo = QComboBox()
        for mode in (BreakpointMode.ENTERS, BreakpointMode.ANY_CHANGES,
                     BreakpointMode.ANY_ENTERS, BreakpointMode.ANY_STATE,
                     BreakpointMode.ALL_STATE):
            combo.addItem(mode_label(mode), mode)
            if self._multi and mode is BreakpointMode.ENTERS:
                model = combo.model()
                item = (model.item(combo.count() - 1)
                        if isinstance(model, QStandardItemModel) else None)
                if item is not None:
                    item.setEnabled(False)
                    item.setToolTip("A multi-element breakpoint uses "
                                    "“any selected element enters a state”")
        return combo

    def _apply_default_state(self) -> None:
        """A new breakpoint starts on the state its kind usually fails in."""
        refs = self._targets()
        if not refs:
            return
        defaults = {
            ElementKind.BLOCK: "Repairing",
            ElementKind.NODE: "Down",
            ElementKind.EVENT: "Failure",
            ElementKind.HIER: "Down",
        }
        token = defaults.get(refs[0].kind)
        if not token:
            return
        idx = self.state_combo.findData(token)
        if idx >= 0:
            self.state_combo.setCurrentIndex(idx)

    def _add_target(self, ref: ElementRef) -> None:
        if not any(t.key == ref.key for t in self._targets()):
            self.targets_list.addItem(self._ref_text(ref))
            self.targets_list.item(self.targets_list.count() - 1).setData(
                Qt.ItemDataRole.UserRole, ref)

    def _ref_text(self, ref: ElementRef) -> str:
        """A picker row; duplicates carry their id so they are distinct."""
        text = f"{_KIND_LABEL.get(ref.kind, ref.kind.value)} — {ref.label()}"
        if ref.label() in getattr(self, "_duplicate_labels", set()):
            text += f" [{ref.id}]"
        return text

    def _add_target_from_combo(self) -> None:
        ref = self.target_add_combo.currentData()
        if ref is not None:
            self._add_target(ref)
            self.target_add_combo.setCurrentIndex(0)
            self._refresh_states()

    def _remove_target(self) -> None:
        row = self.targets_list.currentRow()
        if row >= 0:
            self.targets_list.takeItem(row)
            self._refresh_states()

    def _targets(self) -> list[ElementRef]:
        if self._multi:
            return [self.targets_list.item(i).data(
                Qt.ItemDataRole.UserRole)
                for i in range(self.targets_list.count())]
        ref = self.element_combo.currentData()
        return [ref] if ref is not None else []

    def _select_ref(self, ref: ElementRef) -> None:
        for i in range(self.element_combo.count()):
            item = self.element_combo.itemData(i)
            if item is not None and item.key == ref.key:
                self.element_combo.blockSignals(True)
                self.element_combo.setCurrentIndex(i)
                self.element_combo.blockSignals(False)
                return

    def _sync_mode(self) -> None:
        mode = BreakpointMode(str(self.mode_combo.currentData()))
        target = None
        if mode is BreakpointMode.ENTERS and self._multi:
            target = BreakpointMode.ANY_ENTERS
        elif mode in (BreakpointMode.ENTERS, BreakpointMode.ANY_ENTERS,
                      BreakpointMode.ANY_STATE, BreakpointMode.ALL_STATE):
            kinds = {r.kind for r in self._targets()}
            if len(kinds) > 1:
                target = BreakpointMode.ANY_CHANGES
        if target is not None:
            index = self.mode_combo.findData(target.value)
            if index >= 0:
                self.mode_combo.blockSignals(True)
                self.mode_combo.setCurrentIndex(index)
                self.mode_combo.blockSignals(False)

    def _refresh_states(self) -> None:
        self._sync_mode()
        refs = self._targets()
        mode = BreakpointMode(str(self.mode_combo.currentData()))
        state_mode = mode in (BreakpointMode.ENTERS,
                              BreakpointMode.ANY_ENTERS,
                              BreakpointMode.ANY_STATE,
                              BreakpointMode.ALL_STATE)
        self.state_combo.setEnabled(bool(refs) and state_mode)
        self.state_combo.clear()
        if not refs:
            self.state_hint.clear()
            self.state_hint.setVisible(False)
            return
        kinds = {r.kind for r in refs}
        if len(kinds) != 1:
            self.state_hint.setText(
                "Mixed element kinds have no common state; use "
                "“any selected element changes”.")
            self.state_hint.setVisible(True)
            self.state_combo.setEnabled(False)
            return
        self.state_hint.clear()
        self.state_hint.setVisible(False)
        if not state_mode:
            return
        for label, token in state_pairs(next(iter(kinds))):
            self.state_combo.addItem(label, token)
        if self._spec is not None and self._spec.state:
            idx = self.state_combo.findData(self._spec.state)
            if idx >= 0:
                self.state_combo.setCurrentIndex(idx)
        elif getattr(self, "_default_state_pending", False):
            self._default_state_pending = False
            self._apply_default_state()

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
