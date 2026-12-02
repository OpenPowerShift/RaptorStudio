"""Save Version (an `.rbdz`): label, description, and whether the version
keeps the results on screen.

An `.rbdz` keeps its versions inside the file, so saving a version writes
the file: the model as it is on screen becomes the file's model, and the
version is added beside it. The dialog says so when the document has
unsaved changes. The results box starts at the file's "Save results in this
file" setting and is disabled, with the reason, when there are no results.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
    QPlainTextEdit, QVBoxLayout,
)

from raptor.gui import i18n


@dataclass(frozen=True)
class SaveVersionChoice:
    label: str = ""
    description: str = ""
    include_results: bool = False


class SaveVersionDialog(QDialog):
    """See the module docstring; `choice()` reads the answers."""

    def __init__(self, parent: Any, *, file_name: str, runs: int,
                 size_text: str = "", default_include: bool = False,
                 dirty: bool = False, results_stale: bool = False,
                 model_only: bool = False):
        super().__init__(parent)
        self.setObjectName("SaveVersionDialog")
        self.setWindowTitle(i18n.tr("Save Version — {name}").format(
            name=file_name))
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        intro = QLabel(
            i18n.tr("The version is kept on this computer, not in the "
                    "file.") if model_only else
            i18n.tr("The version is kept inside {name}, so it travels with "
                    "the file.").format(name=file_name))
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.label_edit = QLineEdit()
        self.label_edit.setObjectName("SaveVersionLabel")
        self.label_edit.setPlaceholderText(i18n.tr("Optional"))
        self.label_edit.setMaxLength(200)
        form.addRow(i18n.tr("Label:"), self.label_edit)
        self.description_edit = QPlainTextEdit()
        self.description_edit.setObjectName("SaveVersionDescription")
        self.description_edit.setPlaceholderText(i18n.tr(
            "Optional: why this version matters (Markdown)"))
        self.description_edit.setTabChangesFocus(True)
        self.description_edit.setFixedHeight(90)
        if model_only:
            # A version of an .rbds takes a label only (describe it in the
            # History window afterwards).
            self.description_edit.setParent(self)
            self.description_edit.hide()
        else:
            form.addRow(i18n.tr("Description:"), self.description_edit)
        lay.addLayout(form)
        if model_only:
            # An .rbds's versions (History, on this computer) are the model
            # only: no results box, just a note that they stay out.
            self._add_model_only_note(lay)
        else:
            self._add_results(lay, runs, size_text, default_include)
            self._stale = bool(results_stale)
            self._sync_stale()
        from raptor.gui.resources.design_tokens import active_colour
        self.dirty_note = QLabel(i18n.tr(
            "{name} has unsaved changes. Saving the version also saves the "
            "file, with the model as it is on screen.").format(
                name=file_name))
        self.dirty_note.setObjectName("SaveVersionDirtyNote")
        self.dirty_note.setWordWrap(True)
        self.dirty_note.setStyleSheet(f"color: {active_colour()['warn']};")
        lay.addWidget(self.dirty_note)
        self.dirty_note.setVisible(dirty)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel)
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        save.setText(i18n.tr("Save Version"))
        save.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addSpacing(4)
        lay.addWidget(buttons)
        self.setMinimumWidth(480)

    def _add_model_only_note(self, lay: QVBoxLayout) -> None:
        from raptor.gui.resources.design_tokens import active_colour
        self.results_box = QCheckBox()      # never shown; choice() reads it
        self.results_box.setVisible(False)
        self.results_box.setEnabled(False)
        self.model_only_note = QLabel(i18n.tr(
            "Versions of an .rbds keep the model only. An .rbdz keeps "
            "results with each version."))
        self.model_only_note.setObjectName("SaveVersionModelOnlyNote")
        self.model_only_note.setWordWrap(True)
        self.model_only_note.setStyleSheet(
            f"color: {active_colour()['muted']};")
        lay.addWidget(self.model_only_note)

    def _add_results(self, lay: QVBoxLayout, runs: int, size_text: str,
                     default_include: bool) -> None:
        if runs == 1:
            text = i18n.tr("Include the results on screen ({runs:,} run, "
                           "about {size})")
        else:
            text = i18n.tr("Include the results on screen ({runs:,} runs, "
                           "about {size})")
        self.results_box = QCheckBox(
            text.format(runs=runs, size=size_text) if runs
            else i18n.tr("Include the results on screen"))
        self.results_box.setObjectName("SaveVersionResults")
        self.results_box.setChecked(bool(runs) and default_include)
        self.results_box.setEnabled(bool(runs))
        lay.addWidget(self.results_box)
        from raptor.gui.resources.design_tokens import active_colour
        colours = active_colour()
        self.results_reason = QLabel(i18n.tr(
            "There are no results on screen to keep. Run the model first to "
            "keep its results with the version."))
        self.results_reason.setObjectName("SaveVersionResultsReason")
        self.results_reason.setWordWrap(True)
        self.results_reason.setStyleSheet(f"color: {colours['muted']};")
        self.results_reason.setContentsMargins(22, 0, 0, 0)
        lay.addWidget(self.results_reason)
        self.results_reason.setVisible(not runs)
        self.stale_note = QLabel(i18n.tr(
            "The results on screen were produced before your unsaved "
            "edits, so they may not match the model saved with this "
            "version."))
        self.stale_note.setObjectName("SaveVersionStaleNote")
        self.stale_note.setWordWrap(True)
        self.stale_note.setStyleSheet(f"color: {colours['warn']};")
        self.stale_note.setContentsMargins(22, 0, 0, 0)
        lay.addWidget(self.stale_note)
        self._stale = False
        self.results_box.toggled.connect(self._sync_stale)

    def _sync_stale(self, *_args: Any) -> None:
        """The warning shows only while the results are to be included."""
        self.stale_note.setVisible(
            self._stale and self.results_box.isChecked()
            and self.results_box.isEnabled())

    def choice(self) -> SaveVersionChoice:
        return SaveVersionChoice(
            label=self.label_edit.text(),
            description=self.description_edit.toPlainText(),
            include_results=(self.results_box.isEnabled()
                             and self.results_box.isChecked()))


def ask_save_version(parent: Any, **kwargs: Any) -> SaveVersionChoice | None:
    """The dialog, run modally; None when cancelled. Tests replace this."""
    dialog = SaveVersionDialog(parent, **kwargs)
    try:
        if i18n.exec_translated(dialog) != QDialog.DialogCode.Accepted:
            return None
        return dialog.choice()
    finally:
        dialog.deleteLater()
