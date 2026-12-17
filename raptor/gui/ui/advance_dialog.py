"""Optional bounds for Continue (phase 1a)."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QLabel, QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

from raptor.gui.i18n import tr
from raptor.gui.resources.design_tokens import active_colour


class ContinueLimitsDialog(QDialog):
    """Ask for a scheduler-entry or simulation-time bound."""

    def __init__(self, parent: QWidget, *, units: str,  # noqa: PLR0915
                 current_time: float, current_run: int = 1,
                 num_runs: int = 1, run_end: float | None = None):
        super().__init__(parent)
        self.setWindowTitle("Continue with limits")
        self.setMinimumWidth(360)
        lay = QVBoxLayout(self)
        form = QFormLayout()

        self.entries_box = QCheckBox("Stop after scheduler entries")
        self.entries_spin = QSpinBox()
        self.entries_spin.setRange(1, 100_000_000)
        self.entries_spin.setValue(1000)
        self.entries_spin.setAccessibleName("Stop after scheduler entries")
        self.entries_spin.setToolTip(
            "One scheduler entry is one event processed by the simulation")
        self.entries_spin.setEnabled(False)
        self.entries_box.toggled.connect(self.entries_spin.setEnabled)
        form.addRow(self.entries_box, self.entries_spin)

        self._time_unit = units if units and units != "time" else "time"
        label = tr("Stop at time")
        if units and units != "time":
            label += f" ({units})"
        self.time_box = QCheckBox(label)
        self.time_spin = QDoubleSpinBox()
        self.time_spin.setDecimals(3)
        self.time_spin.setRange(current_time, 1e12)
        self.time_spin.setValue(current_time + 100.0)
        self.time_spin.setAccessibleName(label)
        self.time_spin.setEnabled(False)
        self.time_box.toggled.connect(self.time_spin.setEnabled)
        form.addRow(self.time_box, self.time_spin)

        boundary = QLabel(tr("Run boundary:"))
        lay.addWidget(boundary)
        self.run_stop_radio = QRadioButton(
            tr("Stop at the end of the current run"))
        self.run_next_radio = QRadioButton(
            tr("Continue into the next run, then stop at its end"))
        self.run_stop_radio.setChecked(True)
        self._run_group = QButtonGroup(self)
        self._run_group.addButton(self.run_stop_radio)
        self._run_group.addButton(self.run_next_radio)
        lay.addWidget(self.run_stop_radio)
        lay.addWidget(self.run_next_radio)
        if int(current_run) >= int(num_runs) or int(num_runs) <= 1:
            self.run_next_radio.setEnabled(False)
            self.run_next_radio.setToolTip(
                tr("This is the last configured run; there is no next run"))
        else:
            self.run_next_radio.setToolTip(
                tr("Crosses one run boundary: time limits restart in the "
                   "next run and the advance stops at its end unless a "
                   "breakpoint or limit stops earlier"))
        self.run_stop_radio.setToolTip(
            tr("A time limit applies to this run only"))
        self.time_warning = QLabel("")
        self.time_warning.setObjectName("SectionNote")
        self.time_warning.setWordWrap(True)
        self.time_warning.setStyleSheet(
            f"color: {active_colour()['warn']};")
        self.time_warning.setVisible(False)
        form.addRow(self.time_warning)
        self._run_end = run_end
        self.time_box.toggled.connect(self._sync_time_warning)
        self.time_spin.valueChanged.connect(self._sync_time_warning)
        note = QLabel(
            "The advance stops at the first breakpoint or limit, or at the "
            "chosen run boundary. A time limit stops at the first scheduler "
            "entry at or past the target, so the actual stop time can be "
            "later than the target. Time limits apply per run and reset at a "
            "run boundary.")
        note.setWordWrap(True)
        note.setObjectName("SectionNote")
        lay.addLayout(form)
        lay.addWidget(note)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        from raptor.gui.ui.dialog_help import add_help_to_box
        add_help_to_box(self, buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        from raptor.gui.ui.modality import fit_dialog
        fit_dialog(self, 440, 220)

    def _sync_time_warning(self, *_args) -> None:
        if not hasattr(self, "time_warning"):
            return
        if not self.time_box.isChecked() or self._run_end is None:
            self.time_warning.setText("")
            self.time_warning.setVisible(False)
            return
        if float(self.time_spin.value()) > float(self._run_end):
            self.time_warning.setText(tr(
                "⚠ Stop time is after the run end ({end:g} {unit}); the run "
                "will end first.").format(
                    end=float(self._run_end), unit=self._time_unit))
            self.time_warning.setVisible(True)
        else:
            self.time_warning.setText("")
            self.time_warning.setVisible(False)

    def limits(self) -> tuple[int | None, float | None]:
        entries = self.entries_spin.value() if self.entries_box.isChecked() \
            else None
        target = self.time_spin.value() if self.time_box.isChecked() else None
        return entries, target

    def cross_runs(self) -> bool:
        """True when the user chose to cross one run boundary."""
        return bool(self.run_next_radio.isChecked()
                    and self.run_next_radio.isEnabled())
