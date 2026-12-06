"""The in-app Help tree is the Antora site, not the legacy single-page HTML."""
from __future__ import annotations

from pathlib import Path

import pytest

from raptor.bundled import help_site_root
from raptor.gui.ui import help_targets
from raptor.gui.ui.help_viewer import _resolve_doc


def _built_site() -> Path:
    site = help_site_root()
    if site is None:
        pytest.skip("offline Antora Help tree not built in this checkout")
    return site


def test_help_targets_resolve_inside_the_antora_site():
    site = _built_site()
    for target in (
        help_targets.HOME,
        help_targets.GUIDE,
        help_targets.MANUAL,
        help_targets.FORMULAS,
        help_targets.MCP,
    ):
        resolved = _resolve_doc(target)
        assert resolved is not None, target
        assert resolved.is_relative_to(site)


def test_model_links_open_in_the_app_not_as_attachments():
    site = _built_site()
    page = site / "raptor-studio" / "user-guide-start" / "ch01-first-model.html"
    text = page.read_text(encoding="utf-8")
    assert 'href="opsmodel://models/' in text
    assert "media/_attachments/models/" not in text


def test_legacy_single_page_names_do_not_resolve():
    """There is no fallback outside the Antora tree, and `..` cannot escape it."""
    for name in ("book.html", "manual.html", "formulas.html",
                 "site/raptor-studio/../../../etc/passwd"):
        assert _resolve_doc(name) is None, name
