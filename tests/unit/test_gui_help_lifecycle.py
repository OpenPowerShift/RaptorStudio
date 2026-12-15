"""Help belongs to the process, not to one model window (#206).

Two MainWindows: A opens Help, closing A leaves the same viewer open for
B, closing the last window closes it, and an ``opsmodel://`` link follows
the current owner. The document-navigation rules from #207 are unit-tested
here too, with a fake web view, so they run without QtWebEngine.
"""
from __future__ import annotations

import os
import weakref

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

from raptor.gui import open_models
from raptor.gui.ui import help_service as help_service_module
from raptor.gui.ui import help_viewer

pytestmark = pytest.mark.gui


class _FakeHelpViewer:
    """Enough of HelpViewer for the lifecycle service: no WebEngine."""

    def __init__(self, open_model=None, switch_to_app=None):
        self.open_model = open_model
        self.switch_to_app = switch_to_app
        self._owner_ref = None
        self.docs: list[tuple[str, str | None]] = []
        self.loads: list[QUrl] = []
        self.closed = False
        self.visible = False
        self.theme = None
        self.sessions = 0
        self.shutdown_called = False

    def set_owner(self, owner):
        self._owner_ref = weakref.ref(owner) if owner is not None else None

    @property
    def owner(self):
        return self._owner_ref() if self._owner_ref is not None else None

    def show_doc(self, name, anchor=None):
        self.docs.append((name, anchor))
        self.visible = True

    def refresh_theme(self, dark):
        self.theme = dark

    def start_help_session(self):
        self.sessions += 1

    def close(self):
        self.closed = True
        self.visible = False

    def shutdown(self):
        self.shutdown_called = True
        self.close()

    def isVisible(self):
        return self.visible


@pytest.fixture
def two_windows(monkeypatch):
    """Two real MainWindows and a fake-viewer Help service for this test."""
    # Do not inherit windows/kept references from another test.
    monkeypatch.setattr(open_models, "_WINDOWS", [])
    monkeypatch.setattr(open_models, "_KEPT", [])
    monkeypatch.setattr(open_models, "_SERIAL", [0])

    app = QApplication.instance() or QApplication([])
    service = help_service_module.HelpService(viewer_factory=_FakeHelpViewer)
    monkeypatch.setattr(help_service_module, "_SERVICE", service)

    from raptor.gui.ui.main_window import MainWindow
    w1, w2 = MainWindow(), MainWindow()
    w1.show()
    w2.show()
    app.processEvents()
    try:
        yield w1, w2, service
    finally:
        for w in (w1, w2):
            w._dirty = False
            try:
                w.close()
            except RuntimeError:
                pass
        app.processEvents()
        service.close()


def _viewer_of(window):
    return window._show_help_viewer("book.html")


def test_closing_one_window_leaves_help_open_and_the_next_reuses_it(two_windows):
    w1, w2, service = two_windows
    viewer = _viewer_of(w1)
    assert viewer.isVisible()

    w1._dirty = False
    assert w1.close()
    QApplication.processEvents()

    assert w1 not in open_models.windows()
    assert service.viewer is viewer
    assert viewer.isVisible()
    assert not viewer.closed

    reused = w2._show_help_viewer("manual.html", "results")
    assert reused is viewer
    assert viewer.docs[-1] == ("manual.html", "results")
    assert service.owner is w2

    w2._dirty = False
    assert w2.close()
    QApplication.processEvents()

    assert service.viewer is None
    assert viewer.closed
    assert viewer.shutdown_called
    assert not viewer.isVisible()


def test_a_help_action_starts_a_theme_session_only_when_help_is_hidden(
        two_windows):
    w1, w2, _service = two_windows
    viewer = _viewer_of(w1)
    assert viewer.sessions == 1

    # Help is already on screen: another Help action keeps the reader's
    # in-session theme choice.
    w2._show_help_viewer("manual.html")
    assert viewer.sessions == 1

    # Closed/hidden Help is a new session: the app theme wins again.
    viewer.visible = False
    w2._show_help_viewer("manual.html")
    assert viewer.sessions == 2


def test_the_window_keeps_only_a_weak_compatibility_reference(two_windows):
    w1, w2, service = two_windows
    viewer = _viewer_of(w1)

    ref = w1._help_viewer
    assert isinstance(ref, weakref.ReferenceType)
    assert ref() is viewer
    assert service.viewer is viewer

    # Closing the window clears the attribute instead of leaving a dead
    # proxy that raises ReferenceError when read.
    w1._dirty = False
    assert w1.close()
    QApplication.processEvents()
    assert w1._help_viewer is None
    assert ref() is viewer          # Help is still open for w2

    w2._dirty = False
    assert w2.close()
    QApplication.processEvents()
    del viewer
    assert ref() is None


def test_ops_model_callback_goes_to_the_current_owner(two_windows, monkeypatch):
    w1, w2, service = two_windows
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        w1, "open_model_from_help", lambda path: calls.append(("w1", path)))
    monkeypatch.setattr(
        w2, "open_model_from_help", lambda path: calls.append(("w2", path)))

    viewer = _viewer_of(w1)
    viewer.open_model("first.rbds")
    assert calls[-1] == ("w1", "first.rbds")

    # B's Help action transfers ownership; the page callback now reaches B.
    w2._show_help_viewer("manual.html")
    assert service.owner is w2
    viewer.open_model("second.rbds")
    assert calls[-1] == ("w2", "second.rbds")

    # Closing the owner hands Help to the live window without losing it.
    w1.close()
    QApplication.processEvents()
    assert service.owner is w2
    viewer.open_model("third.rbds")
    assert calls[-1] == ("w2", "third.rbds")


def test_activating_a_window_makes_it_the_help_owner(two_windows, monkeypatch):
    w1, w2, service = two_windows
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        w2, "open_model_from_help", lambda path: calls.append(("w2", path)))

    viewer = _viewer_of(w1)
    help_service_module.note_window_activated(w2)

    assert service.owner is w2
    viewer.open_model("from-b.rbds")
    assert calls == [("w2", "from-b.rbds")]


def test_closing_a_non_owner_window_leaves_help_alone(two_windows):
    w1, w2, service = two_windows
    viewer = _viewer_of(w1)
    w2._show_help_viewer("manual.html")
    assert service.owner is w2

    w1._dirty = False
    assert w1.close()
    QApplication.processEvents()

    assert service.viewer is viewer
    assert not viewer.closed
    assert service.owner is w2


def test_switch_to_app_routes_to_the_current_owner(two_windows, monkeypatch):
    w1, w2, _service = two_windows
    calls: list[str] = []
    monkeypatch.setattr(w2, "_switch_from_help", lambda: calls.append("w2"))

    viewer = _viewer_of(w1)
    w2._show_help_viewer("manual.html")
    viewer.switch_to_app()

    assert calls == ["w2"]


def test_quit_all_closes_help_and_stops_the_page(two_windows):
    w1, _w2, service = two_windows
    viewer = _viewer_of(w1)

    w1._quit_all()
    QApplication.processEvents()

    assert service.viewer is None
    assert viewer.closed
    assert viewer.shutdown_called


def test_about_to_quit_closes_help(two_windows):
    w1, _w2, service = two_windows
    viewer = _viewer_of(w1)

    QApplication.instance().aboutToQuit.emit()

    assert service.viewer is None
    assert viewer.closed
    assert viewer.shutdown_called


def test_route_ops_model_falls_back_to_the_last_live_window(
        two_windows, monkeypatch):
    _w1, w2, _service = two_windows
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        w2, "open_model_from_help", lambda path: calls.append(("w2", path)))
    monkeypatch.setattr(help_service_module, "_SERVICE", None)

    help_service_module.route_ops_model("fallback.rbds")

    assert calls == [("w2", "fallback.rbds")]


# --------------------------------------------------------------- #207 rules
class _FakePage:
    def __init__(self):
        self.scripts: list[str] = []
        self.loading = False

    def runJavaScript(self, script, world=0, callback=None):
        self.scripts.append(script)
        if callback is not None:
            callback(True)

    def isLoading(self):
        return self.loading


class _FakeView:
    def __init__(self, url):
        self._url = QUrl(url)
        self.loaded: list[QUrl] = []
        self._page = _FakePage()

    def url(self):
        return self._url

    def load(self, url):
        self.loaded.append(QUrl(url))
        self._url = QUrl(url)
        self._page.loading = True

    def page(self):
        return self._page


class _Navigation(help_viewer._HelpDocumentNavigation):
    """The show_doc rules without a QDialog/WebEngine."""

    def __init__(self, url):
        self._view = _FakeView(url)
        self.presented = False

    def show(self):
        self.presented = True

    def raise_(self):
        pass

    def activateWindow(self):
        pass


def test_show_doc_does_not_reload_the_document_already_loaded(tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    book.write_text("<html><body>book</body></html>", encoding="utf-8")
    monkeypatch.setattr(help_viewer, "_resolve_doc", lambda name: book)

    nav = _Navigation(QUrl.fromLocalFile(str(book)))
    nav.show_doc("book.html")

    assert nav._view.loaded == []
    assert nav.presented


def test_show_doc_scrolls_to_a_new_anchor_without_reloading(tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    book.write_text("<html><body><h2 id='results'>Results</h2></body></html>",
                    encoding="utf-8")
    monkeypatch.setattr(help_viewer, "_resolve_doc", lambda name: book)

    nav = _Navigation(QUrl.fromLocalFile(str(book)))
    nav.show_doc("book.html", "results")

    assert nav._view.loaded == []
    assert len(nav._view.page().scripts) == 1
    assert "results" in nav._view.page().scripts[0]
    assert "scrollIntoView" in nav._view.page().scripts[0]
    assert "history.replaceState" in nav._view.page().scripts[0]


def test_show_doc_reapplies_an_anchor_already_in_the_url(tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    book.write_text("<html><body><h2 id='results'>Results</h2></body></html>",
                    encoding="utf-8")
    monkeypatch.setattr(help_viewer, "_resolve_doc", lambda name: book)
    url = QUrl.fromLocalFile(str(book))
    url.setFragment("results")

    nav = _Navigation(url)
    nav.show_doc("book.html", "results")     # user scrolled away since

    assert nav._view.loaded == []
    assert len(nav._view.page().scripts) == 1
    assert "scrollIntoView" in nav._view.page().scripts[0]


def test_show_doc_queues_an_anchor_while_the_page_is_loading(
        tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    book.write_text("<html><body><h2 id='results'>Results</h2></body></html>",
                    encoding="utf-8")
    monkeypatch.setattr(help_viewer, "_resolve_doc", lambda name: book)

    nav = _Navigation(QUrl.fromLocalFile(str(book)))
    nav._view.page().loading = True
    nav.show_doc("book.html", "results")
    nav.show_doc("book.html", "results")     # rapid second Help action

    assert nav._view.loaded == []
    assert nav._view.page().scripts == []
    assert nav._pending_anchor == "results"

    nav._view.page().loading = False
    nav._flush_pending_anchor(True)

    assert len(nav._view.page().scripts) == 1
    assert "results" in nav._view.page().scripts[0]
    assert nav._pending_anchor is None


def test_show_doc_loads_a_different_document(tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    manual = tmp_path / "manual.html"
    book.write_text("<html><body>book</body></html>", encoding="utf-8")
    manual.write_text("<html><body>manual</body></html>", encoding="utf-8")
    monkeypatch.setattr(
        help_viewer, "_resolve_doc",
        lambda name: manual if name == "manual.html" else book)

    nav = _Navigation(QUrl.fromLocalFile(str(book)))
    nav.show_doc("manual.html")

    assert len(nav._view.loaded) == 1
    assert nav._view.loaded[0].toLocalFile() == str(manual)


def test_rapid_different_document_navigation_keeps_the_newest_anchor(
        tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    manual = tmp_path / "manual.html"
    book.write_text("<html><body><h2 id='book'>Book</h2></body></html>",
                    encoding="utf-8")
    manual.write_text("<html><body><h2 id='results'>Results</h2></body></html>",
                      encoding="utf-8")
    monkeypatch.setattr(
        help_viewer, "_resolve_doc",
        lambda name: manual if name == "manual.html" else book)

    nav = _Navigation(QUrl())
    nav.show_doc("book.html", "book")
    nav.show_doc("manual.html", "results")   # supersedes the book load

    # The stopped event for the old document must not consume the new
    # document's pending anchor.
    nav._document_loaded(False, QUrl.fromLocalFile(str(book)))
    assert nav._pending_anchor == "results"
    assert nav._view.page().scripts == []

    nav._view.page().loading = False
    nav._document_loaded(True, QUrl.fromLocalFile(str(manual)))

    assert nav._pending_anchor is None
    assert len(nav._view.page().scripts) == 1
    assert "results" in nav._view.page().scripts[0]
    assert "book" not in nav._view.page().scripts[0]


def test_same_document_without_an_anchor_cancels_a_queued_one(
        tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    book.write_text("<html><body><h2 id='results'>Results</h2></body></html>",
                    encoding="utf-8")
    monkeypatch.setattr(help_viewer, "_resolve_doc", lambda name: book)

    nav = _Navigation(QUrl.fromLocalFile(str(book)))
    nav._view.page().loading = True
    nav.show_doc("book.html", "results")
    nav.show_doc("book.html")                # keep the reading position
    nav._document_loaded(True, QUrl.fromLocalFile(str(book)))

    assert nav._pending_anchor is None
    assert nav._view.page().scripts == []


def test_a_failed_load_clears_its_pending_anchor(tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    book.write_text("<html><body><h2 id='results'>Results</h2></body></html>",
                    encoding="utf-8")
    monkeypatch.setattr(help_viewer, "_resolve_doc", lambda name: book)

    nav = _Navigation(QUrl.fromLocalFile(str(book)))
    nav._view.page().loading = True
    nav.show_doc("book.html", "results")
    nav._view.page().loading = False
    nav._document_loaded(False, QUrl.fromLocalFile(str(book)))

    assert nav._pending_anchor is None
    nav._document_loaded(True, QUrl.fromLocalFile(str(book)))
    assert nav._view.page().scripts == []


def test_older_same_document_stop_does_not_consume_a_newer_anchor(
        tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    book.write_text("<html><body><h2 id='old'>Old</h2>"
                    "<h2 id='new'>New</h2></body></html>", encoding="utf-8")
    monkeypatch.setattr(help_viewer, "_resolve_doc", lambda name: book)
    book_url = QUrl.fromLocalFile(str(book))

    nav = _Navigation(book_url)
    nav._view.page().loading = True
    nav._load_started()                     # navigation S1
    nav.show_doc("book.html", "new")         # anchor queued on S1
    nav._load_started()                     # newer same-doc navigation S2

    nav._document_loaded(False, book_url)    # S1 stopped while S2 runs

    assert nav._pending_anchor == "new"
    assert nav._view.page().scripts == []

    nav._view.page().loading = False
    nav._document_loaded(True, book_url)     # S2 succeeds

    assert nav._pending_anchor is None
    assert len(nav._view.page().scripts) == 1
    assert "new" in nav._view.page().scripts[0]


def test_successful_unrelated_load_cancels_a_pending_anchor(
        tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    manual = tmp_path / "manual.html"
    book.write_text("<html><body><h2 id='results'>Results</h2></body></html>",
                    encoding="utf-8")
    manual.write_text("<html><body>manual</body></html>", encoding="utf-8")
    monkeypatch.setattr(
        help_viewer, "_resolve_doc",
        lambda name: manual if name == "manual.html" else book)

    nav = _Navigation(QUrl.fromLocalFile(str(book)))
    nav._view.page().loading = True
    nav.show_doc("book.html", "results")

    nav._view.page().loading = False
    nav._document_loaded(True, QUrl.fromLocalFile(str(manual)))
    assert nav._pending_anchor is None

    # Going back to the original document must not apply the stale anchor.
    nav._document_loaded(True, QUrl.fromLocalFile(str(book)))
    assert nav._view.page().scripts == []


def test_late_superseded_start_does_not_reject_the_newest_anchor(
        tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    manual = tmp_path / "manual.html"
    book.write_text("<html><body><h2 id='book'>Book</h2></body></html>",
                    encoding="utf-8")
    manual.write_text("<html><body><h2 id='results'>Results</h2></body></html>",
                      encoding="utf-8")
    monkeypatch.setattr(
        help_viewer, "_resolve_doc",
        lambda name: manual if name == "manual.html" else book)

    nav = _Navigation(QUrl())
    nav._load_serial = 7               # a prior navigation already happened
    nav.show_doc("book.html", "book")
    nav.show_doc("manual.html", "results")

    # Qt emitted LoadStarted for the superseded book navigation late.
    nav._load_started()
    assert nav._pending_anchor == "results"

    nav._view.page().loading = False
    nav._document_loaded(True, QUrl.fromLocalFile(str(manual)))

    assert nav._pending_anchor is None
    assert len(nav._view.page().scripts) == 1
    assert "results" in nav._view.page().scripts[0]


def test_same_document_queue_targets_the_requested_document(
        tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    manual = tmp_path / "manual.html"
    book.write_text("<html><body><h2 id='new'>New</h2></body></html>",
                    encoding="utf-8")
    manual.write_text("<html><body>manual</body></html>", encoding="utf-8")
    monkeypatch.setattr(
        help_viewer, "_resolve_doc",
        lambda name: manual if name == "manual.html" else book)
    book_url = QUrl.fromLocalFile(str(book))

    nav = _Navigation(book_url)         # page.url() still says book
    nav._view.page().loading = True
    nav.show_doc("book.html", "new")    # F1 for the stale visible doc

    assert nav._pending_anchor == "new"
    assert nav._pending_document is not None
    assert nav._pending_document.toLocalFile() == str(book)

    # B's completion is unrelated; it must not apply the book anchor.
    nav._view.page().loading = False
    nav._document_loaded(True, QUrl.fromLocalFile(str(manual)))
    assert nav._pending_anchor is None
    assert nav._view.page().scripts == []


def test_a_stopped_unrelated_navigation_also_clears_a_pending_anchor(
        tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    manual = tmp_path / "manual.html"
    book.write_text("<html><body><h2 id='results'>Results</h2></body></html>",
                    encoding="utf-8")
    manual.write_text("<html><body>manual</body></html>", encoding="utf-8")
    monkeypatch.setattr(
        help_viewer, "_resolve_doc",
        lambda name: manual if name == "manual.html" else book)

    nav = _Navigation(QUrl.fromLocalFile(str(book)))
    nav._view.page().loading = True
    nav.show_doc("book.html", "results")

    nav._view.page().loading = False
    nav._document_loaded(False, QUrl.fromLocalFile(str(manual)))
    assert nav._pending_anchor is None

    nav._document_loaded(True, QUrl.fromLocalFile(str(book)))
    assert nav._view.page().scripts == []


def test_late_superseded_start_does_not_strand_anchor_on_failure(
        tmp_path, monkeypatch):
    book = tmp_path / "book.html"
    manual = tmp_path / "manual.html"
    book.write_text("<html><body><h2 id='results'>Results</h2></body></html>",
                    encoding="utf-8")
    manual.write_text("<html><body>manual</body></html>", encoding="utf-8")
    monkeypatch.setattr(
        help_viewer, "_resolve_doc",
        lambda name: manual if name == "manual.html" else book)

    nav = _Navigation(QUrl.fromLocalFile(str(book)))
    nav._view.page().loading = True
    nav.show_doc("book.html", "results")     # pending belongs to book
    nav._load_started()                      # its S1 start
    nav._load_started()                      # late start for a superseded doc

    nav._view.page().loading = False
    nav._document_loaded(False, QUrl.fromLocalFile(str(book)))

    # The requested document failed and nothing newer is loading: waiting
    # for another serial would strand the anchor forever.
    assert nav._pending_anchor is None
    nav._document_loaded(True, QUrl.fromLocalFile(str(book)))
    assert nav._view.page().scripts == []


def test_help_pdf_manual_opens_the_bundled_file(two_windows, monkeypatch,
                                                tmp_path):
    w1, _w2, _service = two_windows
    pdf = tmp_path / "raptor-studio-manual.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    import raptor.bundled as bundled
    from raptor.gui.ui import help_mixin
    monkeypatch.setattr(bundled, "manual_pdf", lambda: pdf)
    opened: list[QUrl] = []
    monkeypatch.setattr(help_mixin.QDesktopServices, "openUrl",
                        lambda url: opened.append(url))

    w1._open_pdf_manual()

    assert opened and opened[0].toLocalFile() == str(pdf)


def test_help_pdf_manual_says_when_it_is_not_installed(two_windows,
                                                       monkeypatch):
    w1, _w2, _service = two_windows
    import raptor.bundled as bundled
    monkeypatch.setattr(bundled, "manual_pdf", lambda: None)

    w1._open_pdf_manual()

    assert "not installed" in w1._statusbar.currentMessage()
