"""Save As options: bring the versions along, keep the results in an archive.

Versions live in the per-user history store, keyed on where the file is
(`raptor.core.history`), so a file saved under a new name or format starts
with none unless they are copied. An .rbdz can carry the results on screen
or only the model. This small dialog asks both questions, and only when one
applies; otherwise Save As goes ahead with the defaults (versions copied,
results included).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout,
)

from raptor.gui import i18n


@dataclass(frozen=True)
class SaveOptions:
    #: Copy the old file's versions into the new file's history.
    copy_versions: bool = True
    #: An .rbdz carries the results on screen (False: the model only).
    include_results: bool = True


class SaveOptionsDialog(QDialog):
    """The questions Save As asks before writing; see `ask_save_options`."""

    def __init__(self, parent: Any, *, new_name: str, old_name: str,
                 versions: int, results_runs: int | None):
        super().__init__(parent)
        self.setObjectName("SaveOptionsDialog")
        self.setWindowTitle(i18n.tr("Save As — {name}").format(name=new_name))
        lay = QVBoxLayout(self)
        lay.setSpacing(6)
        self.versions_box: QCheckBox | None = None
        self.versions_warning: QLabel | None = None
        self.results_box: QCheckBox | None = None
        self.results_hint: QLabel | None = None
        if versions > 0:
            text = (i18n.tr("Bring the {n} saved version of {old} to {new}")
                    if versions == 1 else
                    i18n.tr("Bring the {n} saved versions of {old} to {new}"))
            box = QCheckBox(text.format(n=versions, old=old_name,
                                        new=new_name))
            box.setChecked(True)
            warning = QLabel(
                (i18n.tr("{new} will start with no versions. The version "
                         "stays with {old} and appears again when you "
                         "open it.") if versions == 1 else
                 i18n.tr("{new} will start with no versions. The {n} "
                         "versions stay with {old} and appear again when "
                         "you open it."))
                .format(n=versions, old=old_name, new=new_name))
            warning.setWordWrap(True)
            warning.setObjectName("SaveOptionsVersionsWarning")
            from raptor.gui.resources.design_tokens import active_colour
            warning.setStyleSheet(f"color: {active_colour()['warn']};")
            warning.setContentsMargins(22, 0, 0, 0)
            warning.setVisible(False)
            box.toggled.connect(lambda on: warning.setVisible(not on))
            lay.addWidget(box)
            lay.addWidget(warning)
            self.versions_box, self.versions_warning = box, warning
        if results_runs is not None:
            text = (i18n.tr("Include the results on screen ({runs:,} run)")
                    if results_runs == 1 else
                    i18n.tr("Include the results on screen ({runs:,} runs)"))
            box = QCheckBox(text.format(runs=results_runs))
            box.setChecked(True)
            hint = QLabel(i18n.tr("The archive will hold the model only."))
            hint.setWordWrap(True)
            hint.setObjectName("SaveOptionsResultsHint")
            from raptor.gui.resources.design_tokens import active_colour
            hint.setStyleSheet(f"color: {active_colour()['muted']};")
            hint.setContentsMargins(22, 0, 0, 0)
            hint.setVisible(False)
            box.toggled.connect(lambda on: hint.setVisible(not on))
            lay.addWidget(box)
            lay.addWidget(hint)
            self.results_box, self.results_hint = box, hint
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        save.setDefault(True)
        save.setAutoDefault(True)
        lay.addSpacing(6)
        lay.addWidget(buttons)
        self.setMinimumWidth(460)

    def options(self) -> SaveOptions:
        return SaveOptions(
            copy_versions=(self.versions_box is None
                           or self.versions_box.isChecked()),
            include_results=(self.results_box is None
                             or self.results_box.isChecked()))


def ask_save_options(parent: Any, *, new_name: str, old_name: str,
                     versions: int, results_runs: int | None
                     ) -> SaveOptions | None:
    """Ask what Save As takes along; None when the user cancels.

    `versions` is how many versions the old file has that the new one would
    not (0: nothing to ask). `results_runs` is the run count of the results
    on screen when the target is an .rbdz (None: nothing to ask). With
    neither question the defaults come back without a dialog.
    """
    if versions <= 0 and results_runs is None:
        return SaveOptions()
    dialog = SaveOptionsDialog(parent, new_name=new_name, old_name=old_name,
                               versions=versions, results_runs=results_runs)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.options()
    finally:
        dialog.deleteLater()
