"""Save As options: bring the versions along, save the results in the file.

Versions live inside an `.rbds` or `.rbdz`, so a file saved under a new
name or format starts with none unless they are copied.  Between two
`.rbdz` files they keep their results; an `.rbds` keeps their models only,
which the dialog says.  An `.rbdz` can also carry the results on screen;
the file's "Save results in this file" setting (`results_file_mixin`)
shows and changes that.  This small dialog asks only the questions that
apply; otherwise Save As goes ahead with the defaults.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout,
)

from raptor.gui import i18n


@dataclass(frozen=True)
class SaveOptions:
    #: Copy the old file's versions into the new file's history.
    copy_versions: bool = True
    #: The new file saves the results on screen ("Save results in this
    #: file"); False: the model only. Only read when the question was asked.
    include_results: bool = False


class SaveOptionsDialog(QDialog):
    """The questions Save As asks before writing; see `ask_save_options`."""

    def __init__(self, parent: Any, *, new_name: str, old_name: str,
                 versions: int, results_runs: int | None,
                 results_on: bool = False,
                 versions_results_dropped: bool = False,
                 versions_results_count: int = 0,
                 versions_results_bytes: int = 0,
                 screen_results_dropped: bool = False,
                 target_versions: int = 0):
        super().__init__(parent)
        self.setObjectName("SaveOptionsDialog")
        self.setWindowTitle(i18n.tr("Save Options"))
        lay = QVBoxLayout(self)
        lay.setSpacing(6)
        lay.addWidget(self._heading(new_name))
        if target_versions:
            self._add_target_warning(lay, new_name, target_versions)
        self.versions_box: QCheckBox | None = None
        self.versions_warning: QLabel | None = None
        self.versions_results_note: QLabel | None = None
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
            # Left-aligned, not stretched: the focus frame hugs the label.
            lay.addWidget(box, 0, Qt.AlignmentFlag.AlignLeft)
            lay.addWidget(warning)
            self.versions_box, self.versions_warning = box, warning
            if versions_results_dropped:
                # Only an .rbdz keeps results with its versions.
                note = self._versions_results_note(
                    new_name, versions_results_count, versions_results_bytes)
                note.setObjectName("SaveOptionsVersionsResultsNote")
                note.setStyleSheet(f"color: {active_colour()['muted']};")
                note.setContentsMargins(22, 0, 0, 0)
                box.toggled.connect(note.setVisible)
                lay.addWidget(note)
                self.versions_results_note = note
        if results_runs is not None:
            self._add_results_box(lay, results_runs, results_on)
        self.screen_results_note = (self._add_screen_results_note(lay)
                                    if screen_results_dropped else None)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel)
        from raptor.gui.ui.dialog_help import add_help_to_box
        add_help_to_box(self, buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        save.setDefault(True)
        save.setAutoDefault(True)
        lay.addSpacing(6)
        lay.addWidget(buttons)
        self.setMinimumWidth(460)

    @staticmethod
    def _add_target_warning(lay: QVBoxLayout, new_name: str, count: int
                            ) -> None:
        text = (i18n.tr(
            "{new} already holds 1 version; saving over it replaces that "
            "version.") if count == 1 else i18n.tr(
            "{new} already holds {n} versions; saving over it replaces "
            "them."))
        warn = QLabel(text.format(new=new_name, n=count))
        warn.setWordWrap(True)
        warn.setObjectName("SaveOptionsTargetVersionsWarning")
        from raptor.gui.resources.design_tokens import active_colour
        warn.setStyleSheet(f"color: {active_colour()['warn']};")
        lay.addWidget(warn)

    @staticmethod
    def _add_screen_results_note(lay: QVBoxLayout) -> QLabel:
        """Up front: the results on screen do not go into an .rbds."""
        from raptor.gui.resources.design_tokens import active_colour
        note = QLabel(i18n.tr(
            "An .rbds keeps the model only: the results on screen are "
            "not saved in it."))
        note.setObjectName("SaveOptionsScreenResultsNote")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {active_colour()['muted']};")
        lay.addWidget(note)
        return note

    @staticmethod
    def _heading(new_name: str) -> QLabel:
        heading = QLabel(i18n.tr("Options for saving {name}").format(
            name=new_name))
        heading.setObjectName("SaveOptionsHeading")
        heading.setWordWrap(True)
        font = heading.font()
        font.setBold(True)
        heading.setFont(font)
        return heading

    @staticmethod
    def _versions_results_note(new_name: str, count: int, size: int
                               ) -> QLabel:
        """Which versions lose their results in the new format, and how
        much."""
        from raptor.core.history import format_bytes
        if count:
            text = (i18n.tr(
                "{n} version keeps results ({size}). Its copy in {new} is "
                "model only; the source file still has the results.")
                    if count == 1 else i18n.tr(
                "{n} versions keep results ({size}). Their copies in {new} "
                "are model only; the source file still has the results.")
                    ).format(n=count, size=format_bytes(size), new=new_name)
        else:
            text = i18n.tr(
                "{new} cannot keep the results saved with versions: the "
                "versions are brought along as models only.").format(
                    new=new_name)
        note = QLabel(text)
        note.setWordWrap(True)
        return note

    def _add_results_box(self, lay: QVBoxLayout, results_runs: int,
                         results_on: bool) -> None:
        """The file's "Save results in this file" setting."""
        if results_runs == 1:
            text = i18n.tr("Save results in this file ({runs:,} run on "
                           "screen)")
        elif results_runs:
            text = i18n.tr("Save results in this file ({runs:,} runs on "
                           "screen)")
        else:
            text = i18n.tr("Save results in this file (none on screen "
                           "yet)")
        box = QCheckBox(text.format(runs=results_runs))
        box.setObjectName("SaveOptionsResultsBox")
        box.setChecked(results_on)
        hint = QLabel(i18n.tr("The file will hold the model only."))
        hint.setWordWrap(True)
        hint.setObjectName("SaveOptionsResultsHint")
        from raptor.gui.resources.design_tokens import active_colour
        hint.setStyleSheet(f"color: {active_colour()['muted']};")
        hint.setContentsMargins(22, 0, 0, 0)
        box.toggled.connect(lambda on: hint.setVisible(not on))
        lay.addWidget(box, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(hint)
        # After it has a parent: a parentless widget shown is a window.
        hint.setVisible(not results_on)
        self.results_box, self.results_hint = box, hint

    def options(self) -> SaveOptions:
        return SaveOptions(
            copy_versions=(self.versions_box is None
                           or self.versions_box.isChecked()),
            include_results=(self.results_box is not None
                             and self.results_box.isChecked()))


def ask_save_options(parent: Any, *, new_name: str, old_name: str,
                     versions: int, results_runs: int | None,
                     results_on: bool = False,
                     versions_results_dropped: bool = False,
                     versions_results_count: int = 0,
                     versions_results_bytes: int = 0,
                     screen_results_dropped: bool = False,
                     target_versions: int = 0
                     ) -> SaveOptions | None:
    """Ask what Save As takes along; None when the user cancels.

    `versions` is how many versions the old file has that the new one would
    not (0: nothing to ask). `results_runs` is the run count of the results
    on screen (0: none) when the target can hold results (None: nothing to
    ask); `results_on` is the current setting, the box's starting state.
    `versions_results_dropped`: some of those versions keep results the
    new format cannot (an `.rbdz` brought to `.rbds`/`.rbd`); the dialog
    says they come along as models only. `target_versions` warns that
    saving over the target replaces versions already in it.
    With no question the defaults come back without a dialog, keeping the
    setting as it is.
    """
    if versions <= 0 and results_runs is None and not screen_results_dropped \
            and not target_versions:
        return SaveOptions(include_results=results_on)
    dialog = SaveOptionsDialog(parent, new_name=new_name, old_name=old_name,
                               versions=versions, results_runs=results_runs,
                               results_on=results_on,
                               versions_results_dropped=(
                                   versions_results_dropped),
                               versions_results_count=versions_results_count,
                               versions_results_bytes=versions_results_bytes,
                               screen_results_dropped=screen_results_dropped,
                               target_versions=target_versions)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.options()
    finally:
        dialog.deleteLater()
