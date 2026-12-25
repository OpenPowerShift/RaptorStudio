"""Autosave and crash recovery for the open model.

Expects on `self`: `_rbd`, `_current_file`, `_dirty`."""
from __future__ import annotations

import logging

from typing import TYPE_CHECKING, Any


from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel

from raptor.core.fileio import rbds as rbds_io
from raptor.gui import recovery
from raptor.gui.ui import msgbox

log = logging.getLogger(__name__)




if TYPE_CHECKING:
    # Mixin methods call Qt on `self`; type-check them as a main window.
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtCore
    import PySide6.QtGui
    import PySide6.QtWidgets
    import raptor.gui.ui.diagram
    import raptor.gui.ui.inspector
else:
    _Base = object


class AutosaveMixin(_Base):
    """Autosave and crash recovery for the open model."""

    #: Leftover copies left unmentioned when the program was started with a
    #: model, and the most listed by name in the question.
    _RECOVERY_QUIET_LIMIT = 10

    #: The status bar's note while auto-save is failing, once it has.
    _autosave_warning: QLabel | None = None

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        _autosave_timer: PySide6.QtCore.QTimer
        _diagram_dock: raptor.gui.ui.diagram.DiagramDock
        _dirty: bool
        _inspector: raptor.gui.ui.inspector.InspectorDock
        def _load_into_app(self, rbd: Any, path: Any) -> Any: ...
        def _open_model_any(self, path: str) -> Any: ...
        def _prefs(self) -> dict: ...
        _rbd: Any  # really raptor.core.fileio.rbd.RbdFile | None
        def _spawn_window(self) -> Any: ...
        _statusbar: PySide6.QtWidgets.QStatusBar
        _undo_stack: PySide6.QtGui.QUndoStack
        def _update_title(self) -> Any: ...

    def _apply_autosave_timer(self):
        prefs = self._prefs()
        if prefs["autosave"]:
            self._autosave_timer.start(prefs["autosave_min"] * 60_000)
        else:
            self._autosave_timer.stop()
            self._note_autosave(None)

    def _recovery_path(self):
        from raptor.gui.state_dir import state_dir
        # `.rbds` (not the old `.rbd`): autosave must never silently drop
        # annotations, formulas/rates or the display-unit preference the
        # legacy format cannot carry. The extension also selects
        # `rbds_io` in `_open_model_any`.
        # One copy per window of each running program, or two windows would
        # overwrite each other's, and closing one would delete the other's.
        n = max(1, getattr(self, "_window_serial", 1))
        # A private folder in the user's profile, not the shared temp
        # directory: there anyone could plant a "recovery copy" for the next
        # session to offer, or a symlink for autosave to write through.
        return str(recovery.copy_path(state_dir("recovery"), n))

    def _clear_recovery(self):
        """Delete this window's own recovery copy on a clean exit: the
        model was saved, or the user chose to discard it. Copies of other
        windows, and those answered "Not now", have other names."""
        try:
            Path(self._recovery_path()).unlink()
        except OSError:
            pass

    def _check_recovery(self):
        """Offer to open the recovery copies left by a previous session's
        crash. One is written per window for every dirty model (saved or
        not) and deleted when that window closes cleanly, so a copy no
        running program owns means a crash. The first window asks once for
        all of them; each opens in a window of its own, as unsaved work.
        "Not now" keeps them, to be offered at the next launch."""
        if getattr(self, "_window_serial", 1) > 1:
            return
        # A load is in progress (its indicator pumps the event loop, so
        # this 600 ms startup timer can come due mid-load, before the new
        # model is assigned): look again once it has finished.
        if getattr(self, "_loading_model", False):
            QTimer.singleShot(600, self._check_recovery)
            return
        try:
            paths = [str(p) for p in recovery.leftover_copies(
                Path(self._recovery_path()).parent)]
        except OSError:
            return
        # The user started with a model of their own: asking on top of it
        # would be noise, unless copies are piling up unseen.
        few = 0 if getattr(self, "_rbd", None) is None \
            else self._RECOVERY_QUIET_LIMIT
        if len(paths) <= few:
            return
        from raptor.gui.ui.dialogs import question_box
        many = len(paths) > 1
        listed = paths[:self._RECOVERY_QUIET_LIMIT]
        if len(paths) > len(listed):
            listed.append("…")
        if not question_box(
                self, "Recovery Copy Found",
                (f"{len(paths)} auto-saved recovery copies from a previous "
                 f"session exist.\n\nOpen them now?\n\n" if many else
                 "An auto-saved recovery copy from a previous session "
                 "exists.\n\nOpen it now?\n\n") + "\n".join(listed),
                yes_text="Open recovery cop" + ("ies" if many else "y"),
                no_text="Not now", default_yes=True):
            return
        for path in paths:
            self._open_recovery_copy(path)

    def _open_recovery_copy(self, path: str) -> None:
        """Open one leftover copy as unsaved work, here or in a new window."""
        try:
            rbd = self._open_model_any(path)
        except Exception as e:
            # Kept, and said: it may still be readable by other means. One
            # that has gone was opened by another running program.
            if Path(path).exists():
                msgbox.critical(
                    self, "Open Failed", f"Could not open {path}:\n\n{e}")
            return
        target = self if self._rbd is None else self._spawn_window()
        target._load_into_app(rbd, None)
        recovery.adopt(Path(path), Path(target._recovery_path()))
        # Nothing on disk but the copy holds this model, so not even an
        # undo back to here is a saved state.
        target._undo_stack.resetClean()
        target._dirty = True
        target._update_title()
        target._statusbar.showMessage(
            "Recovered unsaved model — Save As to keep it")

    def _autosave_tick(self):
        """Write a separate rolling recovery copy -- only when dirty.
        Deliberately never touches the user's own file, matching the
        Raptor 7, whose autosave went to a dedicated crash file so
        "close without saving" always worked. Routing through the .rbds
        writer and a recovery path avoids overwriting an open .rbds with
        legacy .rbd text, mutating the live model in place, and dropping
        annotations."""
        if self._rbd is None:
            return
        if getattr(self, "_loading_model", False):
            # A load is replacing the model; the old one's recovery copy
            # is not this session's unsaved work.
            return
        if getattr(self, "_save_in_progress", False):
            return
        if getattr(self, "_run_in_progress", False):
            # Never write back into a model a live engine is reading.
            return
        # A pending Comment draft is not in `_dirty` yet. Flush it BEFORE
        # deciding there is nothing to save, or a clean model with only a
        # just-typed comment would leave no recovery copy at all.
        self._inspector.flush_pending_comment()
        if not self._dirty:
            self._note_autosave(None)       # nothing unsaved to lose
            return
        try:
            # Recovery must include a comment still inside its debounce
            # window, same rule as `_write_model`.
            self._diagram_dock.view.write_back_to_rbd(self._rbd)
            # Mandatory or deleted annotations would survive in the
            # recovery file (same rule as `_write_model`).
            self._diagram_dock.view.write_back_annotations()
            path = self._recovery_path()
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            rbds_io.save_rbds(self._rbd, path)
            self._note_autosave(None)
            self._statusbar.showMessage(
                f"Auto-saved recovery copy — {path} "
                f"(restored automatically after a crash)", 8000)
        except Exception as exc:  # noqa: BLE001 - must never crash the session
            log.warning("auto-save could not write the recovery copy",
                        exc_info=True)
            self._note_autosave(exc)

    def _note_autosave(self, failure: Exception | None) -> None:
        """Say in the status bar that there is no current recovery copy,
        from the first failed auto-save until one succeeds: a message there
        would be gone before anyone looked, a dialog would interrupt."""
        if failure is None:
            if self._autosave_warning is not None:
                self._autosave_warning.hide()
            return
        if self._autosave_warning is None:
            self._autosave_warning = QLabel("⚠ Auto-save failed")
            self._autosave_warning.setStyleSheet(
                "QLabel { padding: 0 6px; font-weight: 600; }")
            self._statusbar.addPermanentWidget(self._autosave_warning)
        self._autosave_warning.setToolTip(
            f"The recovery copy could not be written, so a crash would lose "
            f"your unsaved changes. Save the model yourself.\n\n{failure}")
        self._autosave_warning.show()
