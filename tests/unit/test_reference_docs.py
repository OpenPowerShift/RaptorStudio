"""The reference layer and context help stay in step with the GUI.

These tests are the mechanical half of the two-expert review gate:

* every context-help target names a real, explicit anchor;
* every user-facing dialog class has a target, whether it is built as a
  plain ``QDialog`` or its own class;
* every dock title has a target;
* a dialog's Help button opens the same target as F1;
* the generated ribbon reference carries the tab anchors the registry uses.

The English and technical-completeness reviews are human (or agent) work;
these tests stop the wiring drifting while that happens.
"""
from __future__ import annotations

import importlib
import os
import pkgutil
import re
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QDialog,
    QDockWidget,
    QHBoxLayout,
    QMainWindow,
    QWidget,
)

from raptor.gui.ui import context_help, help_targets  # noqa: E402

REPO = Path(__file__).resolve().parents[2]

#: Canonical sources for each context-help document.
DOC_SOURCES: dict[str, tuple[Path, ...]] = {
    help_targets.HELP: (REPO / "docs" / "help.adoc",),
    help_targets.DIALOGS: (REPO / "docs" / "dialogs.adoc",),
    help_targets.PANELS: (REPO / "docs" / "panels.adoc",),
    help_targets.MANUAL: (REPO / "docs" / "manual.adoc",),
    help_targets.UI_REFERENCE: (
        REPO / "docs" / "ui-reference.adoc",
        REPO / "docs" / "manual-reference.adoc",
    ),
    help_targets.GUIDE: (REPO / "new_docs" / "chapters" / "ch00-welcome.adoc",),
    help_targets.FORMULAS: (REPO / "docs" / "formulas.adoc",),
    help_targets.SPARING: (
        REPO / "new_docs" / "chapters" / "ch07-sparing.adoc",),
    help_targets.CREWS: (
        REPO / "new_docs" / "chapters" / "ch-crews.adoc",),
    help_targets.PREVENTIVE: (
        REPO / "new_docs" / "chapters" / "ch09-preventive.adoc",),
    help_targets.PHASING: (
        REPO / "new_docs" / "chapters" / "ch-phasing.adoc",),
}
#: The Reference Manual's chapters: reference-dialogs/studies.html is
#: written in docs/reference/dialogs/studies.adoc.
DOC_SOURCES.update({
    page: (REPO / "docs" / "reference" / part / f"{stem}.adoc",)
    for page in vars(help_targets).values() if isinstance(page, str)
    for part, stem in re.findall(r"/reference-([\w-]+)/([\w-]+)\.html$", page)
})

ANCHOR_RE = re.compile(r"^\[\[([\w.\-]+)\]\]\s*$")
HEADING_RE = re.compile(r"^(=+)\s+(.+)$")


def _heading_id(title: str) -> str:
    title = re.sub(r"`([^`]*)`", r"\1", title)
    title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)
    title = re.sub(r"<[^>]+>", "", title)
    title = re.sub(r"[*_~]", "", title)
    title = re.sub(r"[^\w\s-]", "", title.strip().lower())
    return re.sub(r"[\s_]+", "-", title).strip("-")


def ids_for(doc: str) -> set[str]:
    ids: set[str] = set()
    for path in DOC_SOURCES[doc]:
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            match = ANCHOR_RE.match(line)
            if match:
                ids.add(match.group(1))
        for match in HEADING_RE.finditer(text):
            heading = _heading_id(match.group(2))
            if heading:
                ids.add(heading)
    return ids


def _all_targets() -> list[tuple[str, str, str | None]]:
    found: list[tuple[str, str, str | None]] = []
    for title, target in context_help.DIALOG_TITLES.items():
        found.append((f"dialog title {title!r}", *target))
    for name, target in context_help.DIALOG_CLASSES.items():
        found.append((f"dialog class {name}", *target))
    for title, target in context_help.PANEL_TITLES.items():
        found.append((f"panel title {title!r}", *target))
    for name, target in context_help.PANEL_CLASSES.items():
        found.append((f"panel class {name}", *target))
    for title, target in context_help.RIBBON_TABS.items():
        found.append((f"ribbon tab {title!r}", *target))
    found.append(("fallback", *context_help.FALLBACK))
    return found


def test_every_context_target_anchors_a_real_section():
    cache = {doc: ids_for(doc) for doc in DOC_SOURCES}
    missing = []
    for label, doc, anchor in _all_targets():
        if doc not in cache:
            missing.append(f"{label}: unknown document {doc}")
            continue
        if anchor is not None and anchor not in cache[doc]:
            missing.append(f"{label}: {doc} has no anchor #{anchor}")
    assert not missing, "\n".join(missing)


def test_the_generated_ribbon_reference_has_every_tab_anchor():
    ids = ids_for(help_targets.UI_REFERENCE)
    assert "ui-reference" in ids
    for title in context_help.RIBBON_TABS:
        slug = re.sub(r"[^\w]+", "-", title.lower()).strip("-")
        assert f"ui-{slug}-tab" in ids, title


def _gui_dialog_classes() -> list[type]:
    import raptor.gui.ui as ui_package

    found: dict[str, type] = {}
    for info in pkgutil.iter_modules(ui_package.__path__):
        name = f"{ui_package.__name__}.{info.name}"
        try:
            module = importlib.import_module(name)
        except Exception:                       # optional QtWebEngine etc.
            continue
        for value in vars(module).values():
            if (isinstance(value, type) and issubclass(value, QDialog)
                    and value.__module__ == module.__name__
                    and value not in (QDialog,)):
                found[value.__name__] = value
    return list(found.values())


#: Base classes that are never shown on their own.
ABSTRACT_DIALOGS = {"AnalysisDialog", "_BatchDialog"}


def _title_literals(cls: type) -> set[str]:
    """Titles a dialog class sets: a literal ``setWindowTitle`` or TITLE."""
    titles = set()
    try:
        source = Path(cls.__module__.replace(".", "/") + ".py")
        text = (REPO / source).read_text(encoding="utf-8") if source.exists() else ""
    except OSError:
        text = ""
    for value in re.findall(r"setWindowTitle\((['\"])(.*?)\1", text):
        titles.add(value[1])
    literal_title = getattr(cls, "TITLE", None)
    if isinstance(literal_title, str) and literal_title:
        titles.add(literal_title)
    return titles


#: Titles that are deliberately not reference surfaces: application
#: windows, progress indicators and message boxes.
NON_REFERENCE_TITLES = {
    "RAPTOR Studio",
    "Export in progress",
    "Simulation in progress",
    "Unsaved Changes",
    "Long simulation",
    "Model Not Ready to Run",
    "Remove Results from File",
    "Help page not found",
    "RAPTOR Studio Help",
    "Failure Effects View",
    "Downtime drivers",
    "Importance measures in progress",
    "Results on screen",
}


def test_every_literal_dialog_title_has_a_target():
    """Function-built dialogs set a literal title; catch a new one."""
    text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (REPO / "raptor" / "gui" / "ui").glob("*.py"))
    titles = set(re.findall(r'setWindowTitle\(\s*"([^"]*)"', text))
    missing = [title for title in titles
               if title not in NON_REFERENCE_TITLES
               and context_help.resolve_title(title) is None]
    assert not missing, (
        "Add these dialog titles to context_help.DIALOG_TITLES:\n"
        + "\n".join(sorted(missing)))


def test_every_gui_dialog_class_has_a_context_help_target():
    missing = []
    for cls in _gui_dialog_classes():
        if cls.__name__ in ABSTRACT_DIALOGS:
            continue
        if context_help.resolve_class(cls) is not None:
            continue
        if any(title in context_help.DIALOG_TITLES
               for title in _title_literals(cls)):
            continue
        missing.append(f"{cls.__module__}.{cls.__name__}")
    assert not missing, (
        "Add these to context_help.DIALOG_CLASSES or DIALOG_TITLES:\n"
        + "\n".join(sorted(missing)))


def test_every_dock_title_has_a_context_help_target():
    text = "\n".join(
        (REPO / path).read_text(encoding="utf-8")
        for path in (
            "raptor/gui/ui/main_window.py",
            "raptor/gui/ui/advisor_mixin.py",
            "raptor/gui/ui/run_panel.py",
        )
    )
    titles = set(re.findall(r'QDockWidget\(\s*["\']([^"\']+)["\']', text))
    missing = [t for t in titles if context_help.resolve_title(t) is None]
    assert not missing, (
        "Add these dock titles to context_help.PANEL_TITLES:\n"
        + "\n".join(sorted(missing)))


def test_a_dialog_help_button_opens_the_registry_target():
    from raptor.gui.ui import dialog_help

    app = QApplication.instance() or QApplication([])
    opened: list[tuple[str, str | None]] = []

    host = QMainWindow()
    host._open_doc = lambda doc, anchor=None: opened.append((doc, anchor))  # type: ignore[attr-defined]
    dlg = QDialog(host)
    dlg.setWindowTitle("Preferences")
    button = dialog_help.add_help_button(dlg, QHBoxLayout(dlg))
    button.click()
    app.processEvents()
    assert opened == [context_help.DIALOG_TITLES["Preferences"]]
    dlg.deleteLater()
    host.deleteLater()


@pytest.mark.parametrize("locale", ["de", "ja"])
def test_help_opens_the_same_section_in_another_language(locale):
    from raptor.gui import i18n
    app = QApplication.instance() or QApplication([])
    i18n.install(app, locale)
    try:
        wrong, translated = [], 0
        for title, target in context_help.DIALOG_TITLES.items():
            dialog = QDialog()
            dialog.setWindowTitle(title)
            i18n.translate_widgets(dialog)
            translated += dialog.windowTitle() != title
            if context_help.resolve_dialog(dialog) != target \
                    or context_help.resolve_widget(dialog) != target:
                wrong.append(f"{title} ({dialog.windowTitle()})")
        assert translated > 40
        assert not wrong, wrong
    finally:
        i18n.install(app, "en")


def test_the_bundle_check_names_pages_and_sections_it_lacks(tmp_path):
    sys.path.insert(0, str(REPO / "tools"))
    try:
        import setup_help
    finally:
        sys.path.pop(0)
    for page in DOC_SOURCES:
        path = tmp_path / page.removeprefix("site/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f'<h2 id="{a}">' for _l, doc, a in
                                _all_targets() if doc == page), "utf-8")
    for page in vars(help_targets).values():
        if isinstance(page, str) and page.startswith("site/"):
            path = tmp_path / page.removeprefix("site/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
    assert setup_help.missing_targets(tmp_path) == []
    settings = tmp_path / help_targets.DIALOG_SETTINGS.removeprefix("site/")
    settings.write_text(settings.read_text("utf-8").replace(
        'id="dialog-mass-edit"', ""), "utf-8")
    page = help_targets.DIALOG_SETTINGS.removeprefix("site/")
    assert setup_help.missing_targets(tmp_path) == [f"{page}#dialog-mass-edit"]
    settings.unlink()
    assert setup_help.missing_targets(tmp_path) == [page]


def test_prefix_titles_with_a_detail_still_resolve():
    assert context_help.resolve_title("Expressions — Use a Saved Expression") == (
        help_targets.DIALOG_DISTRIBUTIONS, "dialog-rates")
    assert context_help.resolve_title("Version History — plant.rbds") == (
        help_targets.DIALOG_FILES, "dialog-version-history")
    assert context_help.resolve_title("Results — plant.rbds") == (
        help_targets.PANEL_RESULTS, "panel-results")
    assert context_help.resolve_title("Advisor (3)") == (
        help_targets.PANEL_ADVISOR, "panel-advisor")


def test_f1_in_a_modeless_dialog_opens_its_section():
    """The regression for a WindowShortcut F1: a QDialog is its own window."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from raptor.gui.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    opened: list[tuple[str, str | None]] = []
    window._open_doc = lambda doc, anchor=None: opened.append((doc, anchor))  # type: ignore[attr-defined]
    dialog = QDialog(window)
    dialog.setWindowTitle("Preferences")
    dialog.show()
    dialog.activateWindow()
    app.processEvents()
    from raptor.gui.ui.context_help_qt import ensure_context_help_shortcut
    ensure_context_help_shortcut(dialog)
    QTest.keyClick(dialog, Qt.Key.Key_F1)
    app.processEvents()
    assert opened == [(help_targets.DIALOG_SETTINGS, "dialog-preferences")]
    dialog.close()
    window._dirty = False
    window.close()


def test_new_reference_pages_are_in_the_navigation():
    nav = (REPO / "docs-site" / "content-src" / "nav.adoc").read_text(
        encoding="utf-8")
    for page in ("help.adoc", "dialogs.adoc", "panels.adoc",
                 "ui-reference.adoc"):
        assert f"xref:reference:{page}" in nav, page


def test_anchors_are_unique_within_each_reference_page():
    for doc in DOC_SOURCES:
        seen: set[str] = set()
        duplicates: list[str] = []
        for path in DOC_SOURCES[doc]:
            for line in path.read_text(encoding="utf-8").splitlines():
                match = ANCHOR_RE.match(line)
                if match:
                    anchor = match.group(1)
                    if anchor in seen:
                        duplicates.append(f"{path.name}: {anchor}")
                    seen.add(anchor)
        assert not duplicates, f"{doc}: duplicate anchors {duplicates}"


def test_resolve_title_handles_empty_casefold_and_unknown_titles():
    assert context_help.resolve_title("") is None
    assert context_help.resolve_title("  ") is None
    assert context_help.resolve_title("PREFERENCES") == (
        help_targets.DIALOG_SETTINGS, "dialog-preferences")
    assert context_help.resolve_title("not a surface") is None


class _BareWidget:
    """No title and no parent: the resolver must tolerate both."""


def test_resolve_widget_and_dialog_tolerate_objects_without_titles():
    assert context_help.resolve_widget(_BareWidget()) is None
    assert context_help.resolve_dialog(_BareWidget()) is None


def test_each_surface_gets_one_f1_shortcut():
    from PySide6.QtGui import QShortcut

    from raptor.gui.ui.context_help_qt import ensure_context_help_shortcut

    app = QApplication.instance() or QApplication([])
    window = QMainWindow()
    dialog = QDialog(window)
    first = ensure_context_help_shortcut(dialog)
    second = ensure_context_help_shortcut(dialog)
    assert first is second
    assert isinstance(first, QShortcut)
    assert dialog.findChildren(QShortcut, "ContextHelpF1") == [first]

    dock = QDockWidget("Results", window)
    child = QWidget(dock)
    dock_shortcut = ensure_context_help_shortcut(child)
    assert isinstance(dock_shortcut, QShortcut)
    assert dock_shortcut.parent() is dock
    app.processEvents()
    dialog.deleteLater()
    dock.deleteLater()
    window.deleteLater()


def test_the_focus_hook_installs_a_shortcut_on_the_focused_dialog():
    from raptor.gui.ui.context_help_qt import (
        _surface,
        ensure_context_help_shortcut,
    )

    app = QApplication.instance() or QApplication([])
    window = QMainWindow()
    dialog = QDialog(window)
    child = QWidget(dialog)
    assert _surface(child) is dialog
    shortcut = ensure_context_help_shortcut(child)
    assert shortcut is not None and shortcut.parent() is dialog
    app.processEvents()
    dialog.deleteLater()
    window.deleteLater()


def test_f1_shortcut_falls_back_to_a_live_model_window(monkeypatch):
    from raptor.gui import open_models
    from raptor.gui.ui.context_help_qt import _open_for

    app = QApplication.instance() or QApplication([])
    calls: list[str] = []
    fake = type("FakeWindow", (), {
        "_open_context_help": lambda self: calls.append("open")})()
    surface = QWidget()
    monkeypatch.setattr(open_models, "windows", lambda: [fake])
    _open_for(surface)
    assert calls == ["open"]
    app.processEvents()
    surface.deleteLater()


def test_host_window_walks_parents_and_stops_on_a_cycle():
    from raptor.gui.ui.context_help_qt import _host_window

    class Host:
        def _open_context_help(self):
            return None

    host = Host()
    child = type("Child", (), {"parentWidget": lambda self: host})()
    assert _host_window(child) is host

    lone = type("Lone", (), {"parentWidget": lambda self: None})()
    assert _host_window(lone) is None

    loop = type("Loop", (), {})()
    loop.parentWidget = lambda: loop             # type: ignore[attr-defined]
    assert _host_window(loop) is None
