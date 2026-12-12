"""The PDF manual's source, theme and distribution wiring.

The PDF itself is built in CI (it needs Ruby and Asciidoctor PDF), but the
pieces that make it reproducible are checked here: the inputs exist, the
theme names an embedded fallback for the glyphs Plex lacks, and the
installers, wheel and release workflow actually carry the file.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MANUAL = REPO / "manual"
THEME = MANUAL / "theme" / "raptor-studio-theme.yml"


def test_manual_inputs_are_present() -> None:
    result = subprocess.run(
        [sys.executable, "tools/build_manual_pdf.py", "--check"],
        cwd=REPO, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr + result.stdout
    assert "book.adoc" in result.stdout
    assert "raptor-studio-theme.yml" in result.stdout


def test_theme_uses_the_brand_fonts_and_fallbacks() -> None:
    theme = THEME.read_text(encoding="utf-8")
    for family in ("Space Grotesk", "IBM Plex Sans", "IBM Plex Mono"):
        assert f"    {family}:" in theme
    # The body font has no glyph for several arrows and math symbols; the
    # fallbacks are committed and listed in the theme.
    for fallback in ("Noto Sans Math", "Noto Sans Symbols 2"):
        assert fallback in theme
        assert (MANUAL / "theme" / "fonts" /
                {"Noto Sans Math": "NotoSansMath-Regular.ttf",
                 "Noto Sans Symbols 2": "NotoSansSymbols2-Regular.ttf"}[fallback]
                ).is_file()


def test_theme_uses_the_working_asciidoctor_pdf_keys() -> None:
    theme = THEME.read_text(encoding="utf-8")
    # These were silently ignored in an earlier theme: the TOC hierarchy,
    # the part-title rule and the page-number reset must keep working.
    assert "h1_border_width: [0, 0, 2.5, 0]" in theme
    assert "  h1:" in theme and "  h2:" in theme and "  h3:" in theme
    assert "numbering_start_at: after-toc" in theme
    assert "cell_line_height: 1.32" in theme


def test_theme_has_accessible_contrast_tokens() -> None:
    theme = THEME.read_text(encoding="utf-8")
    assert "font_color: '132238'" in theme     # body ink on white
    assert "font_color: 0B2340" in theme       # headings
    assert "font_color: 1371BB" in theme       # links
    assert "font_color: 5D7080" in theme       # muted captions


def test_installers_carry_the_manual() -> None:
    spec = (REPO / "installer" / "raptor.spec").read_text(encoding="utf-8")
    assert "raptor-studio-manual.pdf" in spec
    windows = (REPO / "installer" / "windows.iss").read_text(encoding="utf-8")
    assert "RAPTOR Studio Manual" in windows
    assert 'Parameters: "--manual"' in windows
    desktop = (REPO / "installer" / "linux" /
               "raptor-studio-manual.desktop").read_text(encoding="utf-8")
    assert "raptor-studio --manual" in desktop


def test_release_and_docs_workflows_build_the_pdf() -> None:
    release = (REPO / ".github" / "workflows" / "release.yml").read_text(
        encoding="utf-8")
    assert "manual-pdf" in release
    assert "tools/build_manual_pdf.py --status published" in release
    docs = (REPO / ".github" / "workflows" / "docs.yml").read_text(
        encoding="utf-8")
    assert "tools/build_manual_pdf.py --status unstable" in docs
    assert "raptor-studio-manual-unstable.pdf" in docs


def test_release_workflow_attaches_the_pdf() -> None:
    release = (REPO / ".github" / "workflows" / "release.yml").read_text(
        encoding="utf-8")
    assert "Attach the PDF to the Release" in release
    assert "raptor-studio-manual-${V}.pdf" in release or         "raptor-studio-manual-$V.pdf" in release


def test_book_adoc_names_all_theme_assets() -> None:
    book = (MANUAL / "book.adoc").read_text(encoding="utf-8")
    assert ":doctype: book" in book
    assert "include::generated/tutorial-includes.adoc[]" in book
    assert "include::generated/reference-includes.adoc[]" in book
    assert "include::generated/keyboard-shortcuts-includes.adoc[]" in book
    assert "include::generated/formulas-includes.adoc[]" in book
    assert "include::generated/appendix-includes.adoc[]" in book


def test_manual_is_not_accidentally_committed() -> None:
    """The PDF is a build product, not a source file in git."""
    gitignore = (REPO / ".gitignore").read_text(encoding="utf-8")
    assert "manual/raptor-studio-manual*.pdf" in gitignore
    assert "manual/generated/" in gitignore


def test_every_source_glyph_has_a_committed_font() -> None:
    """No tofu: every non-ASCII character has a committed glyph."""
    fonttools = pytest.importorskip("fontTools.ttLib")
    codepoints: set[int] = set()
    for path in (MANUAL / "theme" / "fonts").glob("*.ttf"):
        font = fonttools.TTFont(path)
        for table in font["cmap"].tables:
            codepoints.update(table.cmap)
    sources = [MANUAL / "book.adoc", MANUAL / "front-matter.adoc",
               REPO / "new_docs" / "book.adoc"]
    sources += sorted((REPO / "new_docs" / "chapters").glob("*.adoc"))
    for name in ("manual.adoc", "manual-reference.adoc", "advisor.adoc",
                 "formulas.adoc", "help.adoc", "dialogs.adoc", "panels.adoc",
                 "ui-reference.adoc"):
        path = REPO / "docs" / name
        if path.is_file():
            sources.append(path)
    sources.append(REPO / "docs" / "KEYBOARD_SHORTCUTS.md")
    missing = set()
    for path in sources:
        for char in path.read_text(encoding="utf-8"):
            if ord(char) > 127 and ord(char) not in codepoints:
                missing.add(char)
    assert not missing, "font fallback missing: " + ", ".join(
        f"U+{ord(char):04X} {char!r}" for char in sorted(missing))
