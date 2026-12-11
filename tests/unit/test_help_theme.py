"""The Help viewer's docs theme choice: session-scoped, not per-page."""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from raptor.gui.ui import help_viewer


def test_a_new_session_clears_the_docs_choice_and_forces_the_app_theme():
    script = help_viewer._theme_script(
        False, "normal", reset_docs_choice=True)
    assert "localStorage.removeItem(\"raptor-docs-theme\")" in script
    assert "setAttribute('data-theme', \"light\")" in script
    assert "setAttribute('data-contrast', \"normal\")" in script


def test_in_session_navigation_keeps_the_reader_choice_but_refreshes_contrast():
    script = help_viewer._theme_script(
        True, "high", reset_docs_choice=False)
    assert "localStorage.removeItem" not in script
    assert "data-theme" not in script
    assert "setAttribute('data-contrast', \"high\")" in script


def test_the_python_key_matches_the_docs_toggle():
    root = Path(__file__).resolve().parents[2]
    head = (root / "docs-site/supplemental-ui/partials/head-scripts.hbs"
            ).read_text(encoding="utf-8")
    footer = (root / "docs-site/supplemental-ui/partials/footer-scripts.hbs"
              ).read_text(encoding="utf-8")
    assert help_viewer.DOCS_THEME_KEY == "raptor-docs-theme"
    assert help_viewer.DOCS_THEME_KEY in head
    assert help_viewer.DOCS_THEME_KEY in footer
