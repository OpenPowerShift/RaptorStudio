"""Results in the model file: the per-file setting, its status-bar
indicator and Remove Results from File.

One rule: results are stored only in model files the user saves, and only
an `.rbdz` takes new ones (in its `results/` entries). An `.rbds` keeps the
model only; an old `.rbds` that already holds results (under its `results`
key) still opens with them and keeps them when saved, until Remove Results
from File. A legacy `.rbd` cannot hold them. Whether an `.rbdz` saves the
results on screen is the file's own setting, "Save results in this file",
stored in the file only when on. It is off for a new model and for a file
without it, and on for a file that already holds results, so re-saving that
file never strips them silently.

The setting is one checkable command (`results.save_in_file`): the ribbon
button, the status-bar indicator's menu and the Save As dialog all show and
change it (it is not a File view tile; that view has Remove Results from
File).

Expects on `self`: `_current_file`, `_results`, `_statusbar`, `_dirty`,
`_commands`, `_save_results_action`, `_remove_results_action`,
`_clear_results_action`, `_write_model()`, `_mark_saved()`,
`_content_stamp()`, `_update_title()`, `_refresh_commands()`.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import QCheckBox, QMenu, QMessageBox, QToolButton

from raptor.gui import i18n
from raptor.gui.ui import msgbox

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtGui
    import PySide6.QtWidgets
    import raptor.gui.ui.results
else:
    _Base = object

def _suffix(path: str | None) -> str:
    return Path(path).suffix.lower() if path else ""


def file_results_state(path: str) -> tuple[bool, int]:
    """``(save results setting, bytes of results on disk)`` of a file.

    The size is what the results take in the file: an `.rbdz`'s result
    entries compressed, an `.rbds`'s result text. A file that cannot be read reports nothing.
    """
    suffix = _suffix(path)
    if suffix == ".rbdz":
        from raptor.core.fileio import rbdz
        size = rbdz.results_stored_size(path)
        try:
            manifest = rbdz.read_archive(path, with_results=False).manifest
        except Exception:  # noqa: BLE001 - opening it reports the problem
            manifest = {}
        return rbdz.saves_results(manifest, has_results=size > 0), size
    if suffix == ".rbds":
        from raptor.core.fileio import rbds
        from raptor.core.fileio.result_entries import payload_bytes
        on, texts = rbds.read_saved_results(path)
        return on, payload_bytes(texts)
    return False, 0


class ResultsFileMixin(_Base):
    """The "Save results in this file" setting and everything around it."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        _current_file: str | None
        _dirty: bool
        _results: raptor.gui.ui.results.ResultsDock
        _statusbar: PySide6.QtWidgets.QStatusBar
        _save_results_action: PySide6.QtGui.QAction
        _remove_results_action: PySide6.QtGui.QAction
        _clear_results_action: PySide6.QtGui.QAction
        _archive_baseline_file: str | None
        _rbd: Any  # really raptor.core.fileio.rbd.RbdFile | None
        def _write_model(self, path: str) -> bool: ...
        def _mark_saved(self, stamp: tuple[int, str | None, int]) -> None: ...
        def _content_stamp(self) -> tuple[int, str | None, int]: ...
        def _update_title(self) -> Any: ...
        def _refresh_commands(self, state: Any = ..., only: set[str] | None = ...) -> None: ...
        def _save_failed_text(self, exc: BaseException, path: str) -> str: ...
        def _save_file_as(self, suffix: str | None = ...) -> bool: ...
        def _screen_result_sources(self, progress: Any = ...) -> dict[str, Any]: ...
        def _queue_version_edits(self, edits: Any) -> None: ...

    # -- the setting ---------------------------------------------------
    def _can_hold_results(self, path: str | None = None) -> bool:
        """The file (default: the open one) can be given results: an
        `.rbdz`. An `.rbds` keeps the model only (an old one that already
        holds results keeps them until they are removed; it is never given
        new ones)."""
        return _suffix(path if path is not None
                       else self._current_file) == ".rbdz"

    def _saves_results(self, path: str | None = None) -> bool:
        """Whether a save to *path* (default: the open file) keeps results
        in it: the results on screen for an `.rbdz`; for an old `.rbds`
        that holds results, the ones it already holds."""
        suffix = _suffix(path if path is not None else self._current_file)
        return (suffix in (".rbds", ".rbdz")
                and bool(getattr(self, "_save_results", False)))

    def _file_holds_results(self) -> bool:
        return bool(self._current_file) and \
            getattr(self, "_file_results_bytes", 0) > 0

    def _results_removal_pending(self) -> bool:
        """The file holds results that its next Save removes: the setting
        is off (Remove Results from File, or turned off), or the results
        were cleared from the screen while it is on."""
        if not self._file_holds_results():
            return False
        if not self._can_hold_results():
            # An old .rbds keeps its own results until they are removed;
            # what is on screen does not matter to it.
            return not self._saves_results()
        return not self._saves_results() or not self._results.has_results()

    def _has_unsaved_changes(self) -> bool:
        """What the title's "*", the close prompt and Save Version go by:
        edits since the last save (`_dirty`), or a removal of the file's
        results that only the next Save carries out. The removal is part of
        the document, so it must survive anything that recomputes `_dirty`
        (an undo back to the clean state, a content stamp)."""
        return bool(getattr(self, "_dirty", False)
                    or getattr(self, "_debug_dirty", False)
                    or self._results_removal_pending())

    def _screen_results_size(self, suffix: str | None = None
                             ) -> tuple[int, bool]:
        """``(bytes, exact)`` of the results on screen as a file keeps them.

        The one size every place shows (status chip, Save Version dialog).
        Results that are the file's own report what the file holds (an
        `.rbdz`'s compressed entries, an `.rbds`'s text), exactly. Others
        are estimated the way the size warning does: `.rbds` text bytes, or
        the compressed size an `.rbdz` would take.
        """
        suffix = (suffix or _suffix(self._current_file)).lower()
        own = (getattr(self, "_file_results_generation", None)
               == getattr(self, "_content_generation", 0))
        if (own and self._file_holds_results()
                and suffix == _suffix(self._current_file)):
            return int(self._file_results_bytes), True
        if not self._results.has_results():
            return 0, False
        key = (getattr(self, "_content_generation", 0), suffix,
               self._results.run_id())
        cached = getattr(self, "_screen_size_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1], False
        from raptor.core.fileio import result_entries as re_

        def pump() -> None:
            from PySide6.QtCore import QEventLoop
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance()
            if app is not None:
                app.processEvents(
                    QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)

        sources = self._screen_result_sources(progress=pump)
        try:
            size = (re_.sources_payload_bytes(sources) if suffix == ".rbds"
                    else re_.estimate_compressed_sources(sources))
        except Exception:  # noqa: BLE001 - a size is a hint, never an error
            size = 0
        self._screen_size_cache = (key, size)
        return size, False

    def _reset_results_setting(self) -> None:
        """A new or just-opened model: off, nothing in a file (yet)."""
        self._save_results = False
        self._file_results_bytes = 0
        #: Version changes the next save of this .rbdz writes
        #: (`rbdz_versions.VersionEdits`), and the ids of versions kept on
        #: this computer that the save moves into it.
        self._pending_version_edits: Any = None
        self._migrating_ids: list[str] = []
        #: `_content_generation` when the results on screen were last read
        #: from or written to the file: they are the file's own until the
        #: results change again.
        self._file_results_generation: int | None = None

    def _note_results_saved(self, size: int) -> None:
        """A save wrote *size* bytes of results (0: none) to the file."""
        self._file_results_bytes = size
        self._file_results_generation = (
            getattr(self, "_content_generation", 0) if size else None)

    def _load_results_setting(self, path: str | None) -> None:
        """Read the setting, and the results the file holds, from *path*."""
        if not path:
            self._save_results, self._file_results_bytes = False, 0
        else:
            self._save_results, self._file_results_bytes = \
                file_results_state(path)
        self._update_results_indicator()

    def _set_save_results(self, on: bool) -> None:
        """The `results.save_in_file` command (ribbon, File view, status bar
        menu). Changing it changes what the file stores, so the document
        has unsaved changes until the next Save."""
        on = bool(on)
        if on == bool(getattr(self, "_save_results", False)) or \
                not self._can_hold_results():       # an .rbds: model only
            self._update_results_indicator()
            return
        self._save_results = on
        if self._current_file:
            self._dirty = True
            self._update_title()
        name = Path(self._current_file or "").name
        self._statusbar.showMessage(
            (i18n.tr("{name} will save the results on screen when you save")
             if on else
             i18n.tr("{name} will not save results; the next Save writes "
                     "the model only")).format(name=name), 6000)
        self._update_results_indicator()

    # -- the indicator -------------------------------------------------
    #: Indicator states whose next Save loses results the user may expect
    #: to keep: drawn in amber. Every other state is the bar's own colour.
    _RESULTS_CHIP_WARN = frozenset({"removed", "keeps"})

    def _build_results_indicator(self) -> None:
        """The status bar's results-in-file chip and its menu.

        Icon only: a disk with a corner mark per state (see
        `icons.results_file_state_icon`). The sentence it stands for is its
        tooltip and its accessible name, so nothing is lost to a screen
        reader, and the bar's message keeps the width the words took.
        Only the states with something to act on show the chip."""
        from PySide6.QtCore import QSize, Qt
        button = QToolButton()
        button.setObjectName("results_file_chip")
        button.setAutoRaise(True)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        button.setIconSize(QSize(16, 16))
        button.setAccessibleName(i18n.tr("Results in the model file"))
        button.setStyleSheet(
            "QToolButton { padding: 0 4px; border: none;"
            " background: transparent; }"
            " QToolButton::menu-indicator { image: none; width: 0; }")
        menu = QMenu(button)
        menu.setObjectName("results_file_menu")
        # In a menu the setting shows a tick box, not its ribbon icon (Qt
        # draws a checked icon only as a faint frame).
        self._save_results_action.setIconVisibleInMenu(False)
        menu.addAction(self._save_results_action)
        menu.addAction(self._remove_results_action)
        button.setMenu(menu)
        button.setVisible(False)
        self._results_chip = button
        #: The state the chip shows ("" while hidden), for tests and docs.
        self._results_chip_state = ""
        self._statusbar.addPermanentWidget(button)

    def _results_indicator_text(self) -> tuple[str, str]:
        """``(sentence, explanation)`` for the indicator; ``("", "")`` when
        nothing is shown."""
        _state, text, tip = self._results_indicator_state()
        return text, tip

    def _results_indicator_state(self) -> tuple[str, str, str]:
        """``(state, sentence, explanation)`` of the results in the file.

        *state* is the chip's glyph: ``saved``, ``pending`` (the next Save
        writes them), ``removed`` (the next Save drops them), ``keeps``
        (an old .rbds keeps its earlier results), or ``""`` when there is
        nothing to act on. The two informational states, "not kept in
        .rbds" and "not saved in file", keep their sentence (the Save
        message and the ribbon command say the same) but show no chip."""
        from raptor.core.history import format_bytes
        results = self._results
        shown = results.has_results()
        in_file = self._file_holds_results()
        if not shown and not in_file:
            return "", "", ""
        saves = self._saves_results()
        own = (getattr(self, "_file_results_generation", None)
               == getattr(self, "_content_generation", 0))
        name = Path(self._current_file or "").name
        if in_file and (not saves or not shown):
            tip = i18n.tr("The file still holds results; they are removed "
                          "when you next save.")
            return ("removed", i18n.tr("Results: removed on next Save"),
                    tip.format(name=name))
        if saves and shown and own and in_file:
            return ("saved",
                    i18n.tr("Results: saved in file ({size})").format(
                        size=format_bytes(self._file_results_bytes)),
                    i18n.tr("The results on screen are saved in {name}, "
                            "where they take {size}.")
                    .format(name=name,
                            size=format_bytes(self._file_results_bytes)))
        if saves and in_file and not self._can_hold_results():
            # An old .rbds holding results: a Save writes ITS results back,
            # never the ones from a newer run.
            return ("keeps",
                    i18n.tr("Results: file keeps its earlier results"),
                    i18n.tr("The results on screen are not kept in an "
                            ".rbds, which holds the model only; {name} "
                            "keeps the earlier results it already holds. "
                            "Remove Results from File cleans the file. "
                            "Save As .rbdz keeps the new results.")
                    .format(name=name))
        if saves:
            size = format_bytes(self._screen_results_size()[0])
            return ("pending",
                    i18n.tr("Results: not yet saved (about {size} when "
                            "saved)").format(size=size),
                    i18n.tr("The results on screen are not in {name} yet; "
                            "the next Save writes them, about {size}.")
                    .format(name=name, size=size))
        if not self._current_file:
            tip = i18n.tr("Save the model as .rbdz with \"Save results in "
                          "this file\" to keep these results.")
        elif _suffix(self._current_file) == ".rbds":
            return ("", i18n.tr("Results: not kept in .rbds"),
                    i18n.tr("An .rbds keeps the model only. Use Save As to "
                            "save an .rbdz, which keeps results and may keep "
                            "them with a saved version."))
        elif not self._can_hold_results():
            tip = i18n.tr("An .rbd file cannot hold results. Save As .rbdz "
                          "to keep them.")
        else:
            tip = i18n.tr("{name} does not save results. Turn on \"Save "
                          "results in this file\" to keep them.").format(
                              name=name)
        return "", i18n.tr("Results: not saved in file"), tip

    def _update_results_indicator(self) -> None:
        """Bring the indicator, the shared command's check mark and the
        Clear Results tooltip in step with the window."""
        action = getattr(self, "_save_results_action", None)
        if action is not None:
            # No signal blocking: the toggled handler returns at once when
            # the state already matches, and the File view tile and the
            # status-bar menu follow the action's own signals.
            action.setChecked(self._saves_results())
        chip = getattr(self, "_results_chip", None)
        if chip is not None:
            self._paint_results_chip(chip, *self._results_indicator_state())
        if getattr(self, "_results", None) is not None:
            self._results.set_replace_hint(self._saves_results())
        self._sync_clear_results_tip()
        if getattr(self, "_commands", None) is not None:
            self._refresh_commands(
                only={"file_has_results", "can_save_results_in_file"})

    def _paint_results_chip(self, chip: Any, state: str, text: str,
                            tip: str) -> None:
        """Glyph, tooltip and accessible text for one indicator state."""
        self._results_chip_state = state
        chip.setVisible(bool(state))
        if not state:
            chip.setText("")
            chip.setToolTip("")
            chip.setAccessibleName(i18n.tr("Results in the model file"))
            chip.setAccessibleDescription("")
            return
        from raptor.gui.resources import icons
        from raptor.gui.resources.design_tokens import active_colour
        # The chip's glyph sits on the status bar, so it uses the bar's
        # theme-aware text colour (and the theme's own amber warning shade,
        # which is darker in light than in dark).
        c = active_colour()
        colour = (c["warn"] if state in self._RESULTS_CHIP_WARN
                  else c["status_text"])
        chip.setIcon(icons.results_file_state_icon(state, colour))
        # The sentence stays the button's text (an icon-only button does not
        # draw it) so accessibility tools and tests read it.
        chip.setText(text)
        chip.setToolTip(f"{text}\n{tip}" if tip else text)
        # A screen reader announces the state itself, then why.
        chip.setAccessibleName(text)
        chip.setAccessibleDescription(tip)

    def _sync_clear_results_tip(self) -> None:
        """Clear Results empties the screen only; its tooltip says what the
        file still holds."""
        action = getattr(self, "_clear_results_action", None)
        if action is None:
            return
        base = action.property("baseTip")
        if base is None:
            base = action.toolTip()
            suffix = action.property("unmetSuffix") or ""
            if suffix and base.endswith(suffix):
                base = base[:-len(suffix)]
            action.setProperty("baseTip", base)
        note = ""
        if self._file_holds_results():
            note = (i18n.tr("The file still holds its saved results; the "
                            "next Save writes it without them.")
                    if self._saves_results() else
                    i18n.tr("The file still holds its saved results until "
                            "you save it."))
        # While the command is unavailable the registry's reason follows;
        # the file note only makes sense when there is something to clear.
        suffix = action.property("unmetSuffix") or ""
        if suffix:
            note = ""
        action.setToolTip(base + (f"\n{note}" if note else "") + suffix)

    # -- writing ---------------------------------------------------------
    def _result_sources(self, path: str) -> dict[str, Any] | None:
        """The result entries a save to *path* writes ({} for none), or None
        to cancel the save because it would lose results it cannot replace.
        """
        if not self._saves_results(path):
            return {}
        sources = dict(self._results.archive_payload() or {})
        # Keep entries from the opened file that the dock does not
        # regenerate (ids, data files, future entries) -- but only while the
        # results on screen ARE that file's. After a new run they belong to
        # another run: merging them put the old run's event log or drivers
        # beside the new run's figures.
        showing_file = bool(getattr(self._results, "_archive_source", ""))
        old_files = (getattr(self, "_archive_files", None) or {}) \
            if showing_file else {}
        for name, source in old_files.items():
            sources.setdefault(name, source)
        if not sources and showing_file and \
                getattr(self, "_archive_had_results", False):
            msgbox.warning(
                self, "Saved Results Not Replaced",
                "This file's saved results could not be restored, so saving "
                "here would discard them. Use Save As to a new file, or "
                "re-open the file to recover them.")
            return None
        return sources

    # -- Remove Results from File -----------------------------------------
    def _version_results_in_file(self, path: str) -> tuple[int, int]:
        """``(versions with results, their bytes in the file)`` of an
        .rbdz; (0, 0) for any other file."""
        if _suffix(path) != ".rbdz":
            return 0, 0
        from raptor.core.fileio.rbdz_versions import usage
        use = usage(path)
        return use.with_results, use.version_results_bytes

    def _ask_remove_results(self, name: str, versions: int, size: int,
                            deferred: bool = False) -> bool | None:
        """Remove Results with the versions' results offered too: None
        (cancelled), else whether to remove those as well. A method of its
        own so tests answer it without a dialog."""
        box = self._remove_results_box(name, versions, size, deferred)
        i18n.exec_translated(box)
        answer = box.property("answer")
        check = box.findChild(QCheckBox, "RemoveResultsVersionsBox")
        also = bool(check is not None and check.isChecked())
        box.deleteLater()
        return also if answer == "remove" else None

    @staticmethod
    def _remove_results_text(name: str, deferred: bool) -> str:
        if deferred:
            return i18n.tr(
                "Remove the saved results from {name} when you next save? "
                "{name} has unsaved changes, so the file keeps its results "
                "until then. The model is not changed.").format(name=name)
        return i18n.tr("Remove the saved results from {name}? The model "
                       "is not changed.").format(name=name)

    def _remove_results_box(self, name: str, versions: int, size: int,
                            deferred: bool = False) -> QMessageBox:
        from raptor.core.history import format_bytes
        box = QMessageBox(self)
        box.setObjectName("RemoveResultsBox")
        # Plain buttons, no standard icons: the green tick and red cross
        # made Cancel look like the dangerous choice.
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(i18n.tr("Remove Results from File"))
        box.setText(self._remove_results_text(name, deferred))
        text = (i18n.tr("Also remove the results kept with saved versions "
                        "({n} version, {size})") if versions == 1 else
                i18n.tr("Also remove the results kept with saved versions "
                        "({n} versions, {size})"))
        # Parented to the box: `setCheckBox` does not take it over from
        # Python, and an unowned check box was destroyed under the dialog.
        check = QCheckBox(text.format(n=versions, size=format_bytes(size)),
                          box)
        check.setObjectName("RemoveResultsVersionsBox")
        check.setChecked(False)
        box.setCheckBox(check)
        remove = box.addButton(i18n.tr("Remove results"),
                               QMessageBox.ButtonRole.AcceptRole)
        remove.clicked.connect(lambda: box.setProperty("answer", "remove"))
        cancel = box.addButton(i18n.tr("Cancel"),
                               QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        return box

    @staticmethod
    def _removal_message(name: str, n: int, *, deferred: bool) -> str:
        """The status-bar line after Remove Results from File; *n* is how
        many saved versions lost their results too (0: none)."""
        if deferred:
            text = (i18n.tr("The next Save removes the saved results from "
                            "{name}.") if n == 0 else
                    i18n.tr("The next Save removes the saved results from "
                            "{name} and from {n} saved version.") if n == 1
                    else i18n.tr("The next Save removes the saved results "
                                 "from {name} and from {n} saved "
                                 "versions."))
        else:
            text = (i18n.tr("Removed the saved results from {name}; the "
                            "results on screen are unchanged") if n == 0 else
                    i18n.tr("Removed the saved results from {name} and from "
                            "{n} saved version; the results on screen are "
                            "unchanged") if n == 1 else
                    i18n.tr("Removed the saved results from {name} and from "
                            "{n} saved versions; the results on screen are "
                            "unchanged"))
        return text.format(name=name, n=n)

    def _confirm_remove_results(self, path: str, deferred: bool
                                ) -> tuple[bool, int]:
        """Ask, then ``(go ahead, versions whose results go too)``."""
        from raptor.gui.ui.dialogs import question_box
        name = Path(path).name
        versions_with, versions_size = self._version_results_in_file(path)
        if not versions_with:
            ok = question_box(
                self, i18n.tr("Remove Results from File"),
                self._remove_results_text(name, deferred),
                yes_text=i18n.tr("Remove results"), no_text=i18n.tr("Cancel"),
                icons=False)
            return bool(ok), 0
        # An .rbdz whose versions keep results too: offer those.
        args = (name, versions_with, versions_size)
        answer = (self._ask_remove_results(*args, True) if deferred
                  else self._ask_remove_results(*args))
        if answer is None:
            return False, 0
        return True, versions_with if answer else 0

    def _remove_results_from_file(self) -> bool:
        """File ▸ Remove Results from File…: the file stops saving results
        and loses the ones it holds; the results on screen stay. With
        unsaved changes the removal waits for the next Save (the box and
        the status-bar chip say so)."""
        path = self._current_file
        if not path or not self._file_holds_results() or \
                not self._saves_results():
            return False
        name = Path(path).name
        deferred = bool(getattr(self, "_dirty", False))
        go, n = self._confirm_remove_results(path, deferred)
        if not go:
            return False
        if n:
            from raptor.core.fileio.rbdz_versions import VersionEdits
            self._queue_version_edits(VersionEdits(drop_all_results=True))
        self._save_results = False
        if deferred:
            # Other unsaved changes: writing now would save them too.
            self._update_title()
            self._statusbar.showMessage(
                self._removal_message(name, n, deferred=True), 8000)
            self._update_results_indicator()
            return True
        try:
            stamp = self._content_stamp()
            if not self._write_model(path):
                self._dirty = True
                self._update_title()
                self._update_results_indicator()
                return False
        except Exception as exc:  # noqa: BLE001 - say why, keep the window
            self._dirty = True
            self._update_title()
            msgbox.critical(self, "Save Failed",
                            self._save_failed_text(exc, path))
            self._update_results_indicator()
            return False
        self._mark_saved(stamp)
        self._update_title()
        self._load_results_setting(path)
        self._statusbar.showMessage(
            self._removal_message(name, n, deferred=False), 8000)
        return True
