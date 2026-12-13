"""Simple breakpoint editor for phase 1a."""
from __future__ import annotations

from collections import Counter
from itertools import pairwise
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton,
    QSpinBox, QVBoxLayout, QWidget,
)

from raptor.core.debug.breakpoints import (
    BreakpointMode, BreakpointSpec, validate_spec,
)
from raptor.core.debug.refs import ElementKind, ElementRef
from raptor.gui.i18n import tr
from raptor.gui.resources.design_tokens import active_colour, px
from raptor.gui.ui.breakpoint_labels import mode_label, state_pairs
from raptor.gui.ui.modality import fit_dialog
from raptor.gui.ui.element_picker import searchable


def _kind_label(kind: ElementKind) -> str:
    return {
        ElementKind.BLOCK: tr("Block"),
        ElementKind.NODE: tr("Node"),
        ElementKind.EVENT: tr("Event"),
        ElementKind.HIER: tr("Hierarchy"),
    }.get(kind, kind.value)


class BreakpointDialog(QDialog):
    """Create or edit one structured breakpoint."""

    def __init__(self, parent: QWidget, *, spec: BreakpointSpec | None = None,
                 targets: list[ElementRef] | None = None,
                 all_refs: list[ElementRef] | None = None,
                 state_policy: dict[tuple[str, int], frozenset[str]]
                 | None = None):
        super().__init__(parent)
        if spec is not None:
            self.setWindowTitle("Edit breakpoint")
        else:
            self.setWindowTitle("New breakpoint")
        self.setMinimumWidth(px(520))
        self._spec = spec
        self._all_refs = list(all_refs or [])
        self._state_policy = dict(state_policy or {})
        counts = Counter(ref.label() for ref in self._all_refs)
        self._duplicate_labels = {
            label for label, count in counts.items() if count > 1}
        initial = list(targets or (spec.targets if spec is not None else ()))
        self._multi = len(initial) > 1
        self._default_state_pending = spec is None
        self._last_states: tuple[str, ...] = (
            spec.effective_states() if spec is not None else ())
        lay = QVBoxLayout(self)
        self._build_form(lay, initial, spec)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        self.buttons = buttons
        from raptor.gui.ui.dialog_help import add_help_to_box
        add_help_to_box(self, buttons)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.mode_combo.currentIndexChanged.connect(self._refresh_states)
        self.element_combo.currentIndexChanged.connect(self._refresh_states)
        self._sync_mode()
        self._refresh_states()
        self._apply_tab_order()
        fit_dialog(self, 620, 420)


    def _build_form(self, lay: QVBoxLayout, initial: list[ElementRef],
                    spec: BreakpointSpec | None) -> None:
        form = QFormLayout()
        self._form = form
        self.name_edit = QLineEdit(spec.name if spec is not None else "")
        self.name_edit.setPlaceholderText("Optional; defaults to the condition")
        form.addRow("Name:", self.name_edit)
        self.enabled_box = QCheckBox("Enabled")
        self.enabled_box.setChecked(spec.enabled if spec is not None else True)
        form.addRow("", self.enabled_box)

        self.element_combo = searchable(QComboBox())
        self.element_combo.setAccessibleName(tr("Breakpoint element"))
        self.element_combo.setAccessibleDescription(tr("Element to watch"))
        self.element_combo.addItem("Choose an element…", None)
        for ref in self._all_refs:
            self.element_combo.addItem(self._ref_text(ref), ref)
        form.addRow("Element:", self._build_element_row())

        self.element_combo.setVisible(not self._multi)
        if initial:
            self._select_ref(initial[0])
        else:
            self.element_combo.setCurrentIndex(0)
        form.addRow("Selected:", self._build_targets(initial))

        self.mode_combo = self._build_mode_combo()
        self.mode_combo.setAccessibleDescription(tr("Condition to watch"))
        if spec is not None:
            self.mode_combo.setCurrentIndex(
                max(0, self.mode_combo.findData(spec.mode.value)))
        form.addRow("When:", self.mode_combo)

        form.addRow("States:", self._build_state_box())
        self.state_hint = QLabel("")
        self.state_hint.setObjectName("SectionNote")
        self.state_hint.setWordWrap(True)
        form.addRow("", self.state_hint)

        self.ignore_spin = QSpinBox()
        self.ignore_spin.setRange(0, 1_000_000)
        self.ignore_spin.setToolTip(
            "Skip the first N matches; later matches still stop")
        self.ignore_spin.setValue(spec.ignore_first if spec is not None else 0)
        form.addRow("Ignore first:", self.ignore_spin)

        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setStyleSheet(
            f"color: {active_colour()['stop']};")
        form.addRow("", self.error)
        lay.addLayout(form)
        # Keep the inactive target control and its label out of the form.
        try:
            form.setRowVisible(2, not self._multi)
            form.setRowVisible(3, self._multi)
        except AttributeError:
            pass





    def _build_state_box(self) -> QWidget:
        self.state_box = QWidget()
        self.state_grid = QGridLayout(self.state_box)
        self.state_grid.setContentsMargins(0, 0, 0, 0)
        self.state_grid.setHorizontalSpacing(8)
        self.state_checks: dict[str, QCheckBox] = {}
        self.state_box.setAccessibleDescription(
            tr("Select one or more states to watch"))
        return self.state_box

    def _build_element_row(self) -> QWidget:
        self.element_row = QWidget()
        element_lay = QHBoxLayout(self.element_row)
        element_lay.setContentsMargins(0, 0, 0, 0)
        element_lay.addWidget(self.element_combo, 1)
        self.multi_button = QPushButton("Use several…")
        self.multi_button.clicked.connect(self._switch_to_multi)
        element_lay.addWidget(self.multi_button)
        return self.element_row

    def _build_targets(self, initial: list[ElementRef]) -> QWidget:
        self.targets_list = QListWidget()
        self.targets_list.setMaximumHeight(90)
        self.targets_list.setAccessibleName(tr("Selected targets"))
        self.targets_list.setAccessibleDescription(
            tr("Elements in this group breakpoint"))
        self.targets_list.setToolTip(
            tr("Targets come from the canvas selection; cancel and select "
               "again to change them"))
        self.targets_box = QWidget()
        targets_lay = QVBoxLayout(self.targets_box)
        targets_lay.setContentsMargins(0, 0, 0, 0)
        targets_lay.addWidget(self.targets_list)
        add_row = QHBoxLayout()
        self.target_add_combo = searchable(QComboBox())
        self.target_add_combo.setAccessibleDescription(tr("Element to add"))
        self.target_add_combo.addItem(tr("Choose an element…"), None)
        for ref in self._all_refs:
            self.target_add_combo.addItem(self._ref_text(ref), ref)
        self.target_add_button = QPushButton("Add")
        self.target_remove_button = QPushButton("Remove")
        self.target_add_button.clicked.connect(self._add_target_from_combo)
        self.target_remove_button.clicked.connect(self._remove_target)
        self.target_add_combo.currentIndexChanged.connect(
            self._sync_target_buttons)
        self.targets_list.currentRowChanged.connect(
            self._sync_target_buttons)
        add_row.addWidget(self.target_add_combo, 1)
        add_row.addWidget(self.target_add_button)
        add_row.addWidget(self.target_remove_button)
        targets_lay.addLayout(add_row)
        self.targets_box.setVisible(self._multi)
        for ref in initial:
            self._add_target(ref)
        self._sync_target_buttons()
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
            ElementKind.BLOCK: "Failed",
            ElementKind.NODE: "Down",
            ElementKind.EVENT: "Failure",
            ElementKind.HIER: "Down",
        }
        token = defaults.get(refs[0].kind)
        if token not in self.state_checks and refs[0].kind is ElementKind.BLOCK:
            token = "Done"      # a block with no repair path fails to Done
        box = self.state_checks.get(token or "")
        if box is not None:
            box.setChecked(True)
            self._last_states = self.selected_states()

    def _add_target(self, ref: ElementRef) -> None:
        if not any(t.key == ref.key for t in self._targets()):
            self.targets_list.addItem(self._ref_text(ref))
            self.targets_list.item(self.targets_list.count() - 1).setData(
                Qt.ItemDataRole.UserRole, ref)

    def _ref_text(self, ref: ElementRef) -> str:
        """A picker row; duplicates carry their id so they are distinct."""
        text = f"{_kind_label(ref.kind)} — {ref.label()}"
        if ref.label() in getattr(self, "_duplicate_labels", set()):
            text += f" [{ref.id}]"
        return text

    def _switch_to_multi(self) -> None:
        """Turn a single-element dialog into a group breakpoint."""
        if self._multi:
            return
        ref = self.element_combo.currentData()
        self._multi = True
        if ref is not None:
            self._add_target(ref)
        self.element_row.setVisible(False)
        self.targets_box.setVisible(True)
        self._form.setRowVisible(2, False)
        self._form.setRowVisible(3, True)
        self._refresh_states()

    def _add_target_from_combo(self) -> None:
        ref = self.target_add_combo.currentData()
        if ref is not None:
            self._add_target(ref)
            self.target_add_combo.setCurrentIndex(0)
            self._refresh_states()
        self._sync_target_buttons()

    def _remove_target(self) -> None:
        row = self.targets_list.currentRow()
        if row >= 0:
            self.targets_list.takeItem(row)
            self._refresh_states()
        self._sync_target_buttons()

    def _sync_target_buttons(self) -> None:
        self.target_add_button.setEnabled(
            self.target_add_combo.currentData() is not None)
        self.target_remove_button.setEnabled(
            self.targets_list.currentRow() >= 0)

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

    def _refresh_states(self) -> None:  # noqa: C901 - one form, five modes
        self._sync_mode()
        refs = self._targets()
        selected = self.selected_states() or self._last_states
        mode = BreakpointMode(str(self.mode_combo.currentData()))
        state_mode = mode in (BreakpointMode.ENTERS,
                              BreakpointMode.ANY_ENTERS,
                              BreakpointMode.ANY_STATE,
                              BreakpointMode.ALL_STATE)
        self._clear_state_checks()
        if not refs:
            self.state_hint.setText(
                tr("Choose an element first.") if state_mode else "")
            self.state_hint.setVisible(state_mode)
            return
        kinds = {r.kind for r in refs}
        if len(kinds) != 1:
            self.state_hint.setText(tr(
                "Mixed element kinds have no common state; use "
                "“any selected element changes”."))
            self.state_hint.setVisible(True)
            return
        if not state_mode and mode is BreakpointMode.ANY_CHANGES:
            self.state_hint.setText(tr(
                "Includes the startup transitions at t = 0; use Ignore "
                "first to skip them."))
            self.state_hint.setVisible(True)
            return
        if not state_mode:
            self.state_hint.clear()
            self.state_hint.setVisible(False)
            return
        kind = next(iter(kinds))
        pairs, hidden = self._state_options(kind, refs, mode, selected)
        self._build_state_checks(pairs, selected)
        if not self.selected_states():
            self._apply_default_state()
        hint = tr("Select one or more states; fires when the condition "
                  "becomes true, not while it stays true.")
        if "Failed" in hidden:
            hint = tr("Failed is hidden because a selected block does not "
                      "repair; use Done for its failure. ") + hint
        if hidden & {"Repairing", "RepHold"}:
            hint = tr("Repair states are hidden because a selected block has "
                      "no repair distribution. ") + hint
        if hidden & {"PM", "PMhold"}:
            hint = tr("Maintenance states are hidden because a selected block "
                      "does not use PM. ") + hint
        self.state_hint.setText(hint)
        self.state_hint.setVisible(True)

    def _clear_state_checks(self) -> None:
        while self.state_grid.count():
            item = self.state_grid.takeAt(0)
            if item is not None:
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
        self.state_checks = {}

    def _state_options(self, kind: ElementKind, refs: list[ElementRef],
                       mode: BreakpointMode,
                       selected: tuple[str, ...]
                       ) -> tuple[list[tuple[str, str]], set[str]]:
        pairs = state_pairs(kind)
        if kind is not ElementKind.BLOCK or not self._state_policy:
            return pairs, set()
        unavailable = [self._state_policy.get(ref.key, frozenset())
                       for ref in refs]
        if not unavailable:
            return pairs, set()
        if mode is BreakpointMode.ALL_STATE:
            hidden = set().union(*unavailable)
        else:
            hidden = set(unavailable[0]).intersection(*unavailable[1:])
        hidden -= set(selected)
        if not hidden:
            return pairs, set()
        return ([(label, token) for label, token in pairs
                 if token not in hidden], hidden)

    def _build_state_checks(self, pairs: list[tuple[str, str]],
                            selected: tuple[str, ...]) -> None:
        self._clear_state_checks()
        for index, (label, token) in enumerate(pairs):
            box = QCheckBox(label)
            if token == "Failed":
                box.setToolTip(tr(
                    "Shortcut for Failed, in repair and Repair hold. "
                    "Done is a separate state."))
            box.setChecked(token in selected)
            box.toggled.connect(self._state_changed)
            self.state_grid.addWidget(box, index // 2, index % 2)
            self.state_checks[token] = box
        self._last_states = self.selected_states()
        self._apply_tab_order()

    def _apply_tab_order(self) -> None:
        """States come before Ignore first and the buttons in the tab chain."""
        chain: list[QWidget] = [self.name_edit, self.enabled_box]
        if self._multi:
            chain += [self.targets_list, self.target_add_combo,
                      self.target_add_button, self.target_remove_button]
        else:
            chain += [self.element_combo, self.multi_button]
        chain += [self.mode_combo, *self.state_checks.values(),
                  self.ignore_spin]
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok is not None:
            chain.append(ok)
        for previous, following in pairwise(chain):
            QWidget.setTabOrder(previous, following)

    def _state_changed(self, _checked: bool = False) -> None:
        self._last_states = self.selected_states()

    def selected_states(self) -> tuple[str, ...]:
        return tuple(token for token in self.state_checks
                     if self.state_checks[token].isChecked())

    def select_states(self, states: tuple[str, ...]) -> None:
        """Check exactly `states`; used by tests and restored edits."""
        for token, box in self.state_checks.items():
            box.setChecked(token in states)
        self._last_states = self.selected_states()

    def _accept(self) -> None:
        refs = self._targets()
        mode = BreakpointMode(str(self.mode_combo.currentData()))
        states = self.selected_states() if refs else ()
        state = states[0] if states else ""
        spec = BreakpointSpec(
            id=(self._spec.id if self._spec is not None else uuid4().hex),
            name=self.name_edit.text().strip(),
            enabled=self.enabled_box.isChecked(),
            mode=mode, targets=tuple(refs), state=state, states=states,
            ignore_first=self.ignore_spin.value())
        error = validate_spec(spec)
        if error:
            self.error.setText(tr(error))
            return
        self._result = spec
        self.accept()

    def result_spec(self) -> BreakpointSpec | None:
        return getattr(self, "_result", None)
