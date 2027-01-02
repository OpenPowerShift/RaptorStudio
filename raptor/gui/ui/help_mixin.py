"""Help: shortcuts, the manual viewer, context help, About and issue reporting.

Expects on `self`: the window's docks, `_rbd` and `_statusbar`."""
from __future__ import annotations


from raptor.gui.ui import msgbox
from raptor.bundled import candidate_roots
import os
import platform
import weakref
from typing import TYPE_CHECKING, Any
from pathlib import Path
from PySide6.QtCore import (QUrl)
from PySide6.QtGui import (QDesktopServices)
from PySide6.QtWidgets import (
    QApplication, QMessageBox,
)





if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtWidgets
    import raptor.gui.widgets.ribbon
else:
    _Base = object


class HelpMixin(_Base):
    """Help: shortcuts, the manual viewer, context help, About and issue reporting."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        GITHUB_REPO_URL: str
        _current_file: str | None
        _help_viewer: Any  # really weakref.ReferenceType[Any] | None
        def _open_path(self, path: str) -> Any: ...
        _ribbon: raptor.gui.widgets.ribbon.Ribbon
        _shortcuts_window: PySide6.QtWidgets.QDialog
        _statusbar: PySide6.QtWidgets.QStatusBar

    def _open_pdf_manual(self) -> None:
        """Help > PDF Manual: open the bundled PDF in the system viewer.

        The PDF is the same document on every platform.  It is installed by
        the Windows installer's Start-menu shortcut, the Linux package's
        manual entry and this command; the command is the only route on
        macOS, where an app has no Start menu.
        """
        from raptor.bundled import manual_pdf
        path = manual_pdf()
        if path is None:
            self._statusbar.showMessage(
                "The PDF manual is not installed with this copy.", 6000)
            msg = QMessageBox(QApplication.activeModalWidget() or self)
            msg.setIcon(QMessageBox.Icon.Warning)
            msg.setWindowTitle("PDF manual not found")
            msg.setText(
                "The PDF manual is not installed with this copy of RAPTOR "
                "Studio.\n\nDownload the latest edition from the "
                "documentation site, or reinstall from a package that "
                "includes manual/raptor-studio-manual.pdf.")
            msg.setModal(False)
            msg.show()
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        self._statusbar.showMessage("Opened the PDF manual", 4000)

    def _open_shortcuts(self):
        """Help > Keyboard Shortcuts: the shortcut list in a themed window
        of the app's own. It used to write a crude HTML file (tables shown
        as raw "| a | b |" lines) and open it in the system browser."""
        from raptor.gui.ui.shortcuts_window import show_shortcuts
        for path in self._doc_candidates("KEYBOARD_SHORTCUTS.md"):
            if os.path.isfile(path):
                self._shortcuts_window = show_shortcuts(
                    self, Path(path).read_text(encoding="utf-8"),
                    getattr(self, "_shortcuts_window", None))
                return
        self._statusbar.showMessage("KEYBOARD_SHORTCUTS.md not found",
                                    6000)

    def _doc_candidates(self, name: str):
        """Possible on-disk locations of a bundled doc, nearest first.
        `raptor.bundled.candidate_roots` covers a checkout, a wheel's
        data-files placement (<venv>/docs, <user base>/new_docs) and, when
        frozen, the PyInstaller bundle root (_internal, where the spec
        puts new_docs/ and docs/)."""
        here = os.path.dirname(os.path.abspath(__file__))
        roots = [str(root / sub) for root in candidate_roots()
                 for sub in ("docs", "new_docs")]
        roots += [
            os.path.join(here, "..", "..", "docs"),
            os.path.join(here, "..", "..", "new_docs"),
            os.path.dirname(self._current_file or "") or here,
        ]
        for root in roots:
            yield os.path.normpath(os.path.join(root, name))

    def _open_doc(self, name: str, anchor: str | None = None) -> None:
        """Open a page in the bundled Antora Help tree.

        QtWebEngine renders it in the in-app viewer with find-in-page,
        in-app cross-links and opsmodel:// links handled natively. When
        WebEngine is unavailable the same page opens in the system browser;
        there is no legacy single-page fallback.
        """
        try:
            from raptor.gui.ui import help_viewer
        except ImportError:
            help_viewer = None  # type: ignore[assignment]
        path = (help_viewer._resolve_doc(name)
                if help_viewer is not None else None)
        if path is not None:
            if help_viewer.WEBENGINE_OK:
                self._show_help_viewer(name, anchor)
            else:
                url = QUrl.fromLocalFile(str(path))
                if anchor:
                    url.setFragment(anchor)
                QDesktopServices.openUrl(url)
                self._statusbar.showMessage(f"Opened {name}")
            return
        # Non-modal on purpose: a modal dialog pumping events after
        # WebEngine has spun up can crash, so a status note and a
        # non-blocking box avoid that path. It belongs to the dialog that
        # asked: a modal one blocks every other window, so a box of the main
        # window could not be closed.
        msg = QMessageBox(QApplication.activeModalWidget() or self)
        msg.setIcon(QMessageBox.Icon.Warning)
        msg.setWindowTitle("Help page not found")
        from raptor.bundled import help_site_root
        if help_site_root() is not None:
            # The bundle is there, so it was built before the page was.
            msg.setText(
                f"The installed Help has no page {name}. It was probably "
                "built for an earlier version of RAPTOR Studio.\n\n"
                "From a checkout, run `python tools/setup_help.py` to "
                "rebuild it. Otherwise reinstall RAPTOR Studio.")
        else:
            msg.setText(
                f"The Help page {name} is missing from this installation.\n\n"
                "From a checkout, run `python tools/setup_help.py` (or "
                "`npm run build:app` in docs-site/) to rebuild the offline "
                "bundle. Otherwise reinstall RAPTOR Studio from a package that "
                "includes help-site.zip.")
        msg.setModal(False)
        msg.show()
        self._statusbar.showMessage(f"{name} not found", 6000)

    def _show_help_viewer(self, name: str, anchor: str | None = None):
        """Show (or reuse) the process-wide in-app help viewer.

        Help belongs to the process, not this window: the same viewer
        follows the window that invoked it, and closing one model window
        leaves it open for the others (see `ui/help_service.py`)."""
        from raptor.gui.ui.help_viewer import _register_ops_scheme
        _register_ops_scheme()
        from raptor.gui.ui.help_service import get_help_service
        viewer = get_help_service().show(self, name, anchor)
        # Compatibility for code (and older tests) that looked for the
        # viewer on the window. A weak reference on purpose: Help is no
        # longer owned by this window, and a closing window must not keep
        # it alive. Access it with `()`; it is empty after Help closes.
        self._help_viewer = weakref.ref(viewer)
        return viewer

    def open_model_from_help(self, path: str) -> None:
        """opsmodel:// link clicked in the help viewer: load the model
        like File → Open (discard-confirm included), then refocus."""
        self.raise_()
        self._open_path(path)

    def _switch_from_help(self) -> None:
        """Help viewer's "Switch to App" button: bring the main
        application window forward."""
        self.show()
        self.raise_()
        self.activateWindow()

    def _report_issue(self) -> None:
        """Help > Report Issue: open the GitHub new-issue page, prefilled
        with the app version so bug reports start with the basics."""
        import raptor
        version = getattr(raptor, "__version__", "dev")
        from urllib.parse import quote
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        body = (
            "## Summary\n\n"
            "<!-- One or two sentences: what went wrong, and what it "
            "stopped you doing. -->\n\n"
            "## Steps to reproduce\n\n"
            "1. \n"
            "2. \n"
            "3. \n\n"
            "## Expected behaviour\n\n"
            "<!-- What did you expect to happen? -->\n\n"
            "## Actual behaviour\n\n"
            "<!-- What happened instead? Include the exact message. -->\n\n"
            "## Environment\n\n"
            "- RAPTOR Studio version: " + version + "\n"
            "- Platform: " + platform.platform() + "\n"
            "- Python: " + platform.python_version() + "\n\n"
            "## Attachments\n\n"
            "If you can share the model, please attach it — it makes the "
            "problem much faster to reproduce. GitHub does not accept "
            "`.rbds`, `.rbd` or `.rbdz` files directly, so **zip the model "
            "(and any results archive) and attach the `.zip`**.\n")
        url = QUrl(self.GITHUB_REPO_URL + "/issues/new?body="
                   + quote(body))
        QDesktopServices.openUrl(url)
        self._statusbar.showMessage("Opening the GitHub issue tracker", 4000)

    def _show_about(self) -> None:
        import raptor
        from raptor.gui import i18n
        version = getattr(raptor, "__version__", "dev")
        body = i18n.tr(
            "<h3>RAPTOR Studio %1</h3>"
            "<p>RAPTOR Studio is a source-available reliability simulation tool for "
            "modelling systems as reliability block diagrams and simulating "
            "thousands of mission trials to produce Reliability, Availability, "
            "Maintainability and cost, capacity, sparing and weak-link results.</p>"
            "<p><b>Credits.</b> RAPTOR was originally created at ARINC by Chuck "
            "Carter, Steve Brown, Tony Malerich and Elizabeth Grimes. Our thanks go "
            "to <b>Booz Allen Hamilton</b> for releasing RAPTOR publicly under the "
            "<b>Booz Allen Public License</b>, "
            "without which this port would not exist.</p>"
            "<p><b>Licence.</b> The Raptor 7-derived material is licensed under the "
            "<b>Booz Allen Public License v1.0</b> (© ARINC / Booz Allen Hamilton); "
            "the new code in this port is licensed under the "
            "<b>Apache License 2.0</b> (© 2026 OpenPowerShift). Built with Qt for "
            "Python (LGPL-3.0). See LICENSE, NOTICE.md and THIRD_PARTY_NOTICES.md "
            "in the distribution.</p>"
            "<p><a href='%2'>%2</a></p>",
            "Gui",
        ).replace("%1", version).replace("%2", self.GITHUB_REPO_URL)
        msgbox.about(self, "About RAPTOR Studio", body)

    def _open_context_help(self) -> None:
        """F1: open the reference section for the focused surface.

        Resolution lives in `context_help` so F1, a dialog's Help button and
        the coverage test all read one map. The active window is checked
        before the focus widget, because a modeless dialog is a separate
        window and its own focus may be a child with no title of its own.
        """
        from raptor.gui.ui import context_help
        from typing import cast
        app = cast(QApplication | None, QApplication.instance())
        target = None
        for candidate in ((app.activeModalWidget() if app else None),
                          (app.activeWindow() if app else None),
                          QApplication.focusWidget()):
            if candidate is not None:
                target = context_help.resolve_widget(candidate)
                if target is not None:
                    break
        if target is None:
            ribbon = getattr(self, "_ribbon", None)
            tab_bar = getattr(ribbon, "tab_bar", None)
            if tab_bar is not None:
                index = tab_bar.currentIndex()
                if index >= 0:
                    target = context_help.RIBBON_TABS.get(
                        tab_bar.tabText(index))
        if target is None:
            target = context_help.FALLBACK
        self._open_doc(*target)
