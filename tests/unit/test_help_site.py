"""The in-app Help tree is the Antora site, not the legacy single-page HTML."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from raptor.bundled import help_site_root
from raptor.gui.ui import help_targets
from raptor.gui.ui.help_viewer import _resolve_doc

REPO = Path(__file__).resolve().parents[2]


def _build_app_site_module():
    path = REPO / "docs-site" / "tools" / "build_app_site.py"
    spec = importlib.util.spec_from_file_location("build_app_site", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        help_targets.DIALOGS,
        help_targets.PANELS,
        help_targets.HELP,
        help_targets.UI_REFERENCE,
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


def test_text_source_blocks_use_the_highlighter_none_grammar(tmp_path):
    """The Help bundle's highlight.js has no `text` language. Asciidoctor's
    adapter labels untyped blocks `text`, so the app build must map those
    blocks to `none` (what it uses for a block with no language) or every
    page logs 'Could not find the language text' twice per block."""
    module = _build_app_site_module()
    page = tmp_path / "page.html"
    page.write_text(
        '<pre class="highlightjs highlight"><code class="language-text hljs" '
        'data-lang="text">left as text</code></pre>\n'
        '<pre class="highlightjs highlight nowrap"><code class="language-text hljs" '
        'data-lang="text">nowrap</code></pre>\n'
        '<pre class="highlightjs highlight"><code class="language-python hljs" '
        'data-lang="python">kept</code></pre>\n',
        encoding="utf-8")
    assert module.rewrite_text_source_blocks(tmp_path) == 2
    text = page.read_text(encoding="utf-8")
    assert text.count('class="language-none hljs"') == 2
    assert 'data-lang="text"' not in text
    assert 'class="language-python hljs" data-lang="python"' in text


def test_built_help_does_not_request_the_missing_text_grammar():
    site = _built_site()
    offenders = [
        page.relative_to(site)
        for page in site.rglob("*.html")
        if 'data-lang="text"' in page.read_text(
            encoding="utf-8", errors="replace")
    ]
    assert not offenders
def test_legacy_single_page_names_do_not_resolve():
    """There is no fallback outside the Antora tree, and `..` cannot escape it."""
    for name in ("book.html", "manual.html", "formulas.html",
                 "site/raptor-studio/../../../etc/passwd"):
        assert _resolve_doc(name) is None, name
