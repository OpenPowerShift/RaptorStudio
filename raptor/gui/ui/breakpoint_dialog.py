"""Breakpoint editor: Simple presets, Advanced expression workspace and Builder."""
from __future__ import annotations

import itertools
import json
import re
from collections import Counter
from typing import Any
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QMenu, QPushButton, QRadioButton, QScrollArea,
    QSizePolicy, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
    QWidgetAction,
)

from raptor.core.debug.breakpoints import (
    BreakpointMode, BreakpointSpec, compile_spec_log_parts, validate_spec,
)
from raptor.core.debug.expr import (
    ExpressionError, compile_expression, evaluate_expression, format_error,
    state_literal,
)
from raptor.core.debug.model_index import ModelIndex
from raptor.core.debug.refs import (
    ACTIVE_STATES, SYSTEM_COLOURS, ElementKind, ElementRef, canonical_state,
    state_help, state_labels,
)
from raptor.gui.i18n import tr
from raptor.gui.resources.design_tokens import active_colour, px
from raptor.gui.ui.breakpoint_labels import mode_label, state_pairs
from raptor.gui.ui.expr_builder import ExpressionBuilderPane, ref_call
from raptor.gui.ui.expr_editor import ExpressionEdit, state_swatch_icon
from raptor.gui.ui.modality import fit_dialog
from raptor.gui.ui.element_picker import searchable
from raptor.gui.widgets.hierarchy_picker import HierarchyTreePicker


def _kind_label(kind: ElementKind) -> str:
    return {
        ElementKind.BLOCK: tr("Block"),
        ElementKind.NODE: tr("Node"),
        ElementKind.EVENT: tr("Event"),
        ElementKind.HIER: tr("Hierarchy"),
        ElementKind.LINK: tr("Link"),
        ElementKind.RESOURCE: tr("Resource"),
        ElementKind.SPARE_POOL: tr("Spare pool"),
        ElementKind.PHASE: tr("Phase"),
    }.get(kind, kind.value)


def _num_text(value: float) -> str:
    f = float(value)
    if f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    return f"{f:.12g}"


class _RefPickDialog(QDialog):
    """Small searchable picker used when clicking a reference token."""

    def __init__(self, parent: QWidget, title: str, index: ModelIndex,
                 refs: list[ElementRef], current_key: tuple[str, int] | None,
                 *, prompt: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._refs = list(refs)
        lay = QVBoxLayout(self)
        prompt_label = QLabel(prompt or tr("Choose a reference:"))
        prompt_label.setWordWrap(True)
        prompt_label.setObjectName("SectionNote")
        lay.addWidget(prompt_label)
        self.combo = searchable(QComboBox())
        self.combo.setAccessibleName(title)
        for ref in self._refs:
            self.combo.addItem(index.label_for(ref), ref)
        if current_key is not None:
            for i, ref in enumerate(self._refs):
                if ref.key == current_key:
                    self.combo.setCurrentIndex(i)
                    break
        lay.addWidget(self.combo)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        fit_dialog(self, 460, 130)

    def selected(self) -> ElementRef | None:
        return self.combo.currentData()


def _fit_stack(stack: QStackedWidget) -> None:
    """Size a stacked widget to its current page, not its largest one: a
    short Simple preset otherwise leaves a gap the height of the tallest."""
    current = stack.currentWidget()
    for i in range(stack.count()):
        page = stack.widget(i)
        if page is None:
            continue
        policy = (QSizePolicy.Policy.Preferred if page is current
                  else QSizePolicy.Policy.Ignored)
        page.setSizePolicy(policy, policy)
        page.adjustSize()
    stack.adjustSize()


class BreakpointDialog(QDialog):
    """Create or edit one breakpoint (Simple or Advanced)."""

    def __init__(  # noqa: PLR0915
            self, parent: QWidget, *, spec: BreakpointSpec | None = None,
            targets: list[ElementRef] | None = None,
            all_refs: list[ElementRef] | None = None,
            state_policy: dict[tuple[str, int], frozenset[str]]
            | None = None):
        super().__init__(parent)
        if spec is not None:
            self.setWindowTitle("Edit breakpoint")
        else:
            self.setWindowTitle("New breakpoint")
        self.setMinimumWidth(px(620))
        self._spec = spec
        self._index: ModelIndex | None = None
        self._capacity = False
        self._show_ref_callback = None
        self._context_provider = None
        self._paused_text = ""
        self._units = ""
        self._display_unit = None
        self._current_time_native = 0.0
        self._current_run = 1
        self._num_runs = 1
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
        self._simple_initialized = False
        self._last_simple_expression = ""
        self._mode_switching = False
        self._state_hint_hidden: set[str] = set()

        root = QVBoxLayout(self)
        self._scroll_area = QScrollArea()
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        outer = QVBoxLayout(content)
        outer.setContentsMargins(0, 0, 0, 0)
        self._scroll_area.setWidget(content)
        root.addWidget(self._scroll_area, 1)
        top = QFormLayout()
        self.name_edit = QLineEdit(spec.name if spec is not None else "")
        self.name_edit.setPlaceholderText(
            "Optional; empty shows the condition")
        #: The number of a new rule's default name ("Breakpoint 3"), or
        #: None once the rule exists or the user typed a name of their own.
        self._auto_name_number: int | None = None
        top.addRow("Name:", self.name_edit)
        self.enabled_box = QCheckBox("Enabled")
        self.enabled_box.setChecked(spec.enabled if spec is not None else True)
        top.addRow("", self.enabled_box)
        outer.addLayout(top)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Condition:", self))
        self.simple_radio = QRadioButton("Simple")
        self.advanced_radio = QRadioButton("Advanced")
        self.simple_radio.setToolTip(
            "Build the condition from lists: pick an element and a state")
        self.advanced_radio.setToolTip(
            "Type the condition as an expression, for example "
            "system.color == \"Red\"")
        self._mode_group = QButtonGroup(self)
        self._mode_group.addButton(self.simple_radio)
        self._mode_group.addButton(self.advanced_radio)
        self.simple_radio.setChecked(True)
        mode_row.addWidget(self.simple_radio)
        mode_row.addWidget(self.advanced_radio)
        mode_row.addStretch(1)
        outer.addLayout(mode_row)

        self.stack = QStackedWidget()
        self._build_simple_page(initial, spec)
        self._build_advanced_page()
        outer.addWidget(self.stack, 1)
        # Simple is far shorter than the Advanced editor: size to the page,
        # and in Simple put the spare height below the policy rows instead
        # of as a gap inside the condition (Advanced's editor takes it).
        self._outer_layout = outer
        self.stack.currentChanged.connect(lambda _i: self._fit_condition())

        # Shared action / firing policy controls.
        self._build_policy_controls(outer, spec)

        self.error = QLabel("", self)
        self.error.setWordWrap(True)
        self.error.setStyleSheet(f"color: {active_colour()['stop']};")
        outer.addWidget(self.error)
        outer.addStretch(0)
        self._fit_condition()

        ev = QHBoxLayout()
        self.evaluate_button = QPushButton("Evaluate now")
        self.evaluate_button.setToolTip(
            "Preview this condition at the current paused position")
        self.evaluate_button.clicked.connect(self._evaluate_now)
        ev.addWidget(self.evaluate_button)
        self.evaluate_label = QLabel("", self)
        self.evaluate_label.setObjectName("SectionNote")
        self.evaluate_label.setWordWrap(True)
        ev.addWidget(self.evaluate_label, 1)
        root.addLayout(ev)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        self.buttons = buttons
        from raptor.gui.ui.dialog_help import add_help_to_box
        help_btn = add_help_to_box(self, buttons)
        try:
            help_btn.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        help_btn.clicked.connect(self._open_help)
        help_btn.setToolTip("Open Expression help (F1 does the same)")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)

        self.mode_combo.currentIndexChanged.connect(self._refresh_states)
        self.element_combo.currentIndexChanged.connect(self._refresh_states)
        self.preset_combo.currentIndexChanged.connect(self._preset_changed)
        self.simple_radio.toggled.connect(self._on_simple_toggled)
        self.advanced_radio.toggled.connect(self._on_advanced_toggled)
        self.expr_edit.validation_changed.connect(self._expr_validated)
        self.expr_edit.cursorPositionChanged.connect(self._sync_expr_position)
        self.expr_edit.token_clicked.connect(self._edit_token)
        self.expr_edit.help_requested.connect(self._open_help)
        self.builder_button.toggled.connect(self._toggle_builder)
        self.builder_pane.insert_field.connect(self._insert_at_cursor)
        self.builder_pane.insert_condition.connect(self._insert_condition)
        self.builder_pane.help_requested.connect(self._open_help)
        self.insert_ref_button.clicked.connect(self._insert_reference)
        self.options_button.clicked.connect(self._show_options)
        self.help_button.clicked.connect(self._open_help)

        self.time_spin.valueChanged.connect(lambda _v: self._refresh_preset_note())
        self.run_spin.valueChanged.connect(lambda _v: self._refresh_preset_note())
        self._sync_mode()
        self._refresh_states()
        self._preset_changed()
        self._sync_policy_note()
        self._apply_tab_order()
        self._load_initial_mode(spec)
        self._sync_evaluate_button()
        fit_dialog(self, 780, 680)

    # -- configuration from the main window ----------------------------
    def configure(self, *, index: ModelIndex | None = None,
                  capacity_analysis: bool | None = None,
                  show_ref_callback=None, context_provider=None,
                  paused_text: str = "", units: str = "",
                  display_unit: Any = None, current_time: float = 0.0,
                  current_run: int = 1, num_runs: int = 1) -> None:
        self._index = index
        self._capacity = bool(index.capacity_analysis if index is not None
                              and capacity_analysis is None
                              else capacity_analysis)
        self._show_ref_callback = show_ref_callback
        self._context_provider = context_provider
        self._paused_text = paused_text
        self._units = units
        self._display_unit = display_unit
        self._current_time_native = float(current_time)
        self._current_run = int(current_run)
        self._num_runs = max(1, int(num_runs))
        self.expr_edit.set_context(index, self._capacity)
        self.expr_edit.set_state_policy(self._state_policy)
        self.builder_pane.set_context(index, self._capacity)
        self._populate_preset_targets()
        # Runs past the configured trials never happen: cap the fields at
        # the trial count (a saved rule beyond it keeps its value, and the
        # validation gate reports it).
        for spin in (self.run_from_spin, self.run_to_spin):
            spin.setMaximum(max(self._num_runs, spin.value()))
            spin.setToolTip(tr("This model runs {n} trial(s)").format(
                n=self._num_runs))
        self._sync_time_unit()
        self._sync_message_placeholder()
        if not getattr(self, "_placeholder_follows_element", False):
            self._placeholder_follows_element = True
            self.element_combo.currentIndexChanged.connect(
                self._sync_message_placeholder)
        self._sync_evaluate_button()
        self._refresh_specified_mode()
        self._refresh_preset_note()
        self._apply_tab_order()

    def _set_mode_radio(self, mode: str) -> None:
        """Select the editor mode without firing the user-switch callback."""
        self._mode_switching = True
        try:
            for radio in (self.simple_radio, self.advanced_radio):
                radio.blockSignals(True)
            if mode == "advanced":
                self.advanced_radio.setChecked(True)
                self.stack.setCurrentWidget(self.advanced_page)
            else:
                self.simple_radio.setChecked(True)
                self.stack.setCurrentWidget(self.simple_page)
        finally:
            for radio in (self.simple_radio, self.advanced_radio):
                radio.blockSignals(False)
            self._mode_switching = False

    def _refresh_specified_mode(self) -> None:
        if self._spec is None:
            return
        if self._spec.computed:
            if self._spec.source_mode == "simple" and self._spec.simple_state:
                if self._restore_simple_state(self._spec.simple_state):
                    self._last_simple_expression = self._spec.expression.strip()
                    self._set_mode_radio("simple")
                    return
            if self._spec.source_mode == "simple" and self._load_simple_from_expression(
                    self._spec.expression):
                self._last_simple_expression = self._spec.expression.strip()
                self._set_mode_radio("simple")
            else:
                self._set_mode_radio("advanced")
                self.expr_edit.set_expression(self._spec.expression)
                if self._spec.compiled is not None:
                    self._expr_validated(True, "")
                elif self._spec.issue:
                    self.expr_edit.set_validation(
                        ExpressionError(self._spec.issue, 0, 0))
                    self._expr_validated(False, self._spec.issue)

    def _capture_simple_state(self) -> dict:  # noqa: C901
        preset = self._current_preset()
        state: dict[str, Any] = {"preset": preset}
        if preset == "element":
            state.update({
                "mode": str(self.mode_combo.currentData() or ""),
                "states": list(self.selected_states()),
            })
        elif preset == "system_colour":
            state["value"] = self.system_colour_combo.currentData()
        elif preset == "time":
            from raptor.core.units_conv import display_to_native
            value = float(self.time_spin.value())
            state["native"] = (display_to_native(value, self._units or "time",
                                                 self._display_unit)
                               if self._units else value)
        elif preset == "run":
            state["run"] = int(self.run_spin.value())
        elif preset == "resource":
            ref = self.resource_combo.currentData()
            state.update({
                "target": ref.id if ref is not None else None,
                "name": ref.name if ref is not None else "",
                "field": self.resource_field_combo.currentData(),
                "op": self.resource_op_combo.currentData(),
                "value": self.resource_value_edit.text(),
            })
        elif preset == "spare":
            ref = self.spare_combo.currentData()
            state.update({
                "target": ref.id if ref is not None else None,
                "name": ref.name if ref is not None else "",
                "field": self.spare_field_combo.currentData(),
                "op": self.spare_op_combo.currentData(),
                "value": self.spare_value_edit.text(),
            })
        elif preset == "phase":
            state["phase"] = self.phase_combo.currentData()
        elif preset == "hier_failed":
            ref = self.hier_failed_combo.currentData()
            state.update({
                "target": ref.id if ref is not None else None,
                "name": ref.name if ref is not None else "",
                "op": self.hier_failed_op.currentData(),
                "count": int(self.hier_failed_spin.value()),
            })
        elif preset == "hier_active":
            ref = self.hier_active_combo.currentData()
            state.update({
                "target": ref.id if ref is not None else None,
                "name": ref.name if ref is not None else "",
                "state": self.hier_active_state_combo.currentData(),
            })
        elif preset == "capacity_lost":
            state.update({
                "metric": self.capacity_metric_combo.currentData(),
                "op": self.capacity_op_combo.currentData(),
                "value": self.capacity_value_edit.text(),
            })
        return state

    def _select_combo_ref(self, combo: QComboBox | HierarchyTreePicker, target_id,
                          name: str = "") -> None:
        for i in range(combo.count()):
            ref = combo.itemData(i)
            if target_id is not None and isinstance(ref, ElementRef) \
                    and ref.id == target_id:
                combo.setCurrentIndex(i)
                return
        if name:
            for i in range(combo.count()):
                ref = combo.itemData(i)
                if isinstance(ref, ElementRef) and ref.name == name:
                    combo.setCurrentIndex(i)
                    return

    def _restore_simple_state(self, state: dict) -> bool:  # noqa: C901, PLR0912, PLR0915
        if self._index is None:
            return False
        preset = str(state.get("preset") or "")
        keys = ["element", "system_colour", "time", "run", "resource",
                "spare", "phase", "hier_failed", "hier_active",
                "capacity_lost"]
        if preset not in keys:
            return False
        if preset == "capacity_lost" and not self._capacity:
            return False
        self.preset_combo.blockSignals(True)
        self.preset_combo.setCurrentIndex(self.preset_combo.findData(preset))
        self.preset_combo.blockSignals(False)
        self._preset_changed()
        if preset == "element":
            mode = str(state.get("mode") or "")
            i = self.mode_combo.findData(mode)
            if i >= 0:
                self.mode_combo.setCurrentIndex(i)
            self._refresh_states()
            states = tuple(str(x) for x in state.get("states") or ())
            if states:
                self.select_states(states)
        elif preset == "system_colour":
            i = self.system_colour_combo.findData(state.get("value"))
            if i >= 0:
                self.system_colour_combo.setCurrentIndex(i)
        elif preset == "time":
            from raptor.core.units_conv import native_to_display
            native = float(state.get("native", 100.0))
            value = (native_to_display(native, self._units or "time",
                                       self._display_unit)
                     if self._units else native)
            self.time_spin.setValue(float(value))
        elif preset == "run":
            self.run_spin.setValue(int(state.get("run", 2)))
        elif preset == "resource":
            self._select_combo_ref(self.resource_combo, state.get("target"),
                                   str(state.get("name") or ""))
            i = self.resource_field_combo.findData(state.get("field"))
            if i >= 0:
                self.resource_field_combo.setCurrentIndex(i)
            i = self.resource_op_combo.findData(state.get("op"))
            if i >= 0:
                self.resource_op_combo.setCurrentIndex(i)
            self.resource_value_edit.setText(str(state.get("value", "0")))
        elif preset == "spare":
            self._select_combo_ref(self.spare_combo, state.get("target"),
                                   str(state.get("name") or ""))
            i = self.spare_field_combo.findData(state.get("field"))
            if i >= 0:
                self.spare_field_combo.setCurrentIndex(i)
            i = self.spare_op_combo.findData(state.get("op"))
            if i >= 0:
                self.spare_op_combo.setCurrentIndex(i)
            self.spare_value_edit.setText(str(state.get("value", "0")))
        elif preset == "phase":
            i = self.phase_combo.findData(state.get("phase"))
            if i >= 0:
                self.phase_combo.setCurrentIndex(i)
        elif preset == "hier_failed":
            self._select_combo_ref(self.hier_failed_combo,
                                   state.get("target"),
                                   str(state.get("name") or ""))
            i = self.hier_failed_op.findData(state.get("op"))
            if i >= 0:
                self.hier_failed_op.setCurrentIndex(i)
            self.hier_failed_spin.setValue(int(state.get("count", 1)))
        elif preset == "hier_active":
            self._select_combo_ref(self.hier_active_combo,
                                   state.get("target"),
                                   str(state.get("name") or ""))
            i = self.hier_active_state_combo.findData(state.get("state"))
            if i >= 0:
                self.hier_active_state_combo.setCurrentIndex(i)
        elif preset == "capacity_lost":
            i = self.capacity_metric_combo.findData(state.get("metric"))
            if i >= 0:
                self.capacity_metric_combo.setCurrentIndex(i)
            i = self.capacity_op_combo.findData(state.get("op"))
            if i >= 0:
                self.capacity_op_combo.setCurrentIndex(i)
            self.capacity_value_edit.setText(str(state.get("value", "0")))
        return True

    def _load_initial_mode(self, spec: BreakpointSpec | None) -> None:
        if spec is not None and spec.computed and self._index is None:
            self._set_mode_radio("advanced")
            self.expr_edit.set_expression(spec.expression)

    # -- shared policy controls ----------------------------------------
    def _build_policy_controls(self, outer, spec: BreakpointSpec | None) -> None:  # noqa: C901, PLR0912, PLR0915
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        row = 0
        grid.addWidget(QLabel("When matched:", self), row, 0)
        self.pause_radio = QRadioButton("Pause the run")
        self.log_radio = QRadioButton("Write a log message")
        self.log_pause_radio = QRadioButton("Write a message and pause")
        self.pause_radio.setToolTip(
            "Stop the simulation when the condition is met")
        self.log_radio.setToolTip(
            "Do not stop: write a line to the Live Log and carry on "
            "(a logpoint)")
        self.log_pause_radio.setToolTip(
            "Write a line to the Live Log, then stop the simulation")
        self._action_group = QButtonGroup(self)
        self._action_group.addButton(self.pause_radio)
        self._action_group.addButton(self.log_radio)
        self._action_group.addButton(self.log_pause_radio)
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.addWidget(self.pause_radio)
        action_row.addWidget(self.log_radio)
        action_row.addWidget(self.log_pause_radio)
        action_row.addStretch(1)
        aw = QWidget()
        aw.setLayout(action_row)
        grid.addWidget(aw, row, 1, 1, 4)
        row += 1
        self.message_label = QLabel("Message:")
        self.message_edit = QLineEdit(
            spec.message if spec is not None else "")
        self.message_edit.setPlaceholderText(
            'Pump_A entered {block("Pump_A").state} at t={time}')
        self.message_edit.setAccessibleName("Log message")
        self.message_edit.setToolTip(
            "Text in { } is worked out when the message is written: any "
            "value an expression can give, e.g. {time}, {run}, "
            '{block("Pump_A").state}, {system.color} or {capacity.lost}. '
            "Left empty, the grey example is used; Tab puts it in the box "
            "to edit")
        # Tab in an empty message takes the grey example as the text, so
        # it can be edited rather than retyped.
        self.message_edit.installEventFilter(self)
        msg_row = QHBoxLayout()
        msg_row.setContentsMargins(0, 0, 0, 0)
        msg_row.addWidget(self.message_edit, 1)
        self.message_insert_button = QPushButton(tr("Insert value"))
        self.message_insert_button.setToolTip(
            "Insert a value into the message: time, run, an element's "
            "state, the system colour, the phase, capacity …")
        self.message_insert_menu = QMenu(self.message_insert_button)
        self.message_insert_menu.aboutToShow.connect(
            self._fill_message_insert_menu)
        self.message_insert_button.setMenu(self.message_insert_menu)
        msg_row.addWidget(self.message_insert_button)
        mw = QWidget()
        mw.setLayout(msg_row)
        grid.addWidget(self.message_label, row, 0)
        grid.addWidget(mw, row, 1, 1, 4)
        self.message_row = mw
        row += 1
        self.message_error = QLabel("", self)
        self.message_error.setWordWrap(True)
        self.message_error.setStyleSheet(
            f"color: {active_colour()['stop']};")
        self.message_error.setVisible(False)
        self.message_error.setAccessibleName("Log message validation")
        grid.addWidget(self.message_error, row, 1, 1, 4)
        row += 1
        grid.addWidget(QLabel("Trigger:", self), row, 0)
        self.fire_combo = QComboBox()
        self.fire_combo.addItem("When it becomes true (rising edge)",
                                "rising_edge")
        self.fire_combo.addItem("Every entry while it stays true", "level")
        self.fire_combo.setAccessibleName("Breakpoint trigger")
        self.fire_combo.setToolTip(
            "When it becomes true: act once each time the condition "
            "changes from false to true.\nEvery entry while it stays true: "
            "act again at every step for as long as it is true.")
        grid.addWidget(self.fire_combo, row, 1, 1, 4)
        row += 1
        grid.addWidget(QLabel("Runs:", self), row, 0)
        self.runs_combo = QComboBox()
        self.runs_combo.addItem("All runs", "all")
        self.runs_combo.addItem("Only run…", "only")
        self.runs_combo.addItem("From run…", "from")
        self.runs_combo.addItem("Up to run…", "upto")
        self.runs_combo.addItem("Runs … to …", "range")
        self.runs_combo.setAccessibleName("Breakpoint run scope")
        self.runs_combo.setToolTip(
            "Which simulation runs (trials) this condition is checked in")
        self.run_from_spin = QSpinBox()
        self.run_from_spin.setRange(1, 1_000_000)
        self.run_from_spin.setAccessibleName("Run scope from")
        self.run_to_spin = QSpinBox()
        self.run_to_spin.setRange(1, 1_000_000)
        self.run_to_spin.setAccessibleName("Run scope to")
        self.run_to_label = QLabel("to")
        runs_row = QHBoxLayout()
        runs_row.setContentsMargins(0, 0, 0, 0)
        runs_row.addWidget(self.runs_combo)
        runs_row.addWidget(self.run_from_spin)
        runs_row.addWidget(self.run_to_label)
        runs_row.addWidget(self.run_to_spin)
        runs_row.addStretch(1)
        rw = QWidget()
        rw.setLayout(runs_row)
        grid.addWidget(rw, row, 1, 1, 4)
        row += 1
        grid.addWidget(QLabel("Hit policy:", self), row, 0)
        self.ignore_spin = QSpinBox()
        self.ignore_spin.setRange(0, 1_000_000)
        self.ignore_spin.setToolTip(
            "Skip the first N matches; later matches are still eligible")
        self.ignore_spin.setAccessibleName("Ignore first matches")
        self.ignore_label = QLabel("Ignore first matches", self)
        policy_row1 = QHBoxLayout()
        policy_row1.setContentsMargins(0, 0, 0, 0)
        policy_row1.addWidget(self.ignore_spin)
        policy_row1.addWidget(self.ignore_label)
        policy_row1.addStretch(1)
        pw1 = QWidget()
        pw1.setLayout(policy_row1)
        grid.addWidget(pw1, row, 1, 1, 4)
        row += 1
        self.every_box = QCheckBox("Then act on every")
        self.every_box.setToolTip(
            "After the ignored matches, act only on every Nth match")
        self.every_spin = QSpinBox()
        self.every_spin.setRange(1, 1_000_000)
        self.every_spin.setValue(1)
        self.every_spin.setAccessibleName("Every Nth match")
        self.every_tail = QLabel("match after that (1 = every match)", self)
        policy_row2 = QHBoxLayout()
        policy_row2.setContentsMargins(0, 0, 0, 0)
        policy_row2.addWidget(self.every_box)
        policy_row2.addWidget(self.every_spin)
        policy_row2.addWidget(self.every_tail)
        policy_row2.addStretch(1)
        pw2 = QWidget()
        pw2.setLayout(policy_row2)
        grid.addWidget(pw2, row, 1, 1, 4)
        row += 1
        grid.addWidget(QLabel("Check timing:", self), row, 0)
        self.timing_combo = QComboBox()
        self.timing_combo.addItem("After every scheduler entry", "entry")
        self.timing_combo.addItem("End of each time instant", "instant")
        self.timing_combo.setAccessibleName("Breakpoint check timing")
        self.timing_combo.setToolTip(
            "After every scheduler entry: check after each batch of "
            "events.\nEnd of each time instant: wait until everything "
            "that happens at the same simulated time has finished.")
        grid.addWidget(self.timing_combo, row, 1, 1, 4)
        row += 1
        self.policy_note = QLabel("", self)
        self.policy_note.setObjectName("SectionNote")
        self.policy_note.setWordWrap(True)
        grid.addWidget(self.policy_note, row, 0, 1, 5)
        outer.addLayout(grid)

        # Initial values from the edited spec.
        if spec is not None:
            if spec.action == "log":
                self.log_radio.setChecked(True)
            elif spec.action == "log_pause":
                self.log_pause_radio.setChecked(True)
            else:
                self.pause_radio.setChecked(True)
            self.message_edit.setText(spec.message or "")
            fi = self.fire_combo.findData(spec.fire_on)
            if fi >= 0:
                self.fire_combo.setCurrentIndex(fi)
            if spec.run_from is not None and spec.run_to is not None \
                    and spec.run_from != spec.run_to:
                self.runs_combo.setCurrentIndex(
                    self.runs_combo.findData("range"))
                self.run_from_spin.setValue(int(spec.run_from))
                self.run_to_spin.setValue(int(spec.run_to))
            elif spec.run_from is not None and spec.run_to is not None:
                self.runs_combo.setCurrentIndex(
                    self.runs_combo.findData("only"))
                self.run_from_spin.setValue(int(spec.run_from))
                self.run_to_spin.setValue(int(spec.run_to))
            elif spec.run_from is not None:
                self.runs_combo.setCurrentIndex(
                    self.runs_combo.findData("from"))
                self.run_from_spin.setValue(int(spec.run_from))
            elif spec.run_to is not None:
                self.runs_combo.setCurrentIndex(
                    self.runs_combo.findData("upto"))
                self.run_to_spin.setValue(int(spec.run_to))
            else:
                self.run_from_spin.setValue(1)
                self.run_to_spin.setValue(2)
            self.ignore_spin.setValue(int(spec.ignore_first))
            if int(spec.every_n) > 1:
                self.every_box.setChecked(True)
                self.every_spin.setValue(int(spec.every_n))
            else:
                self.every_spin.setValue(1)
            ti = self.timing_combo.findData(spec.timing)
            if ti >= 0:
                self.timing_combo.setCurrentIndex(ti)
        else:
            self.pause_radio.setChecked(True)
            self.run_to_spin.setValue(2)
        self._runs_sync()
        self._action_sync()
        for sig in (self.log_radio.toggled, self.log_pause_radio.toggled,
                    self.fire_combo.currentIndexChanged,
                    self.runs_combo.currentIndexChanged,
                    self.ignore_spin.valueChanged,
                    self.every_box.toggled, self.every_spin.valueChanged,
                    self.timing_combo.currentIndexChanged):
            sig.connect(self._sync_policy_note)
        self.runs_combo.currentIndexChanged.connect(self._runs_sync)
        self.log_radio.toggled.connect(self._action_sync)
        self.log_pause_radio.toggled.connect(self._action_sync)
        self.message_edit.textChanged.connect(self._validate_message_field)
        self.fire_combo.currentIndexChanged.connect(self._update_state_hint)
        self.every_box.toggled.connect(
            lambda checked: self.every_spin.setEnabled(bool(checked)))

    def _runs_sync(self) -> None:
        mode = str(self.runs_combo.currentData() or "all")
        self.run_from_spin.setVisible(mode in ("only", "range", "from"))
        self.run_to_spin.setVisible(mode in ("range", "upto"))
        self.run_to_label.setVisible(mode == "range")

    def set_default_name(self, number: int) -> None:
        """A new rule's name: "Breakpoint N" (or "Logpoint N"), selected
        so typing replaces it."""
        self._auto_name_number = int(number)
        self.name_edit.setText(self._auto_name())
        self.name_edit.selectAll()

    def _auto_name(self) -> str:
        word = "Logpoint" if self.log_radio.isChecked() else "Breakpoint"
        return f"{tr(word)} {self._auto_name_number}"

    def _writes_message(self) -> bool:
        return self.log_radio.isChecked() or self.log_pause_radio.isChecked()

    def _message_values(self) -> list[tuple[str, str]]:
        """(menu text, {placeholder}) pairs for the message's Insert menu:
        the run's position, the rule's elements, the system, and capacity
        when Capacity Analysis is on."""
        out = [(tr("Time"), "{time}"), (tr("Run"), "{run}"),
               (tr("Event count"), "{event_count}")]
        idx = self._index
        refs: list[ElementRef] = []
        compiled = self.expr_edit.compiled if hasattr(self, "expr_edit") \
            else None
        if compiled is not None:
            refs = [r for r in compiled.targets()
                    if r.kind in (ElementKind.BLOCK, ElementKind.NODE,
                                  ElementKind.EVENT, ElementKind.HIER,
                                  ElementKind.LINK)]
        if not refs and hasattr(self, "element_combo"):
            refs = self._targets()
        if idx is not None:
            for ref in refs[:6]:
                out.append((tr("{name} state").format(name=ref.label()),
                            "{" + ref_call(ref, idx) + ".state}"))
        out.append((tr("System colour"), "{system.color}"))
        if idx is not None and getattr(idx, "phases", None):
            out.append((tr("Phase name"), "{phase.name}"))
        if self._capacity:
            out += [(tr("Capacity: flow lost"), "{capacity.lost}"),
                    (tr("Capacity: flow"), "{capacity.flow}"),
                    (tr("Capacity: capacity"), "{capacity.capacity}")]
        return out

    def _fill_message_insert_menu(self) -> None:
        menu = self.message_insert_menu
        menu.clear()
        for text, placeholder in self._message_values():
            act = menu.addAction(f"{text}    {placeholder}")
            act.triggered.connect(
                lambda _c=False, p=placeholder: self._insert_message_value(p))

    def _insert_message_value(self, placeholder: str) -> None:
        self.message_edit.insert(placeholder)
        self.message_edit.setFocus()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        from PySide6.QtCore import QEvent
        if obj is getattr(self, "message_edit", None) \
                and event.type() == QEvent.Type.KeyPress \
                and event.key() == Qt.Key.Key_Tab \
                and not event.modifiers() \
                and not self.message_edit.text() \
                and self.message_edit.placeholderText():
            # The grey example becomes the message, ready to edit.
            self.message_edit.setText(self.message_edit.placeholderText())
            self.message_edit.end(False)
            return True
        return super().eventFilter(obj, event)

    def _action_sync(self) -> None:
        is_log = self._writes_message()
        if self._auto_name_number is not None and \
                self.name_edit.text().strip() in (
                    f"{tr('Breakpoint')} {self._auto_name_number}",
                    f"{tr('Logpoint')} {self._auto_name_number}"):
            # Still the default name: it follows what the rule does.
            self.name_edit.setText(self._auto_name())
        self.message_label.setVisible(is_log)
        self.message_row.setVisible(is_log)
        if hasattr(self, "message_error"):
            self.message_error.setVisible(
                is_log and bool(self.message_error.text()))
        self._sync_policy_note()
        self._validate_message_field()
        self._update_state_hint()

    def _policy_values(self) -> dict:
        runs_mode = str(self.runs_combo.currentData() or "all")
        run_from = run_to = None
        if runs_mode == "only":
            run_from = run_to = int(self.run_from_spin.value())
        elif runs_mode == "from":
            run_from = int(self.run_from_spin.value())
            run_to = None
        elif runs_mode == "upto":
            run_from = None
            run_to = int(self.run_to_spin.value())
        elif runs_mode == "range":
            run_from = int(self.run_from_spin.value())
            run_to = int(self.run_to_spin.value())
        return {
            "action": ("log" if self.log_radio.isChecked() else
                       "log_pause" if self.log_pause_radio.isChecked()
                       else "pause"),
            "message": self._message_text(),
            "fire_on": str(self.fire_combo.currentData() or "rising_edge"),
            "run_from": run_from,
            "run_to": run_to,
            "every_n": int(self.every_spin.value())
            if self.every_box.isChecked() else 1,
            "timing": str(self.timing_combo.currentData() or "entry"),
        }

    # -- Simple page ---------------------------------------------------
    def _build_simple_page(  # noqa: C901, PLR0912, PLR0915
            self, initial: list[ElementRef],
            spec: BreakpointSpec | None) -> None:
        self.simple_page = QWidget()
        lay = QVBoxLayout(self.simple_page)
        lay.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        self._form = form
        self.preset_combo = QComboBox()
        self.preset_combo.setAccessibleName("Condition preset")
        for label, key in (
                (tr("Element condition"), "element"),
                (tr("System colour becomes"), "system_colour"),
                (tr("Time reaches"), "time"),
                (tr("Run starts"), "run"),
                (tr("Resource condition"), "resource"),
                (tr("Spare pool condition"), "spare"),
                (tr("Phase becomes"), "phase"),
                (tr("Hierarchy failed blocks reaches"), "hier_failed"),
                (tr("Hierarchy active state becomes"), "hier_active"),
                (tr("Capacity lost above"), "capacity_lost")):
            self.preset_combo.addItem(label, key)
        form.addRow("Preset:", self.preset_combo)

        # Element picker (existing API kept for tests and Simple builder).
        self.element_combo = searchable(QComboBox())
        self.element_combo.setAccessibleName(tr("Breakpoint element"))
        self.element_combo.setAccessibleDescription(tr("Element to watch"))
        self.element_combo.addItem("Choose an element…", None)
        for ref in self._all_refs:
            self.element_combo.addItem(self._ref_text(ref), ref)
        self.element_row = QWidget()
        element_lay = QHBoxLayout(self.element_row)
        element_lay.setContentsMargins(0, 0, 0, 0)
        element_lay.addWidget(self.element_combo, 1)
        self.multi_button = QPushButton("Use several…")
        self.multi_button.clicked.connect(self._switch_to_multi)
        element_lay.addWidget(self.multi_button)
        self._element_form_label = QLabel("Element:")
        form.addRow(self._element_form_label, self.element_row)
        self._element_form_row = form.rowCount() - 1

        self._targets_form_label = QLabel("Selected:")
        self.targets_box = self._build_targets(initial)
        form.addRow(self._targets_form_label, self.targets_box)
        self._targets_form_row = form.rowCount() - 1
        self.targets_box.setVisible(self._multi)
        self._targets_form_label.setVisible(self._multi)
        self.element_combo.setVisible(not self._multi)
        self.element_row.setVisible(not self._multi)
        self._element_form_label.setVisible(not self._multi)
        if initial:
            self._select_ref(initial[0])
        else:
            self.element_combo.setCurrentIndex(0)

        self.mode_combo = self._build_mode_combo()
        self.mode_combo.setAccessibleName(tr("Breakpoint condition mode"))
        self.mode_combo.setAccessibleDescription(tr("Condition to watch"))
        if spec is not None and not spec.computed:
            self.mode_combo.setCurrentIndex(
                max(0, self.mode_combo.findData(spec.mode.value)))
        self._mode_form_label = QLabel("When:")
        form.addRow(self._mode_form_label, self.mode_combo)
        self._mode_form_row = form.rowCount() - 1

        self._states_form_label = QLabel("States:")
        self.state_box = QWidget()
        self.state_grid = QGridLayout(self.state_box)
        self.state_grid.setContentsMargins(0, 0, 0, 0)
        self.state_grid.setHorizontalSpacing(8)
        self.state_checks: dict[str, QCheckBox] = {}
        self.state_box.setAccessibleDescription(
            tr("Select one or more states to watch"))
        form.addRow(self._states_form_label, self.state_box)
        self._states_form_row = form.rowCount() - 1
        self.state_hint = QLabel("")
        self.state_hint.setObjectName("SectionNote")
        self.state_hint.setWordWrap(True)
        form.addRow("", self.state_hint)
        self._hint_form_row = form.rowCount() - 1

        # Preset-specific controls live in a stack.
        self.preset_stack = QStackedWidget()
        self.preset_stack.addWidget(QWidget())     # 0: element condition
        # System colour
        sys_page = QWidget()
        sl = QFormLayout(sys_page)
        sl.setContentsMargins(0, 0, 0, 0)
        self.system_colour_combo = QComboBox()
        self.system_colour_combo.setAccessibleName("System colour")
        for token in SYSTEM_COLOURS:
            self.system_colour_combo.addItem(token, token)
        self.system_colour_combo.setCurrentIndex(2)  # Red
        sl.addRow("System is:", self.system_colour_combo)
        self.preset_stack.addWidget(sys_page)
        # Time
        time_page = QWidget()
        tl = QFormLayout(time_page)
        tl.setContentsMargins(0, 0, 0, 0)
        self.time_spin = QDoubleSpinBox()
        self.time_spin.setDecimals(6)
        self.time_spin.setRange(0.0, 1e12)
        self.time_spin.setValue(100.0)
        self.time_spin.setAccessibleName("Time target")
        self.time_unit_label = QLabel(tr("time units"))
        tr_row = QHBoxLayout()
        tr_row.addWidget(self.time_spin, 1)
        tr_row.addWidget(self.time_unit_label)
        tw = QWidget()
        tw.setLayout(tr_row)
        tr_row.setContentsMargins(0, 0, 0, 0)
        tl.addRow("Time reaches:", tw)
        self.preset_stack.addWidget(time_page)
        # Run
        run_page = QWidget()
        rl = QFormLayout(run_page)
        rl.setContentsMargins(0, 0, 0, 0)
        self.run_spin = QSpinBox()
        self.run_spin.setRange(1, 1_000_000)
        self.run_spin.setValue(2)
        self.run_spin.setAccessibleName("Run number")
        rl.addRow("Run starts:", self.run_spin)
        self.preset_stack.addWidget(run_page)
        # Resource
        res_page = QWidget()
        rsl = QFormLayout(res_page)
        rsl.setContentsMargins(0, 0, 0, 0)
        self.resource_combo = searchable(QComboBox())
        self.resource_combo.setAccessibleName("Resource pool")
        self.resource_field_combo = QComboBox()
        self.resource_field_combo.setAccessibleName(tr("Resource field"))
        for fname, label in (("available", "Available"), ("busy", "Busy"),
                             ("waiting", "Waiting"),
                             ("emergency_orders", "Emergency orders")):
            self.resource_field_combo.addItem(label, fname)
        self.resource_op_combo = QComboBox()
        self.resource_op_combo.setAccessibleName(tr("Resource comparison"))
        for op in ("==", "!=", "<", "<=", ">", ">="):
            self.resource_op_combo.addItem(op, op)
        self.resource_op_combo.setCurrentText(">=")
        self.resource_value_edit = QLineEdit("1")
        self.resource_value_edit.setAccessibleName(tr("Resource value"))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.resource_combo, 1)
        row.addWidget(self.resource_field_combo)
        row.addWidget(self.resource_op_combo)
        row.addWidget(self.resource_value_edit)
        rw = QWidget()
        rw.setLayout(row)
        rsl.addRow("Resource:", rw)
        self.preset_stack.addWidget(res_page)
        # Spare pool
        sp_page = QWidget()
        spl = QFormLayout(sp_page)
        spl.setContentsMargins(0, 0, 0, 0)
        self.spare_combo = searchable(QComboBox())
        self.spare_combo.setAccessibleName("Spare pool")
        self.spare_field_combo = QComboBox()
        self.spare_field_combo.setAccessibleName(tr("Spare pool field"))
        self.spare_field_combo.addItem("Stock", "stock")
        self.spare_field_combo.addItem("On order", "on_order")
        self.spare_op_combo = QComboBox()
        self.spare_op_combo.setAccessibleName(tr("Spare pool comparison"))
        for op in ("==", "!=", "<", "<=", ">", ">="):
            self.spare_op_combo.addItem(op, op)
        self.spare_value_edit = QLineEdit("0")
        self.spare_value_edit.setAccessibleName(tr("Spare pool value"))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.spare_combo, 1)
        row.addWidget(self.spare_field_combo)
        row.addWidget(self.spare_op_combo)
        row.addWidget(self.spare_value_edit)
        spw = QWidget()
        spw.setLayout(row)
        spl.addRow("Spare pool:", spw)
        self.preset_stack.addWidget(sp_page)
        # Phase
        ph_page = QWidget()
        phl = QFormLayout(ph_page)
        phl.setContentsMargins(0, 0, 0, 0)
        self.phase_combo = searchable(QComboBox())
        self.phase_combo.setAccessibleName("Phase")
        phl.addRow("Current phase is:", self.phase_combo)
        self.preset_stack.addWidget(ph_page)
        # Hierarchy failed
        hf_page = QWidget()
        hfl = QFormLayout(hf_page)
        hfl.setContentsMargins(0, 0, 0, 0)
        self.hier_failed_combo = HierarchyTreePicker(home_text="")
        self.hier_failed_combo.setAccessibleName("Hierarchy")
        self.hier_failed_op = QComboBox()
        self.hier_failed_op.setAccessibleName(tr("Hierarchy failed comparison"))
        for op in (">=", "==", ">", "<=", "<"):
            self.hier_failed_op.addItem(op, op)
        self.hier_failed_spin = QSpinBox()
        self.hier_failed_spin.setAccessibleName(tr("Hierarchy failed count"))
        self.hier_failed_spin.setRange(0, 1_000_000)
        self.hier_failed_spin.setValue(1)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.hier_failed_combo, 1)
        row.addWidget(self.hier_failed_op)
        row.addWidget(self.hier_failed_spin)
        hfw = QWidget()
        hfw.setLayout(row)
        hfl.addRow("Hierarchy failed count:", hfw)
        self.preset_stack.addWidget(hf_page)
        # Hierarchy active
        ha_page = QWidget()
        hal = QFormLayout(ha_page)
        hal.setContentsMargins(0, 0, 0, 0)
        self.hier_active_combo = HierarchyTreePicker(home_text="")
        self.hier_active_combo.setAccessibleName("Hierarchy")
        self.hier_active_state_combo = QComboBox()
        self.hier_active_state_combo.setAccessibleName(tr("Hierarchy active state"))
        for token in ACTIVE_STATES:
            self.hier_active_state_combo.addItem(token, token)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.hier_active_combo, 1)
        row.addWidget(QLabel("is"))
        row.addWidget(self.hier_active_state_combo)
        haw = QWidget()
        haw.setLayout(row)
        hal.addRow("Hierarchy active state:", haw)
        self.preset_stack.addWidget(ha_page)
        # Capacity
        cap_page = QWidget()
        capl = QFormLayout(cap_page)
        capl.setContentsMargins(0, 0, 0, 0)
        self.capacity_metric_combo = QComboBox()
        self.capacity_metric_combo.setAccessibleName(tr("Capacity metric"))
        for label, key in (("Lost flow", "lost"), ("Flow", "flow"),
                           ("Capacity", "capacity")):
            self.capacity_metric_combo.addItem(label, key)
        self.capacity_op_combo = QComboBox()
        self.capacity_op_combo.setAccessibleName(tr("Capacity comparison"))
        for op in (">=", "==", ">", "<=", "<"):
            self.capacity_op_combo.addItem(op, op)
        self.capacity_value_edit = QLineEdit("0")
        self.capacity_value_edit.setAccessibleName(tr("Capacity value"))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.capacity_metric_combo)
        row.addWidget(self.capacity_op_combo)
        row.addWidget(self.capacity_value_edit)
        capw = QWidget()
        capw.setLayout(row)
        capl.addRow("Capacity:", capw)
        self.preset_stack.addWidget(cap_page)
        form.addRow("", self.preset_stack)
        self.preset_stack.currentChanged.connect(
            lambda _i: _fit_stack(self.preset_stack))
        _fit_stack(self.preset_stack)
        self.preset_note = QLabel("", self)
        self.preset_note.setObjectName("SectionNote")
        self.preset_note.setWordWrap(True)
        form.addRow("", self.preset_note)
        lay.addLayout(form)
        self.stack.addWidget(self.simple_page)

    def _populate_preset_targets(self) -> None:  # noqa: C901
        idx = self._index
        if idx is None:
            return
        for combo, kind in ((self.resource_combo, ElementKind.RESOURCE),
                            (self.spare_combo, ElementKind.SPARE_POOL)):
            combo.clear()
            for ref in idx.kind_refs(kind):
                combo.addItem(ref.label(), ref)
        for combo in (self.phase_combo,):
            combo.clear()
            for row in idx.phase_rows:
                combo.addItem(
                    f"{row['index']} — {row['name']}", row["index"])
        for picker in (self.hier_failed_combo, self.hier_active_combo):
            picker.clear()
            for ref in idx.kind_refs(ElementKind.HIER):
                picker.addItem(idx.label_for(ref), ref)
        # Disable Capacity preset when analysis is off.
        i = self.preset_combo.findData("capacity_lost")
        model = self.preset_combo.model()
        item = (model.item(i) if isinstance(model, QStandardItemModel)
                and i >= 0 else None)
        if item is not None:
            item.setEnabled(bool(self._capacity))
            if not self._capacity:
                item.setToolTip(
                    "Capacity Analysis is off — enable it in Project Settings")
        # A model with no phases has nothing for "Phase becomes" to watch.
        i = self.preset_combo.findData("phase")
        item = (model.item(i) if isinstance(model, QStandardItemModel)
                and i >= 0 else None)
        if item is not None:
            has_phases = bool(getattr(idx, "phases", None))
            item.setEnabled(has_phases)
            item.setToolTip("" if has_phases else
                            tr("This model has no phases"))
        self.run_spin.setMaximum(max(1, self._num_runs))

    def _sync_time_unit(self) -> None:
        unit = self._display_unit or self._units or "time"
        self.time_unit_label.setText(str(unit))
        self.time_spin.setToolTip(
            f"Entered in {unit}; saved in the model's native time unit")

    def _sync_message_placeholder(self) -> None:
        if not hasattr(self, "message_edit") or self._index is None:
            return
        # The example names the rule's own element when it has one (it is
        # what Tab turns into the message), else the model's first block.
        refs = [r for r in self._targets()
                if r.kind in (ElementKind.BLOCK, ElementKind.NODE,
                              ElementKind.EVENT, ElementKind.HIER)] \
            if hasattr(self, "element_combo") else []
        if not refs:
            refs = list(self._index.kind_refs(ElementKind.BLOCK))[:1]
        if refs:
            ref = refs[0]
            self.message_edit.setPlaceholderText(
                f'{ref.label()} is {{{ref_call(ref, self._index)}.state}} '
                f'at t={{time}} in run {{run}}')
        else:
            self.message_edit.setPlaceholderText(
                'Matched at t={time} in run {run}')

    def _preset_validation(  # noqa: C901, PLR0912, PLR0915
            self, compiled=None, *, include_true=True
            ) -> tuple[str, str]:
        """(error, warning) for the current Simple preset at this position."""
        preset = self._current_preset()
        err = ""
        warn = ""
        if preset == "run":
            target = int(self.run_spin.value())
            if self._current_run >= self._num_runs:
                err = (f"There is no next run start: this is run "
                       f"{self._current_run} of {self._num_runs}.")
            elif target <= self._current_run:
                err = (f"Run starts must be later than the current run "
                       f"(run {self._current_run}).")
            elif target > self._num_runs:
                err = (f"Run starts must be no later than the configured run "
                       f"count ({self._num_runs}).")
            return err, warn
        if preset == "time":
            from raptor.core.units_conv import display_to_native
            value = float(self.time_spin.value())
            time_target = (display_to_native(value, self._units or "time",
                                             self._display_unit)
                           if self._units else value)
            unit = self._display_unit or self._units or "time"
            if time_target <= self._current_time_native:
                native_unit = self._units or "time units"
                err = (f"Time reaches must be later than the current time "
                       f"(t = {self._current_time_native:g} {native_unit}).")
                return err, warn
            idx = self._index
            if idx is not None:
                tt = idx.termination_type
                model_unit = idx.units or unit
                if tt == "TimeSim" and idx.run_length > 0 \
                        and time_target > idx.run_length:
                    return (f"Time reaches is beyond the run end "
                            f"({idx.run_length:g} {model_unit})."), warn
                if tt in ("FailSim", "CycleSim"):
                    try:
                        from raptor.api.stepping import safety_bound
                        horizon = safety_bound()
                    except Exception:
                        horizon = 1.0e7
                    if time_target > horizon:
                        return (f"Time reaches is beyond the simulation safety "
                                f"horizon ({horizon:g} {model_unit})."), warn
                    warn = (f"{tt} is condition-terminated, so the run may end "
                            f"before t = {value:g} {unit}.")
        if include_true and self._context_provider is not None \
                and self._paused_text:
            try:
                ctx = self._context_provider()
                already = False
                if ctx is not None and preset == "element":
                    refs = self._targets()
                    mode = BreakpointMode(
                        str(self.mode_combo.currentData()))
                    states = self.selected_states()
                    if refs and states and mode is not \
                            BreakpointMode.ANY_CHANGES:
                        from raptor.core.debug.refs import canonical_state
                        canon = [canonical_state(refs[0].kind, s)
                                 for s in states]

                        def matches(ref) -> bool:
                            value = ctx.element_state(ref)
                            if value is None:
                                return False
                            sval = str(value)
                            for state in canon:
                                if state == "Failed" and \
                                        ref.kind is ElementKind.BLOCK:
                                    if sval in ("Repairing", "RepHold"):
                                        return True
                                    if sval == "Done" and bool(
                                            getattr(value, "failed", False)):
                                        return True
                                elif sval == state:
                                    return True
                            return False

                        vals = [matches(ref) for ref in refs]
                        if mode is BreakpointMode.ALL_STATE:
                            already = bool(vals) and all(vals)
                        else:
                            already = any(vals)
                elif ctx is not None and compiled is not None:
                    from raptor.core.debug.expr import evaluate_expression
                    already = bool(evaluate_expression(compiled, ctx))
                if already:
                    return ("This target is already true at the paused "
                            "position. Under the rising-edge seed rule it "
                            "cannot fire until it becomes false and true "
                            "again."), warn
            except Exception:
                pass
        return err, warn

    def _refresh_preset_note(self) -> None:
        if not hasattr(self, "preset_note") or self._index is None:
            return
        if self.advanced_radio.isChecked():
            self.preset_note.setText("")
            return
        expr, build_err = self._build_simple_expression()
        if build_err:
            # "Choose an element first." already sits under States.
            self.preset_note.setText(
                "" if build_err == "choose at least one element"
                else tr(build_err))
            if hasattr(self, "ok_button") and self.ok_button is not None:
                self.ok_button.setEnabled(False)
            return
        err, warn = self._preset_validation(None)
        try:
            compiled = compile_expression(
                expr, self._index, capacity_analysis=self._capacity)
        except ExpressionError:
            compiled = None
        if compiled is not None:
            err2, warn2 = self._preset_validation(compiled)
            err = err or err2
            warn = warn or warn2
        note = err or warn
        self.preset_note.setText(("⚠ " + note) if note else "")
        if hasattr(self, "ok_button") and self.ok_button is not None:
            self.ok_button.setEnabled(not err)

    def _preset_changed(self) -> None:
        if not hasattr(self, "preset_combo"):
            return
        key = self.preset_combo.currentData()
        order = ["element", "system_colour", "time", "run", "resource",
                 "spare", "phase", "hier_failed", "hier_active",
                 "capacity_lost"]
        page = order.index(key) if key in order else 0
        if self._index is not None:
            self.preset_stack.setCurrentIndex(page)
            is_element = key == "element"
            self._mode_form_label.setVisible(is_element)
            self.mode_combo.setVisible(is_element)
            self._states_form_label.setVisible(is_element)
            self.state_box.setVisible(is_element)
            self.state_hint.setVisible(is_element)
            self._element_form_label.setVisible(is_element and not self._multi)
            self.element_row.setVisible(is_element and not self._multi)
            self._targets_form_label.setVisible(is_element and self._multi)
            self.targets_box.setVisible(is_element and self._multi)
            if not is_element:
                self.state_hint.setVisible(False)
            else:
                self._refresh_states()
        else:
            self.preset_stack.setCurrentIndex(0)
        self._clear_error()
        self._sync_evaluate_button()
        self._refresh_preset_note()

    # -- Advanced page -------------------------------------------------
    def _build_advanced_page(self) -> None:  # noqa: PLR0915
        self.advanced_page = QWidget()
        lay = QVBoxLayout(self.advanced_page)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.insert_ref_button = QPushButton("Insert reference…")
        self.insert_ref_button.setToolTip(
            "Pick a block, node, event, hierarchy, link, resource, spare "
            "pool or phase")
        self.builder_button = QPushButton("Builder")
        self.builder_button.setCheckable(True)
        self.options_button = QPushButton("? Options")
        self.options_button.setToolTip(
            "Show choices at the caret (also press ? in the editor)")
        self.help_button = QPushButton("Expression help")
        for b in (self.insert_ref_button, self.builder_button,
                  self.options_button, self.help_button):
            bar.addWidget(b)
        bar.addStretch(1)
        lay.addLayout(bar)
        self.expr_edit = ExpressionEdit()
        self.expr_edit.setMinimumHeight(px(150))
        # ✓ / ✗, Wrap and Format in a row just above the text (the mark
        # used to sit over the end of line 1).
        lay.addWidget(self.expr_edit.tool_row())
        lay.addWidget(self.expr_edit, 1)
        self.expr_position = QLabel("", self)
        self.expr_position.setObjectName("SectionNote")
        self.expr_position.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.expr_position.setAccessibleName("Cursor line and column")
        lay.addWidget(self.expr_position)
        self.expr_error = QLabel("", self)
        self.expr_error.setObjectName("SectionNote")
        self.expr_error.setWordWrap(True)
        self.expr_error.setAccessibleName("Expression validation")
        lay.addWidget(self.expr_error)
        self.expr_warning = QLabel("", self)
        self.expr_warning.setObjectName("SectionNote")
        self.expr_warning.setWordWrap(True)
        self.expr_warning.setVisible(False)
        lay.addWidget(self.expr_warning)
        self.refs_bar = QWidget()
        self.refs_layout = QHBoxLayout(self.refs_bar)
        self.refs_layout.setContentsMargins(0, 0, 0, 0)
        self.refs_layout.setSpacing(4)
        self.refs_layout.addWidget(QLabel("References:", self))
        self.refs_layout.addStretch(1)
        lay.addWidget(self.refs_bar)
        self.refs_message = QLabel("", self)
        self.refs_message.setObjectName("SectionNote")
        self.refs_message.setWordWrap(True)
        lay.addWidget(self.refs_message)
        self.builder_pane = ExpressionBuilderPane()
        frame = QFrame()
        frame.setFrameShape(QFrame.Shape.StyledPanel)
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(6, 6, 6, 6)
        fl.addWidget(self.builder_pane)
        self.builder_frame = frame
        self.builder_frame.setVisible(False)
        lay.addWidget(self.builder_frame)
        self.stack.addWidget(self.advanced_page)
        self._sync_expr_position()

    def _impossible_state_error(self) -> str:
        """State literal that the selected block(s) can never reach."""
        if not self._state_policy or self._index is None:
            return ""
        compiled = self.expr_edit.compiled
        if compiled is None:
            return ""
        block_refs = [r for r in compiled.refs.values()
                      if r.kind is ElementKind.BLOCK]
        if not block_refs:
            return ""
        hidden_sets = [self._state_policy.get(r.key, frozenset())
                       for r in block_refs]
        hidden = set(hidden_sets[0])
        for item in hidden_sets[1:]:
            hidden &= set(item)
        if not hidden:
            return ""
        from raptor.core.debug.refs import canonical_state
        from raptor.gui.ui.breakpoint_labels import state_label
        for tok in self.expr_edit._tokens:
            if tok.kind != "state" or tok.state_family != "block":
                continue
            raw = tok.text.strip().strip('"\'')
            try:
                canon = canonical_state(ElementKind.BLOCK, raw)
            except ValueError:
                continue
            if canon in hidden:
                ref = block_refs[0]
                return (f"{state_label(ElementKind.BLOCK, canon)} cannot "
                        f"occur for block {ref.label()}; it is not enabled "
                        f"on this block.")
        return ""

    def _expr_validated(self, ok: bool, msg: str) -> None:
        if ok and not msg and self.advanced_radio.isChecked():
            msg = self._impossible_state_error()
            if msg:
                ok = False
        display = f"⚠ {msg}" if msg else ""
        self.expr_error.setText(display)
        self.expr_error.setVisible(bool(msg))
        if msg:
            self.expr_error.setAccessibleName("Expression validation error")
            self.expr_error.setAccessibleDescription(msg)
        else:
            self.expr_error.setAccessibleName("Expression validation")
            self.expr_error.setAccessibleDescription("")
        if hasattr(self, "expr_edit"):
            self.expr_edit.set_external_validity(not msg, msg)
        self._sync_expr_position()
        self._update_expression_warning()
        if self.advanced_radio.isChecked() and hasattr(self, "ok_button") \
                and self.ok_button is not None:
            self.ok_button.setEnabled(bool(ok))
        elif not self.advanced_radio.isChecked():
            self._refresh_preset_note()
        self._update_ref_chips()
        self._sync_evaluate_button()

    def _sync_expr_position(self) -> None:
        if not hasattr(self, "expr_position") or not hasattr(self, "expr_edit"):
            return
        line, col = self.expr_edit.line_col()
        self.expr_position.setText(f"Ln {line}, Col {col}")

    def _expression_warnings(self) -> list[str]:  # noqa: C901, PLR0912, PLR0915
        """Semantic warnings for constructs the compiler accepts."""
        warnings: list[str] = []
        text = self.expr_edit.toPlainText() if hasattr(self, "expr_edit") else ""
        if re.search(r"\b(block|node|event|hier|link)\s*\(\s*\d+\s*[,)]",
                     text):
            warnings.append(
                "Internal element id used. Ids are a fallback for duplicate "
                "names; prefer a readable path/name so the rule stays clear.")
        compiled = self.expr_edit.compiled             if hasattr(self, "expr_edit") else None
        idx = self._index
        if compiled is None or self._index is None:
            return warnings
        from raptor.core.debug.expr import Binary, Literal, Name
        run_length = float(getattr(idx, "run_length", 0.0) or 0.0)
        term = str(getattr(idx, "termination_type", "") or "")
        model_unit = str(getattr(idx, "units", "") or self._units or "time")
        num_runs = int(getattr(idx, "num_runs", self._num_runs) or 1)
        seen: set[str] = set()

        def add(message: str) -> None:
            if message not in seen:
                seen.add(message)
                warnings.append(message)

        def number(node) -> float | None:
            if isinstance(node, Literal) and node.lit_type in ("int", "float"):
                return float(node.value)
            return None

        nodes = []
        stack = [compiled.ast]
        while stack:
            node = stack.pop()
            if node is None:
                continue
            nodes.append(node)
            for attr in ("left", "right", "operand", "obj"):
                child = getattr(node, attr, None)
                if child is not None:
                    stack.append(child)
            stack.extend(getattr(node, "args", ()) or ())
            stack.extend(getattr(node, "items", ()) or ())
        for node in nodes:
            if not isinstance(node, Binary) or node.op not in (
                    "==", "!=", "<", "<=", ">", ">="):
                continue
            left, right, op = node.left, node.right, node.op
            if isinstance(right, Name) and number(left) is not None:
                left, right = right, left
                op = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}.get(op, op)
            if not isinstance(left, Name):
                continue
            value = number(right)
            if value is None:
                continue
            if left.name == "time":
                if term == "TimeSim" and run_length > 0:
                    impossible_time = (
                        (op == ">" and value >= run_length)
                        or (op in (">=", "==") and value > run_length))
                    if impossible_time:
                        add(f"time {op} {value:g} is beyond the run end "
                            f"({run_length:g} {model_unit}); it can never "
                            "be true.")
                    elif op in ("<", "<=") and value > run_length:
                        add(f"time {op} {value:g} is past the run end "
                            f"({run_length:g} {model_unit}); it is true for "
                            "the whole run and cannot fire on a rising edge.")
                    elif op in (">=", ">", "==") and value < 0:
                        add(f"time {op} {value:g} is negative; time starts "
                            "at 0 and can never satisfy this.")
                    elif op in ("<", "<=") and value <= 0:
                        add(f"time {op} {value:g} is never true because time "
                            "starts at 0.")
                elif term in ("FailSim", "CycleSim"):
                    try:
                        from raptor.api.stepping import safety_bound
                        horizon = float(safety_bound())
                    except Exception:
                        horizon = 1.0e7
                    if op in (">", ">=", "==") and value > horizon:
                        add(f"time {op} {value:g} is beyond the simulation "
                            f"safety horizon ({horizon:g} {model_unit}).")
                elif op in (">", ">=", "==") and value > 1.0e7:
                    add(f"time {op} {value:g} is far beyond normal run "
                        "lengths.")
            elif left.name == "run":
                impossible_run = (
                    (op == ">" and value >= num_runs)
                    or (op in (">=", "==") and value > num_runs)
                    or (op in ("<", "<=", "==") and value < 1))
                if impossible_run:
                    add(f"run {op} {value:g} is outside the configured runs "
                        f"(1 to {num_runs}); it can never be true.")
            elif left.name == "runs":
                if op in ("==", "!=") and int(value) != num_runs:
                    add(f"runs is always {num_runs}; runs {op} {value:g} "
                        "is constant.")
        return warnings

    def _update_expression_warning(self) -> None:
        if not hasattr(self, "expr_warning"):
            return
        warnings = self._expression_warnings()
        self.expr_warning.setText(
            "\n".join("⚠ " + item for item in warnings))
        self.expr_warning.setVisible(bool(warnings))

    def _update_internal_id_warning(self) -> None:
        """Compatibility alias used by older tests."""
        self._update_expression_warning()

    def _update_ref_chips(self) -> None:
        if not hasattr(self, "refs_layout"):
            return
        # Rebuild the row after the static "References:" label.
        while self.refs_layout.count() > 1:
            item = self.refs_layout.takeAt(1)
            w = item.widget() if item is not None else None
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.refs_message.setText("")
        compiled = self.expr_edit.compiled
        if compiled is None or self._index is None:
            self.refs_layout.addStretch(1)
            return
        seen: set[tuple[str, int]] = set()
        unique: list[ElementRef] = []
        for tok in compiled.refs.values():
            if tok.key in seen or tok.kind in (
                    ElementKind.RESOURCE, ElementKind.SPARE_POOL,
                    ElementKind.PHASE):
                continue
            seen.add(tok.key)
            unique.append(tok)
        for tok in unique[:4]:
            btn = QPushButton(self._index.label_for(tok), self)
            btn.setFlat(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(f"Show {tok.label()} on the canvas")
            btn.setAccessibleName(f"Show {tok.label()} on canvas")
            btn.setStyleSheet("text-align:left; border:none; padding:1px;")
            btn.clicked.connect(
                lambda _c=False, r=tok: self._on_ref_chip_clicked(r))
            self.refs_layout.addWidget(btn)
        if len(unique) > 4:
            self.refs_layout.addWidget(QLabel(f"+{len(unique) - 4}", self))
        self.refs_layout.addStretch(1)

    def _on_ref_chip_clicked(self, ref: ElementRef) -> None:
        ok = self._show_on_canvas(ref)
        if ok:
            # The canvas selects and centres it; nothing to say.
            self.refs_message.setText("")
        else:
            self.refs_message.setText(
                f"Could not show {ref.label()} on the canvas.")

    def _show_on_canvas(self, ref: ElementRef) -> bool:
        if self._show_ref_callback is not None:
            try:
                return bool(self._show_ref_callback(ref))
            except Exception:
                return False
        return False

    def _insert_reference(self) -> None:
        if self._index is None:
            return
        candidates = [r for r in self._index.elements]
        candidates += self._index.resources + self._index.spare_pools
        candidates += self._index.phases
        dlg = _RefPickDialog(
            self, "Insert reference", self._index, candidates, None,
            prompt=tr("Choose a block, node, event, hierarchy, link, "
                      "resource, spare pool or phase to insert at the caret:"))
        from raptor.gui.ui.modality import exec_dialog
        if exec_dialog(dlg) != QDialog.DialogCode.Accepted:
            return
        ref = dlg.selected()
        if ref is not None:
            self._insert_at_cursor(ref_call(ref, self._index))

    def _insert_at_cursor(self, text: str) -> None:
        self.expr_edit.setFocus()
        cur = self.expr_edit.textCursor()
        cur.insertText(text)
        self.expr_edit.setTextCursor(cur)
        self._switch_to_advanced_if_needed()
        self.expr_edit.validate()

    def _insert_condition(self, condition: str) -> None:
        existing = self.expr_edit.toPlainText().strip()
        if not existing:
            self.expr_edit.setPlainText(condition)
        else:
            join = self.builder_pane.join_combo.currentData() or "and"
            self.expr_edit.setPlainText(
                f"({existing}) {join} ({condition})")
        cur = self.expr_edit.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        self.expr_edit.setTextCursor(cur)
        self._switch_to_advanced_if_needed()
        self.expr_edit.validate()

    def _switch_to_advanced_if_needed(self) -> None:
        if self.simple_radio.isChecked() and self._index is not None:
            expr, _err = self._build_simple_expression()
            if expr and not self.expr_edit.toPlainText().strip():
                self.expr_edit.setPlainText(expr)
            self.advanced_radio.setChecked(True)

    def _toggle_builder(self, checked: bool) -> None:
        self.builder_pane.setVisible(bool(checked))
        self.builder_frame.setVisible(bool(checked))
        if checked and self._index is not None:
            self.builder_pane.set_context(self._index, self._capacity)

    def _show_options(self) -> None:
        if self.simple_radio.isChecked() and self._index is not None:
            self._switch_to_advanced_if_needed()
        self.expr_edit.setFocus()
        self.expr_edit.show_options()

    def _open_help(self) -> None:
        from raptor.gui.ui.expression_help import show_expression_help
        show_expression_help(self)

    def _open_context_help(self) -> None:
        """F1 on this dialog opens Expression help even without docs bundle."""
        self._open_help()

    @staticmethod
    def _state_current(raw: str, family: str, canonical: str) -> bool:
        if raw == canonical:
            return True
        if family in ("active", "colour", "mission"):
            return raw.casefold() == canonical.casefold()
        try:
            kind = ElementKind(family)
            from raptor.core.debug.refs import canonical_state
            return canonical_state(kind, raw) == canonical
        except Exception:
            return False

    def _edit_token(self, token) -> None:  # noqa: C901, PLR0912, PLR0915
        if self._index is None:
            return
        compiled = self.expr_edit.compiled
        if compiled is None:
            return
        compiled_tokens = list(self.expr_edit._tokens)
        if token.kind == "state":
            menu = QMenu(self)
            family = token.state_family
            current_raw = token.text.strip().strip('"\'')
            # A slot that takes a list (entered(ref, [A, B]) ...) gets
            # check boxes: tick several states, then Apply. Elsewhere
            # (x.state == A) one state replaces the other.
            multi = token.slot_start >= 0
            current_set: set[str] = set()
            if multi:
                slot_text = self.expr_edit.toPlainText()[
                    token.slot_start:token.slot_end]
                current_set = {part.strip().strip('"\'') for part in
                               slot_text.strip("[] ").split(",")
                               if part.strip()}
            checks: dict[str, QCheckBox] = {}

            def add_state_action(icon_family: str, canonical: str,
                                 text: str) -> None:
                help_text = state_help(family, canonical)
                if multi:
                    box = QCheckBox(text)
                    box.setIcon(state_swatch_icon(icon_family, canonical))
                    box.setChecked(any(
                        self._state_current(raw, family, canonical)
                        for raw in current_set))
                    box.setToolTip(help_text)
                    box.setContentsMargins(8, 2, 8, 2)
                    holder = QWidgetAction(menu)
                    holder.setDefaultWidget(box)
                    menu.addAction(holder)
                    checks[canonical] = box
                    return
                act = menu.addAction(
                    state_swatch_icon(icon_family, canonical), text)
                act.setData(canonical)
                act.setCheckable(True)
                act.setToolTip(help_text)
                act.setChecked(self._state_current(current_raw, family,
                                                   canonical))

            if family in ("active", "colour", "mission"):
                values = {"active": ACTIVE_STATES, "colour": SYSTEM_COLOURS,
                          "mission": ("Mission", "NonMission")}[family]
                for val in values:
                    add_state_action(family, val, val)
            else:
                kind = ElementKind(family)
                hidden: set[str] = set()
                if family == "block" and self._state_policy and \
                        compiled is not None:
                    blocks = [r for r in compiled.refs.values()
                              if r.kind is ElementKind.BLOCK]
                    if blocks:
                        sets = [self._state_policy.get(r.key, frozenset())
                                for r in blocks]
                        hidden = set(sets[0])
                        for item in sets[1:]:
                            hidden &= set(item)
                for label, canonical in state_labels(kind):
                    if canonical in hidden:
                        continue
                    text = label if label == canonical \
                        else f"{label} ({canonical})"
                    add_state_action(family, canonical, text)
            menu.setToolTipsVisible(True)
            if multi:
                menu.addSeparator()
                apply = menu.addAction(tr("Apply"))
                apply.setData("__apply__")
                chosen = self._exec_menu(menu)
                if chosen is None or chosen.data() != "__apply__":
                    return
                picked = [c for c, box in checks.items() if box.isChecked()]
                if not picked:
                    return
                replacement = (state_literal(picked[0]) if len(picked) == 1
                               else "[" + ", ".join(state_literal(c)
                                                    for c in picked) + "]")
                self._replace_span(token.slot_start, token.slot_end,
                                   replacement)
                return
            chosen = self._exec_menu(menu)
            if chosen is not None:
                raw_text = str(token.text).strip()
                value = str(chosen.data())
                quoted = raw_text[:1] in ('"', "'")
                replacement = json.dumps(value) if quoted or not value.isidentifier() else value
                self._replace_span(token.start, token.end, replacement)
            return
        if token.kind == "property":
            root = token.attr_root
            options: list[tuple[str, str]] = []
            if root == "hier":
                if token.attr_path in ("in", "out"):
                    options = [("In node", ".in"), ("Out node", ".out")]
                else:
                    options = [
                        ("Out status", ".status"),
                        ("In status", ".in.status"),
                        ("Out node status", ".out.status"),
                        ("Failed block count", ".failed"),
                        ("Active state", ".active"),
                        ("Name", ".name"), ("Path", ".path")]
            elif root in ("system", "phase", "capacity"):
                from raptor.core.debug.expr import CONTEXT_FIELDS
                options = [(name, "." + name)
                           for name in CONTEXT_FIELDS.get(root, {})]
                if root == "capacity" and not self._capacity:
                    options = []
            else:
                from raptor.core.debug.expr import REF_FIELDS
                attr_kind: ElementKind | None
                try:
                    attr_kind = ElementKind(root)
                except ValueError:
                    attr_kind = None
                if attr_kind is not None:
                    options = [(name, "." + name)
                               for name in REF_FIELDS.get(attr_kind, {})]
                    if attr_kind is ElementKind.NODE and not self._capacity:
                        options = [(n, p) for n, p in options if n != "flow"]
            if not options:
                return
            menu = QMenu(self)
            for label, suffix in options:
                act = menu.addAction(label)
                act.setData(suffix)
            chosen = self._exec_menu(menu)
            if chosen is not None:
                suffix = str(chosen.data())
                old_states = [t for t in compiled_tokens
                              if t.kind == "state"
                              and (t.start >= token.end
                                   or t.end <= token.start)]
                old_states.sort(key=lambda t: min(
                    abs(t.start - token.start), abs(t.end - token.end)))
                self._replace_span(token.start, token.end, suffix)
                if self.expr_edit.compiled is None and old_states:
                    self._fix_incompatible_literal(
                        token, suffix, old_states, len(suffix)
                        - (token.end - token.start))
            return
        if token.kind in ("ref", "link"):
            current = compiled.refs.get(token.ref_key)
            if token.kind == "link":
                refs = [info.ref for info in self._index.links.values()]
                title = "Choose link"
            else:
                if current is None:
                    return
                kind = current.kind
                refs = self._index.kind_refs(kind)
                title = f"Choose {kind.value}"
            dlg = _RefPickDialog(self, title, self._index, refs,
                                 current.key if current is not None else None)
            from raptor.gui.ui.modality import exec_dialog
            if exec_dialog(dlg) != QDialog.DialogCode.Accepted:
                return
            ref = dlg.selected()
            if ref is not None:
                self._replace_span(token.start, token.end,
                                   ref_call(ref, self._index))

    def _exec_menu(self, menu: QMenu):
        """Test seam for token picker menus."""
        return menu.exec(self.mapToGlobal(self.rect().center()))

    def _fix_incompatible_literal(self, token, suffix: str,
                                  old_states, delta: int) -> None:
        """After a property swap, choose a compatible default literal when
        the old state literal no longer type-checks (colour -> mission etc)."""
        last = suffix.rsplit(".", 1)[-1]
        root = token.attr_root
        if last == "mission":
            replacement = "Mission"
        elif last == "color":
            replacement = "Red"
        elif last == "active":
            replacement = "Active"
        elif last in ("state", "status"):
            replacement = {
                "block": "Running", "node": "Down", "hier": "Down",
                "event": "Armed", "link": "LinkUp",
            }.get(root, "Running")
        else:
            return
        text = self.expr_edit.toPlainText()
        for old in old_states:
            shift = delta if old.start >= token.end else 0
            start = old.start + shift
            end = old.end + shift
            if not (0 <= start <= end <= len(text)):
                continue
            cur = self.expr_edit.textCursor()
            cur.setPosition(start)
            cur.setPosition(end, cur.MoveMode.KeepAnchor)
            cur.insertText(state_literal(replacement))
            self.expr_edit.setTextCursor(cur)
            self.expr_edit.validate()
            if self.expr_edit.compiled is not None:
                return
            # Try the next literal if more than one was incompatible.
            text = self.expr_edit.toPlainText()

    def _replace_span(self, start: int, end: int, text: str) -> None:
        cur = self.expr_edit.textCursor()
        cur.setPosition(max(0, start))
        cur.setPosition(max(0, end), cur.MoveMode.KeepAnchor)
        cur.insertText(text)
        self.expr_edit.setTextCursor(cur)
        self.expr_edit.validate()

    def _on_simple_toggled(self, checked: bool) -> None:
        if checked:
            self._mode_toggled()

    def _on_advanced_toggled(self, checked: bool) -> None:
        if checked:
            self._mode_toggled()

    def _mode_toggled(self) -> None:
        if not hasattr(self, "stack") or self._mode_switching:
            return
        self._mode_switching = True
        try:
            if self.advanced_radio.isChecked():
                self.stack.setCurrentWidget(self.advanced_page)
                if not self.expr_edit.toPlainText().strip():
                    self._ensure_advanced_from_simple()
                self._clear_error()
                self.expr_edit.validate()
                return
            # Advanced -> Simple: only when the source is generated by Simple
            # or decodable back into its fields.
            if self.expr_edit.toPlainText().strip():
                current = self.expr_edit.toPlainText().strip()
                if current != self._last_simple_expression:
                    before = self._capture_simple_state()
                    last_simple_before = self._last_simple_expression
                    if not self._load_simple_from_expression(current):
                        # Not representable: stay in Advanced and explain,
                        # without overwriting the hand-written expression.
                        self.simple_radio.blockSignals(True)
                        self.advanced_radio.blockSignals(True)
                        self.simple_radio.setChecked(False)
                        self.advanced_radio.setChecked(True)
                        self.advanced_radio.blockSignals(False)
                        self.simple_radio.blockSignals(False)
                        self.stack.setCurrentWidget(self.advanced_page)
                        self._show_note(tr(
                            "Simple mode cannot represent this hand-written "
                            "expression, so it stays in Advanced. It is "
                            "still valid: OK saves it. Clear it to start a "
                            "simple condition."))
                        return
                    from raptor.gui.ui.dialogs import question_box
                    if not question_box(
                            self, "Switch to Simple",
                            "Switching to Simple will replace the current "
                            "expression with the one generated from the "
                            "Simple fields. Continue?",
                            yes_text="Switch to Simple",
                            no_text="Keep Advanced"):
                        if before:
                            self._restore_simple_state(before)
                        self._last_simple_expression = last_simple_before
                        self.simple_radio.blockSignals(True)
                        self.advanced_radio.blockSignals(True)
                        self.simple_radio.setChecked(False)
                        self.advanced_radio.setChecked(True)
                        self.advanced_radio.blockSignals(False)
                        self.simple_radio.blockSignals(False)
                        self.stack.setCurrentWidget(self.advanced_page)
                        return
            self.stack.setCurrentWidget(self.simple_page)
            self._preset_changed()
            self._clear_error()
        finally:
            self._mode_switching = False

    def _ensure_advanced_from_simple(self) -> None:
        if self._index is None:
            return
        expr, _err = self._build_simple_expression()
        current = self.expr_edit.toPlainText().strip()
        if expr and (not current or current == self._last_simple_expression):
            if current != expr:
                self.expr_edit.setPlainText(expr)
            self._last_simple_expression = expr

    # -- legacy/simple helper methods (kept API-compatible) -----------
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
        from raptor.gui.ui.enter_key import not_on_enter
        not_on_enter(self.target_add_button, self.target_remove_button)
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
        refs = self._targets()
        if not refs:
            return
        defaults = {
            ElementKind.BLOCK: "Failed",
            ElementKind.NODE: "Down",
            ElementKind.EVENT: "Failure",
            ElementKind.HIER: "Down",
            ElementKind.LINK: "LinkDown",
        }
        token = defaults.get(refs[0].kind)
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
        text = f"{_kind_label(ref.kind)} — {ref.label()}"
        if ref.label() in getattr(self, "_duplicate_labels", set()):
            text += f" [{ref.id}]"
        return text

    def _switch_to_multi(self) -> None:
        if self._multi:
            return
        ref = self.element_combo.currentData()
        self._multi = True
        if ref is not None:
            self._add_target(ref)
        self.element_row.setVisible(False)
        self._element_form_label.setVisible(False)
        self.targets_box.setVisible(True)
        self._targets_form_label.setVisible(True)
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

    def _current_preset(self) -> str:
        if self._index is None:
            return "element"
        return str(self.preset_combo.currentData() or "element")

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

    def _sync_mode_options(self, kinds: set[ElementKind]) -> None:
        """Disable condition shapes that mixed kinds cannot express."""
        model = self.mode_combo.model()
        if not hasattr(model, "item"):
            return
        mixed = len(kinds) > 1
        for i in range(self.mode_combo.count()):
            item = model.item(i)
            if item is None:
                continue
            data = str(self.mode_combo.itemData(i) or "")
            if mixed and data != "any_changes":
                item.setEnabled(False)
                item.setToolTip(tr(
                    "Mixed element kinds can only use “any selected element "
                    "changes”"))
            elif data == "enters" and self._multi:
                item.setEnabled(False)
                item.setToolTip(tr(
                    "A multi-element breakpoint uses “any selected element "
                    "enters a state”"))
            else:
                item.setEnabled(True)
                item.setToolTip("")

    def _refresh_states(self) -> None:  # noqa: C901
        if not hasattr(self, "state_grid"):
            return
        if self._current_preset() != "element" and self._index is not None:
            return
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
            self._state_hint_hidden = set()
            self.state_hint.setText(
                tr("Choose an element first.") if state_mode else "")
            self.state_hint.setVisible(state_mode)
            return
        kinds = {r.kind for r in refs}
        self._sync_mode_options(kinds)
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
        self._state_hint_hidden = set(hidden)
        self._update_state_hint()
        self._refresh_preset_note()

    def _clear_state_checks(self) -> None:
        while self.state_grid.count():
            item = self.state_grid.takeAt(0)
            if item is not None:
                widget = item.widget()
                if widget is not None:
                    widget.hide()
                    widget.setParent(None)
                    widget.deleteLater()
        self.state_checks = {}

    def _state_options(self, kind: ElementKind, refs: list[ElementRef],
                       mode: BreakpointMode, selected: tuple[str, ...]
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
            kind_value = next(iter(self._targets()), None)
            family = kind_value.kind.value if kind_value is not None \
                else "block"
            box.setToolTip(state_help(family, token))
            if token == "Failed":
                box.setToolTip(tr(
                    "Shortcut for Failed, in repair and Repair hold, and "
                    "for Done when the block had no repair or spare left. "
                    "Done at the normal end of the run does not count."))
            box.setChecked(token in selected)
            box.toggled.connect(self._state_changed)
            self.state_grid.addWidget(box, index // 2, index % 2)
            self.state_checks[token] = box
        self._last_states = self.selected_states()
        self._apply_tab_order()

    def _apply_tab_order(self) -> None:
        """Keep the dynamic state checkboxes in the middle of the chain.

        Qt's implicit creation-order chain put checkboxes built by
        ``_refresh_states`` after OK/Cancel/Help; chain the visible controls
        explicitly so keyboard users reach states before the dialog buttons."""
        if not hasattr(self, "ok_button") or self.ok_button is None:
            return
        order: list[Any] = [
            self.name_edit, self.enabled_box,
            self.simple_radio, self.advanced_radio,
            self.preset_combo, self.element_combo, self.multi_button,
            self.mode_combo,
            *[self.state_checks[token] for token in self.state_checks],
            self.pause_radio, self.log_radio, self.message_edit,
            self.fire_combo, self.runs_combo, self.run_from_spin,
            self.run_to_spin, self.ignore_spin, self.every_box,
            self.every_spin, self.timing_combo,
            self.insert_ref_button, self.builder_button,
            self.options_button, self.help_button, self.expr_edit,
            self.builder_pane.subject_combo, self.builder_pane.target_combo,
            self.builder_pane.field_combo, self.builder_pane.op_combo,
            self.builder_pane.number_edit, self.builder_pane.text_value,
            self.builder_pane.combo_value, self.builder_pane.join_combo,
            self.builder_pane.insert_field_button,
            self.builder_pane.insert_condition_button,
            self.evaluate_button, self.ok_button,
            self.buttons.button(QDialogButtonBox.StandardButton.Cancel),
        ]
        widgets = [w for w in order if w is not None]
        for first, second in itertools.pairwise(widgets):
            QWidget.setTabOrder(first, second)

    def _state_changed(self, _checked: bool = False) -> None:
        self._last_states = self.selected_states()
        self._sync_policy_note()
        self._refresh_preset_note()

    def selected_states(self) -> tuple[str, ...]:
        return tuple(token for token in self.state_checks
                     if self.state_checks[token].isChecked())

    def select_states(self, states: tuple[str, ...]) -> None:
        for token, box in self.state_checks.items():
            box.setChecked(token in states)
        self._last_states = self.selected_states()

    # -- building the expression ---------------------------------------
    def _simple_error(self, msg: str) -> tuple[str, str]:
        return "", msg

    def _build_simple_expression(self) -> tuple[str, str]:  # noqa: C901, PLR0912, PLR0915
        """Return (expression, error) for the current Simple fields."""
        preset = self._current_preset()
        if preset == "element":
            refs = self._targets()
            if not refs:
                return self._simple_error("choose at least one element")
            mode = BreakpointMode(str(self.mode_combo.currentData()))
            if self._index is not None:
                self._sync_mode()
                mode = BreakpointMode(str(self.mode_combo.currentData()))
            calls = []
            for ref in refs:
                if self._index is not None:
                    calls.append(ref_call(ref, self._index))
                else:
                    calls.append(f'{ref.kind.value}("{ref.label()}")')
            states = self.selected_states()
            state_mode = mode in (BreakpointMode.ENTERS,
                                  BreakpointMode.ANY_ENTERS,
                                  BreakpointMode.ANY_STATE,
                                  BreakpointMode.ALL_STATE)
            if state_mode:
                if not states:
                    return self._simple_error("choose a state")
                try:
                    canon = [canonical_state(refs[0].kind, s) for s in states]
                except ValueError as exc:
                    return self._simple_error(str(exc))
                # Drop repair states already covered by Failed.
                if "Failed" in canon:
                    canon = [s for s in canon
                             if s not in ("Repairing", "RepHold")]
            else:
                canon = []
            # One state is written bare (Repairing); several as one list
            # ([Repairing, RepHold]) rather than a chain of ors.
            states_arg = (state_literal(canon[0]) if len(canon) == 1 else
                          "[" + ", ".join(state_literal(s)
                                          for s in canon) + "]")
            if mode is BreakpointMode.ENTERS:
                return f"entered({calls[0]}, {states_arg})", ""
            if mode is BreakpointMode.ANY_CHANGES:
                if len(calls) == 1:
                    return f"changed({calls[0]})", ""
                return f"changed_any([{', '.join(calls)}])", ""
            if mode is BreakpointMode.ANY_ENTERS:
                return (f"entered_any([{', '.join(calls)}], {states_arg})",
                        "")
            if mode is BreakpointMode.ANY_STATE:
                return f"any_in([{', '.join(calls)}], {states_arg})", ""
            # ALL_STATE: every target is in any of the selected states.
            return f"all_in([{', '.join(calls)}], {states_arg})", ""
        if self._index is None:
            return self._simple_error("Simple presets need a model")
        if preset == "system_colour":
            token = str(self.system_colour_combo.currentData() or "Red")
            return f"system.color == {state_literal(token)}", ""
        if preset == "time":
            from raptor.core.units_conv import display_to_native
            value = float(self.time_spin.value())
            native = display_to_native(value, self._units or "time",
                                       self._display_unit) \
                if self._units else value
            return f"time >= {_num_text(native)}", ""
        if preset == "run":
            return f"run == {int(self.run_spin.value())}", ""
        if preset == "resource":
            ref = self.resource_combo.currentData()
            if ref is None:
                return self._simple_error("choose a resource pool")
            val = self._format_number(self.resource_value_edit.text())
            if val is None:
                return self._simple_error("resource value must be a number")
            fld = self.resource_field_combo.currentData()
            op = self.resource_op_combo.currentData() or ">="
            return (f"resource({json.dumps(ref.name)}).{fld} {op} {val}",
                    "")
        if preset == "spare":
            ref = self.spare_combo.currentData()
            if ref is None:
                return self._simple_error("choose a spare pool")
            val = self._format_number(self.spare_value_edit.text())
            if val is None:
                return self._simple_error("spare pool value must be a number")
            fld = self.spare_field_combo.currentData()
            op = self.spare_op_combo.currentData() or "=="
            return (f"spare_pool({json.dumps(ref.name)}).{fld} {op} {val}",
                    "")
        if preset == "phase":
            idx = self.phase_combo.currentData()
            if idx is None:
                return self._simple_error("choose a phase")
            return f"phase.index == {int(idx)}", ""
        if preset == "hier_failed":
            ref = self.hier_failed_combo.currentData()
            if ref is None:
                return self._simple_error("choose a hierarchy")
            op = self.hier_failed_op.currentData() or ">="
            return (f"{ref_call(ref, self._index)}.failed {op} "
                    f"{int(self.hier_failed_spin.value())}", "")
        if preset == "hier_active":
            ref = self.hier_active_combo.currentData()
            if ref is None:
                return self._simple_error("choose a hierarchy")
            token = self.hier_active_state_combo.currentData() or "Active"
            return (f"{ref_call(ref, self._index)}.active == "
                    f"{state_literal(token)}", "")
        if preset == "capacity_lost":
            if not self._capacity:
                return self._simple_error(
                    "Capacity Analysis is off — enable it in Project Settings")
            val = self._format_number(self.capacity_value_edit.text())
            if val is None:
                return self._simple_error("capacity value must be a number")
            metric = self.capacity_metric_combo.currentData() or "lost"
            op = self.capacity_op_combo.currentData() or ">="
            return f"capacity.{metric} {op} {val}", ""
        return self._simple_error("choose a preset")

    @staticmethod
    def _format_number(text: str) -> str | None:
        try:
            v = float(str(text).strip())
        except ValueError:
            return None
        return _num_text(v)

    def _load_simple_from_expression(self, expression: str) -> bool:  # noqa: C901, PLR0912
        """Try to show an expression in Simple mode; False if not representable."""
        if self._index is None or not expression.strip():
            return False
        if expression.strip() == self._last_simple_expression:
            return True
        import re
        text = expression.strip()
        if re.fullmatch(r"system\.color == \"(Green|Yellow|Red|Done)\"", text):
            self.preset_combo.setCurrentIndex(
                self.preset_combo.findData("system_colour"))
            token = text.split('"')[1]
            self.system_colour_combo.setCurrentIndex(
                self.system_colour_combo.findData(token))
            self._last_simple_expression = text
            return True
        m = re.fullmatch(r"time >= ([-+0-9.eE]+)", text)
        if m:
            from raptor.core.units_conv import native_to_display
            self.preset_combo.setCurrentIndex(self.preset_combo.findData("time"))
            native = float(m.group(1))
            value = (native_to_display(native, self._units or "time",
                                       self._display_unit)
                     if self._units else native)
            self.time_spin.setValue(float(value))
            self._last_simple_expression = text
            return True
        m = re.fullmatch(r"run == (\d+)", text)
        if m:
            self.preset_combo.setCurrentIndex(self.preset_combo.findData("run"))
            self.run_spin.setValue(int(m.group(1)))
            self._last_simple_expression = text
            return True
        m = re.fullmatch(r"phase\.index == (\d+)", text)
        if m:
            self.preset_combo.setCurrentIndex(self.preset_combo.findData("phase"))
            idx = self.phase_combo.findData(int(m.group(1)))
            if idx >= 0:
                self.phase_combo.setCurrentIndex(idx)
            self._last_simple_expression = text
            return True
        # Element expressions are representable when they equal generated
        # source from the current element fields, or when they are a single
        # entered/changed condition we can decode.
        if self._fill_simple_element_from_expression(text):
            return True
        # Non-element presets generated by Simple are regenerated and compared.
        preset = self._current_preset()
        if preset != "element":
            built, _ = self._build_simple_expression()
            if built == text:
                self._last_simple_expression = text
                return True
        return False

    def _fill_simple_element_from_expression(self, text: str) -> bool:
        import re
        idx = self._index
        if idx is None:
            return False
        # changed(ref) / changed_any([...])
        m = re.fullmatch(r"changed\((.+)\)", text)
        if m:
            call = m.group(1)
            ref = self._parse_call_ref(call)
            if ref is not None:
                self.preset_combo.setCurrentIndex(
                    self.preset_combo.findData("element"))
                self._set_simple_element_refs([ref])
                self.mode_combo.setCurrentIndex(
                    self.mode_combo.findData(BreakpointMode.ANY_CHANGES))
                self._last_simple_expression = text
                return True
        # entered(ref, State), entered(ref, "State") or
        # entered(ref, [State, ...]): one state or a list of them.
        m = re.fullmatch(
            r'entered\((.+), (\[[^\]]*\]|"[^"]+"|[A-Za-z_]\w*)\)', text)
        if m:
            ref = self._parse_call_ref(m.group(1))
            if ref is not None:
                raw = m.group(2)
                names = ([p.strip().strip('"') for p in raw[1:-1].split(",")]
                         if raw.startswith("[") else [raw.strip('"')])
                try:
                    canon = tuple(canonical_state(ref.kind, n)
                                  for n in names if n)
                except ValueError:
                    return False
                if not canon:
                    return False
                self.preset_combo.setCurrentIndex(
                    self.preset_combo.findData("element"))
                self._set_simple_element_refs([ref])
                self.mode_combo.setCurrentIndex(
                    self.mode_combo.findData(BreakpointMode.ENTERS))
                self._refresh_states()
                self.select_states(canon)
                self._last_simple_expression = text
                return True
        return False

    def _parse_call_ref(self, call: str) -> ElementRef | None:
        import re
        idx = self._index
        if idx is None:
            return None
        call = call.strip()
        for kind in (ElementKind.BLOCK, ElementKind.NODE, ElementKind.EVENT,
                     ElementKind.HIER):
            m = re.fullmatch(kind.value + r"\(\"(.+)\"\)", call)
            if m:
                try:
                    return idx.resolve_name(kind, m.group(1))
                except ValueError:
                    return None
            m = re.fullmatch(kind.value + r"\((\d+)\)", call)
            if m:
                try:
                    return idx.resolve_name(kind, int(m.group(1)))
                except ValueError:
                    return None
        return None

    def _set_simple_element_refs(self, refs: list[ElementRef]) -> None:
        if len(refs) == 1:
            self._multi = False
            self.element_row.setVisible(True)
            self._element_form_label.setVisible(True)
            self.targets_box.setVisible(False)
            self._targets_form_label.setVisible(False)
            self._select_ref(refs[0])
            if self.element_combo.currentData() is None:
                # A ref from the model may not be in all_refs (tests).
                self.element_combo.addItem(self._ref_text(refs[0]), refs[0])
                self._select_ref(refs[0])
        else:
            self._multi = True
            self.targets_list.clear()
            for ref in refs:
                self._add_target(ref)
            self.element_row.setVisible(False)
            self._element_form_label.setVisible(False)
            self.targets_box.setVisible(True)
            self._targets_form_label.setVisible(True)

    # -- evaluate now / errors -----------------------------------------
    def _sync_evaluate_button(self) -> None:
        ready = self._context_provider is not None and bool(self._paused_text)
        if hasattr(self, "evaluate_button"):
            self.evaluate_button.setEnabled(ready)
            self.evaluate_button.setToolTip(
                self._paused_text if ready else
                "Start or pause a stepped run to evaluate this condition")
        if not ready:
            self.evaluate_label.setText("")

    def _evaluate_now(self) -> None:
        if self._context_provider is None or self._index is None:
            return
        expr, err = self._current_expression_for_evaluation()
        if err or not expr:
            self.evaluate_label.setText(err or "Enter a condition")
            return
        try:
            compiled = compile_expression(
                expr, self._index, capacity_analysis=self._capacity)
        except ExpressionError as exc:
            self.evaluate_label.setText(format_error(expr, exc))
            return
        ctx = self._context_provider()
        if ctx is None:
            self.evaluate_label.setText(
                "Start or pause a stepped run to evaluate this condition")
            return
        try:
            result = evaluate_expression(compiled, ctx)
        except Exception as exc:
            self.evaluate_label.setText(str(exc))
            return
        self.evaluate_label.setText(
            self._evaluation_text(compiled, ctx, bool(result)))

    def _evaluation_text(self, compiled, ctx, result: bool) -> str:
        """Say what the value means for this rule's trigger."""
        where = self._paused_text
        transitions = bool(compiled.transition_calls())
        level = self.fire_combo.currentData() == "level"
        if result and transitions:
            return tr("True — {where}. The transition happened at this "
                      "entry.").format(where=where)
        if result and level:
            return tr("True — {where}. With this trigger, Continue stops at "
                      "the next entry while it stays true.").format(
                          where=where)
        if result:
            return tr("True — {where}. Already true here; Continue stops "
                      "the next time it becomes true.").format(where=where)
        if transitions:
            previous = getattr(ctx, "previous", None)
            untracked = [
                ref.label() for ref in compiled.transition_refs()
                if previous is None or ref.key not in previous]
            if untracked:
                return tr(
                    "False — {where}. The debugger records changes only "
                    "for elements a breakpoint or watch uses, so it cannot "
                    "tell whether {names} changed at this entry."
                    ).format(where=where, names=", ".join(untracked[:3]))
            return tr("False — {where}. No matching transition at this "
                      "entry.").format(where=where)
        return tr("False — {where}").format(where=where)

    def _current_expression_for_evaluation(self) -> tuple[str, str]:
        if self.advanced_radio.isChecked():
            compiled = self.expr_edit.validate(emit=False)
            if compiled is not None:
                return compiled.source, ""
            text = self.expr_edit.toPlainText().strip()
            if self._index is not None:
                try:
                    compile_expression(text, self._index,
                                       capacity_analysis=self._capacity)
                except ExpressionError as exc:
                    return "", format_error(text, exc)
            return "", "Enter a valid condition"
        return self._build_simple_expression()

    def _fit_condition(self) -> None:
        _fit_stack(self.stack)
        outer = getattr(self, "_outer_layout", None)
        if outer is None or outer.count() == 0:
            return
        advanced = self.stack.currentWidget() is getattr(
            self, "advanced_page", None)
        outer.setStretchFactor(self.stack, 1 if advanced else 0)
        last = outer.count() - 1
        if outer.itemAt(last).spacerItem() is not None:
            outer.setStretch(last, 0 if advanced else 1)

    def _clear_error(self) -> None:
        self._set_error_style(note=False)
        self.error.setText("")

    def _show_error(self, text: str) -> None:
        self._set_error_style(note=False)
        self.error.setText(text)

    def _show_note(self, text: str) -> None:
        """Information in the error slot, in the normal text colour: the
        condition is valid and OK still saves it."""
        self._set_error_style(note=True)
        self.error.setText(text)

    def _set_error_style(self, *, note: bool) -> None:
        self.error.setStyleSheet(
            "" if note else f"color: {active_colour()['stop']};")

    def _message_text(self) -> str:
        """The message, or the grey example when the field is empty: the
        example is a working message, so an empty field is not an error."""
        text = self.message_edit.text()
        if text.strip() or not self._writes_message():
            return text
        return self.message_edit.placeholderText()

    def _message_validation_error(self) -> str:
        if not hasattr(self, "message_edit") \
                or not self._writes_message() or self._index is None:
            return ""
        text = self._message_text().strip()
        if not text:
            return "Enter a log message"
        try:
            spec = BreakpointSpec(action="log", message=text)
            compile_spec_log_parts(
                spec, self._index, capacity_analysis=self._capacity)
        except (ValueError, ExpressionError) as exc:
            return str(exc)
        return ""

    def _validate_message_field(self) -> None:
        if not hasattr(self, "message_error") \
                or not hasattr(self, "message_edit"):
            return
        err = self._message_validation_error()
        self.message_error.setText(err)
        self.message_error.setVisible(bool(err))
        if not hasattr(self, "ok_button") or self.ok_button is None:
            return
        if err:
            self.ok_button.setEnabled(False)
        elif self._writes_message():
            if self.advanced_radio.isChecked():
                self.ok_button.setEnabled(
                    self.expr_edit.compiled is not None
                    and not self._impossible_state_error())
            else:
                self._refresh_preset_note()

    def _update_state_hint(self) -> None:
        if not hasattr(self, "state_hint"):
            return
        if self._current_preset() != "element" and self._index is not None:
            return
        hidden: set[str] = getattr(self, "_state_hint_hidden", set())
        level = str(self.fire_combo.currentData() or "rising_edge") == "level"
        verb = "logs" if self.log_radio.isChecked() else "pauses"
        if level:
            hint = tr(
                "Select one or more states; {verb} on every entry while the "
                "condition stays true.").format(
                    verb=tr("logs") if verb == "logs" else tr("pauses"))
        else:
            hint = tr("Select one or more states; fires when the condition "
                      "becomes true, not while it stays true.")
        if hidden & {"Repairing", "RepHold"}:
            hint = tr("Repair states are hidden because a selected block has "
                      "no repair distribution; Failed still catches Done "
                      "when the block stops working. ") + hint
        if hidden & {"PM", "PMhold"}:
            hint = tr("Maintenance states are hidden because a selected block "
                      "does not use PM. ") + hint
        self.state_hint.setText(hint)
        if self._current_preset() == "element":
            self.state_hint.setVisible(True)

    def _sync_policy_note(self) -> None:
        if not hasattr(self, "policy_note"):
            return
        if not hasattr(self, "pause_radio"):
            return
        verb = (tr("Logs") if self.log_radio.isChecked() else
                tr("Logs and pauses") if self.log_pause_radio.isChecked()
                else tr("Pauses"))
        n = max(0, int(self.ignore_spin.value()))
        every = max(1, int(self.every_spin.value())) \
            if self.every_box.isChecked() else 1
        level = str(self.fire_combo.currentData() or "rising_edge") == "level"
        if n == 0 and every == 1:
            text = (tr("{verb} on every entry while this stays true.")
                    if level else tr("{verb} on every match."))
            text = text.format(verb=verb)
        elif every == 1:
            target = n + 1
            if level:
                text = tr(
                    "{verb} on entry {target}, then every entry while this "
                    "stays true.").format(verb=verb, target=target)
            else:
                text = tr(
                    "{verb} on match {target}, then every match.").format(
                        verb=verb, target=target)
        else:
            first = n + every
            if level:
                text = tr(
                    "{verb} on every {step} entries starting at entry "
                    "{first} after skipping {n} while this stays true."
                ).format(verb=verb, step=every, first=first, n=n)
            else:
                text = tr(
                    "{verb} on every {step} matches starting at match "
                    "{first} after skipping {n}.").format(
                        verb=verb, step=every, first=first, n=n)
        self.policy_note.setText(text)

    # -- accept --------------------------------------------------------
    def _accept(self) -> None:  # noqa: C901, PLR0912, PLR0915
        self._clear_error()
        if self._writes_message() and self._index is not None:
            msg_err = self._message_validation_error()
            self._validate_message_field()
            if msg_err:
                self.message_edit.setFocus()
                return
        # Legacy path: no model index (phase 1a tests and old callers).
        if self._index is None and not self.advanced_radio.isChecked():
            refs = self._targets()
            mode = BreakpointMode(str(self.mode_combo.currentData()))
            states = self.selected_states() if refs else ()
            state = states[0] if states else ""
            spec = BreakpointSpec(
                id=(self._spec.id if self._spec is not None else uuid4().hex),
                name=self.name_edit.text().strip(),
                enabled=self.enabled_box.isChecked(),
                mode=mode, targets=tuple(refs), state=state, states=states,
                ignore_first=self.ignore_spin.value(),
                **self._policy_values())
            error = validate_spec(spec)
            if error:
                self._show_error(tr(error))
                return
            self._result = spec
            self.accept()
            return
        if self.advanced_radio.isChecked():
            if self._index is None:
                self._show_error("Advanced expressions need a loaded model")
                return
            compiled = self.expr_edit.validate(emit=False)
            if compiled is None:
                text = self.expr_edit.toPlainText().strip()
                if not text:
                    self._show_error("enter a condition")
                elif self.expr_edit.validation_error is not None:
                    self._show_error(format_error(
                        text, self.expr_edit.validation_error))
                else:
                    self._show_error("the condition is not valid")
                self.expr_edit.jump_to_error()
                return
            impossible = self._impossible_state_error()
            if impossible:
                self._show_error(impossible)
                return
            if (self._spec is not None and self._spec.compiled is None
                    and self._spec.issue
                    and self._spec.expression.strip()
                    == self.expr_edit.toPlainText().strip()
                    and (self._spec.stored_ast is not None
                         or self._spec.stored_refs is not None)):
                self._show_error(
                    "This rule's saved reference is still invalid: "
                    f"{self._spec.issue} Change the expression to fix it, "
                    "or delete the rule.")
                return
            spec = BreakpointSpec(
                id=(self._spec.id if self._spec is not None else uuid4().hex),
                name=self.name_edit.text().strip(),
                enabled=self.enabled_box.isChecked(),
                expression=compiled.source, compiled=compiled,
                source_mode="advanced", targets=compiled.targets(),
                ignore_first=self.ignore_spin.value(),
                **self._policy_values())
        else:
            if self._index is None:
                self._show_error("Simple presets need a loaded model")
                return
            expr, err = self._build_simple_expression()
            if err:
                self._show_error(tr(err))
                return
            try:
                compiled = compile_expression(
                    expr, self._index, capacity_analysis=self._capacity)
            except ExpressionError as exc:
                self._show_error(format_error(expr, exc))
                return
            preset_err, preset_warn = self._preset_validation(compiled)
            if preset_err:
                self._show_error(preset_err)
                self.error.setAccessibleName("Preset validation error")
                return
            self._accept_warning = preset_warn
            elements = self._targets() if self._current_preset() == "element" \
                else []
            mode = BreakpointMode(str(self.mode_combo.currentData())) \
                if self._current_preset() == "element" else BreakpointMode.ENTERS
            states = self.selected_states() \
                if self._current_preset() == "element" else ()
            spec = BreakpointSpec(
                id=(self._spec.id if self._spec is not None else uuid4().hex),
                name=self.name_edit.text().strip(),
                enabled=self.enabled_box.isChecked(),
                mode=mode, targets=tuple(elements),
                state=states[0] if states else "",
                states=tuple(states),
                expression=compiled.source, compiled=compiled,
                source_mode="simple",
                ignore_first=self.ignore_spin.value(),
                simple_state=self._capture_simple_state(),
                **self._policy_values())
        if self._spec is not None:
            spec.group_id = self._spec.group_id
        if spec.action in ("log", "log_pause") and self._index is not None \
                and spec.compiled is not None:
            try:
                compile_spec_log_parts(
                    spec, self._index, capacity_analysis=self._capacity)
            except (ValueError, ExpressionError) as exc:
                if hasattr(self, "message_error"):
                    self.message_error.setText(str(exc))
                    self.message_error.setVisible(True)
                    self.message_edit.setFocus()
                else:
                    self._show_error(str(exc))
                return
        error = validate_spec(spec)
        if error:
            self._show_error(tr(error))
            return
        if spec.compiled is not None:
            spec.targets = spec.compiled.targets()
        self._result = spec
        self.accept()

    def result_spec(self) -> BreakpointSpec | None:
        return getattr(self, "_result", None)
