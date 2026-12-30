"""The PDF manual's source, theme and distribution wiring.

The PDF itself is built in CI (it needs Ruby and Asciidoctor PDF), but the
pieces that make it reproducible are checked here: the inputs exist, the
theme names an embedded fallback for the glyphs Plex lacks, and the
installers, wheel and release workflow actually carry the file.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import stat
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


@pytest.mark.parametrize(("built_at_utc", "cover"), [
    ("2026-12-29T13:59:59", "29 December 2026"),
    ("2026-12-29T14:00:00", "30 December 2026"),
    ("2026-12-29T21:44:10", "30 December 2026"),   # when 0.13.0's was built
    ("2026-06-30T14:00:00", "1 July 2026"),
])
def test_the_cover_date_is_the_date_in_brisbane(built_at_utc, cover) -> None:
    """CI runs on UTC, and 0.13.0's manual came out dated the day before."""
    epoch = int(dt.datetime.fromisoformat(built_at_utc + "+00:00").timestamp())
    result = subprocess.run(
        [sys.executable, "tools/build_manual_pdf.py", "--check"],
        cwd=REPO, capture_output=True, text=True,
        env={**os.environ, "TZ": "UTC", "SOURCE_DATE_EPOCH": str(epoch)})
    assert result.returncode == 0, result.stderr + result.stdout
    assert result.stdout.splitlines()[0].endswith(f", {cover}")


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
    for part in ("topics", "commands", "window", "dialogs", "cli", "lists"):
        assert f"include::generated/{part}-includes.adoc[]" in book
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


# -- cover, version byline, figure captions and theme audit ----------------


def test_cover_art_is_supersampled_and_emblem_is_large():
    from PIL import Image
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "make_cover", MANUAL / "theme" / "make_cover.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.SUPERSAMPLE >= 3
    bg = Image.open(MANUAL / "theme" / "cover-background.png")
    assert bg.size == (mod.W, mod.H)
    colours = bg.convert("RGB").getcolors(10_000_000)
    assert colours and len(colours) > 1000, "cover waves/grid lack anti-aliasing"
    emblem = Image.open(MANUAL / "theme" / "cover-emblem.png").convert("RGBA")
    pixels = (emblem.get_flattened_data()
              if hasattr(emblem, "get_flattened_data") else emblem.getdata())
    alphas = {px[3] for px in pixels}
    assert any(0 < a < 255 for a in alphas), "emblem edge is not anti-aliased"
    theme = THEME.read_text(encoding="utf-8")
    match = re.search(r"image: image:cover-emblem\.png\[width=(\d+)\]", theme)
    assert match and 200 <= int(match.group(1)) <= 230


def test_version_byline_is_explicit_on_cover_and_footer():
    book = (MANUAL / "book.adoc").read_text(encoding="utf-8")
    theme = THEME.read_text(encoding="utf-8")
    # Header metadata resolves after the defaults and feeds the PDF cover
    # revision line (Asciidoctor PDF builds: Version <revnumber> ...).
    for line in (":revnumber: {manual-version}",
                 ":revdate: {manual-date}",
                 ":revremark: {manual-status}",
                 ":version-label: Version"):
        assert line in book
    defaults_at = book.index("ifndef::manual-version[:manual-version:")
    assert defaults_at < book.index(":revnumber: {manual-version}")
    footer = theme[theme.index("\nfooter:"):]
    assert "Version {manual-version}" in footer
    assert "{manual-date}" in footer


def test_every_tutorial_image_has_a_caption_and_alt_text():
    chapters = sorted((REPO / "new_docs" / "chapters").glob("*.adoc"))
    seen = 0
    for path in chapters:
        lines = path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if not line.startswith("image::"):
                continue
            seen += 1
            match = re.match(r"image::([^\[]+)\[([^\]]*)\]", line)
            assert match, f"{path.name}:{index + 1}: malformed image"
            assert match.group(2).strip(), f"{path.name}:{index + 1}: no alt text"
            prev = lines[index - 1].strip() if index else ""
            assert prev.startswith(".") and len(prev) > 1, (
                f"{path.name}:{index + 1}: image has no .Caption block title")
    # Every figure is checked above; a fixed count broke whenever a
    # chapter gained or lost one.
    assert seen > 0
    for book in (MANUAL / "book.adoc", REPO / "new_docs" / "book.adoc"):
        assert ":figure-caption: Figure" in book.read_text(encoding="utf-8")
    playbook = (REPO / "docs-site" / "antora-playbook.yml").read_text(
        encoding="utf-8")
    assert "figure-caption: Figure" in playbook


def test_theme_print_sizes_and_contrast_meet_audit_floor():
    theme = THEME.read_text(encoding="utf-8")

    def _size(block: str, key: str = "font_size") -> float:
        m = re.search(rf"(?m)^\s*{key}:\s*([0-9.]+)\s*$", block)
        assert m, key
        return float(m.group(1))

    base = theme[theme.index("\nbase:"):theme.index("\nrole:")]
    table = theme[theme.index("\ntable:"):theme.index("\ncaption:")]
    caption = theme[theme.index("\ncaption:"):theme.index("\nlist:")]
    header = theme[theme.index("\nheader:"):theme.index("\nfooter:")]
    footer = theme[theme.index("\nfooter:"):theme.index("\nlink:")]
    assert _size(base) >= 10.5
    assert _size(table) >= 9.0
    assert _size(caption) >= 8.6
    assert _size(header) >= 7.8 and _size(footer) >= 7.8
    assert re.search(r"cell_padding:\s*[5-9]", table)

    def lum(hexes: str) -> float:
        v = hexes.lstrip("#")
        rgb = [int(v[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
               for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    muted = re.search(r"font_color:\s*['\"]?([0-9A-Fa-f]{6})'?\"?",
                      caption).group(1)
    for bg in ("FFFFFF", "F8FAFC"):
        a, b = sorted((lum(muted), lum(bg)), reverse=True)
        assert (a + 0.05) / (b + 0.05) >= 4.5, (muted, bg)


_FAKE_CONVERTER = r"""#!/usr/bin/env python3
import sys
from pathlib import Path

args = sys.argv[1:]
out = None
attrs = {}
i = 0
while i < len(args):
    if args[i] == "-o":
        out = Path(args[i + 1]); i += 2
    elif args[i] == "-a" and "=" in args[i + 1]:
        k, _, v = args[i + 1].partition("="); attrs[k] = v; i += 2
    else:
        i += 1
assert out is not None
lines = [
    "OpenPowerShift",
    "RAPTOR Studio Manual",
    "Version " + attrs.get("manual-version", ""),
    attrs.get("manual-date", ""),
]

content = ["BT /F1 12 Tf 72 760 Td"]
for n, line in enumerate(lines):
    if n:
        content.append("0 -20 Td")
    content.append("(" + line + ") Tj")
content.append("ET")
stream = "\n".join(content).encode("latin-1")
objects = [
    b"<< /Type /Catalog /Pages 2 0 R >>",
    b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
    b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
    b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
]
pdf = bytearray(b"%PDF-1.4\n")
offsets = [0]
for idx, obj in enumerate(objects, 1):
    offsets.append(len(pdf))
    pdf += str(idx).encode() + b" 0 obj\n" + obj + b"\nendobj\n"
xref = len(pdf)
pdf += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n"
pdf += b"0000000000 65535 f \n"
for off in offsets[1:]:
    pdf += f"{off:010d} 00000 n \n".encode()
pdf += b"trailer\n<< /Size " + str(len(objects) + 1).encode()
pdf += b" /Root 1 0 R >>\nstartxref\n" + str(xref).encode() + b"\n%%EOF\n"
pdf += b"%" + b"x" * 60000 + b"\n"
out.write_bytes(pdf)
"""

def test_build_passes_version_and_date_to_the_pdf_and_text_has_them(tmp_path):
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is not installed")
    converter = tmp_path / "asciidoctor-pdf-stub"
    converter.write_text(_FAKE_CONVERTER, encoding="utf-8")
    converter.chmod(converter.stat().st_mode | stat.S_IXUSR)
    output = tmp_path / "manual.pdf"
    result = subprocess.run(
        [sys.executable, "tools/build_manual_pdf.py",
         "--status", "published", "--version", "9.8.7",
         "--date", "15 December 2026", "--output", str(output),
         "--asciidoctor-pdf", str(converter)],
        cwd=REPO, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr + result.stdout
    text = subprocess.run(["pdftotext", str(output), "-"],
                          capture_output=True, text=True).stdout
    assert "Version 9.8.7" in text
    assert "15 December 2026" in text


# -- the contents, the page check and the tables ----------------------------


def _load(name: str):
    import importlib.util
    path = REPO / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_document_header_has_no_blank_line() -> None:
    """AsciiDoc ends the header at the first blank line.  Everything after it,
    the contents list and the version on the cover included, was once lost."""
    header = (MANUAL / "book.adoc").read_text(encoding="utf-8").split("\n\n")[0]
    for attribute in (":toc:", ":revnumber:", ":revdate:", ":figure-caption:",
                      ":version-label:"):
        assert attribute in header, attribute


GOOD_PAGES = ["RAPTOR Studio Manual\nVersion 1.2.3",
              "Contents\n1. Welcome ... 6\n2. Your First Model ... 13",
              "header\nA page with enough words on it to read.",
              "header\nIndex\nalpha, 1  beta, 2  gamma, 3"]


def test_page_check_accepts_a_sound_manual() -> None:
    check = _load("check_manual_pdf")
    assert check.find_faults(GOOD_PAGES, set(), "1.2.3") == []


@pytest.mark.parametrize("text, fault", [
    ('<div class="copyright-footer">', "raw HTML"),
    ("see xref:reference:manual.adoc[the manual]", "macro"),
    ("[[panel-results]]", "anchor"),
    ("The first line.\n+\nThe second line of it.", "continuation"),
    ("to zoom out. + The same charts come from it", "continuation"),
    ("+ Radios: one minus the product of them", "continuation"),
    ("Version {manual-version} of the manual", "attribute"),
    ("|===", "table delimiter"),
    ("two `PDU`s in one rack of the hall", "code mark"),
])
def test_page_check_finds_markup_on_a_page(text: str, fault: str) -> None:
    check = _load("check_manual_pdf")
    pages = [*GOOD_PAGES[:2], f"header\nSome words come first.\n{text}",
             GOOD_PAGES[3]]
    faults = check.find_faults(pages, set())
    assert any(fault in line for line in faults), faults


def test_page_check_leaves_arithmetic_and_placeholders_alone() -> None:
    check = _load("check_manual_pdf")
    page = ("header\nFiles are named <model>_<table>.csv in the folder.\n"
            "C(T) = (Cpm × R(T) + Cfail × F(T)) ÷ T\n+ ((1 - R_Cell) * R)")
    pages = [*GOOD_PAGES[:2], page, GOOD_PAGES[3]]
    assert check.find_faults(pages, set()) == []


def test_page_check_misses_nothing_at_the_front_and_back() -> None:
    check = _load("check_manual_pdf")
    faults = "\n".join(check.find_faults(
        ["RAPTOR Studio Manual", "header\nonly a few words on this page"], set()))
    assert "version" in faults
    assert "contents" in faults
    assert "index" in faults


def test_an_answer_may_hold_a_sidebar_of_its_own() -> None:
    """Equal delimiters closed the answer at its first formula, and the rest
    of it ran together with its list marks showing."""
    build = _load("build_manual_pdf")
    out = build._convert_answers(
        ".Answers\n[%collapsible]\n====\n. One\n+\n****\nR = 1\n****\n. Two\n====\n")
    assert out.split("\n")[:2] == [".Answers", "******"]
    assert out.count("******") == 2
    assert out.count("\n****\n") == 2


def test_a_command_line_box_is_an_aside_and_not_a_numbered_example() -> None:
    build = _load("build_manual_pdf")
    out = build._convert_answers(
        ".From the command line\n[%collapsible]\n====\n[source,bash]\n----\n"
        "raptor run a.rbds\n----\n====\nAfter")
    assert out.split("\n") == [
        ".From the command line", "******", "[source,bash]", "----",
        "raptor run a.rbds", "----", "******", "After"]


def test_the_guide_keeps_command_line_examples_in_boxes() -> None:
    """The guide teaches the application (#387). Only the pages that teach the
    command line, installation, the MCP server or developer options show
    commands openly."""
    open_pages = {"ch-cli.adoc", "ch16-mcp.adoc", "ch00-welcome.adoc",
                  "appendix-developer-options.adoc"}
    loose = []
    for path in sorted((REPO / "new_docs" / "chapters").glob("*.adoc")):
        if path.name in open_pages:
            continue
        boxed = False
        lines = path.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines, 1):
            if line == "====":
                boxed = not boxed and lines[number - 2] == "[%collapsible]"
            elif line == "[source,bash]" and not boxed:
                loose.append(f"{path.name}:{number}")
    assert not loose, loose


def test_reference_paragraphs_are_not_walls_of_text() -> None:
    """A paragraph over about 120 words fills a third of a page and hides the
    one fact that the reader wants.  Split it, or make it a list or a table."""
    long = []
    for path in sorted((REPO / "docs" / "reference").rglob("*.adoc")):
        text = re.sub(r"(?ms)^(----|\.\.\.\.)$.*?^\1$", "",
                      path.read_text(encoding="utf-8"))
        blocks = re.split(
            r"\n\s*\n|\n\+\n|\n(?=\|)|\n(?=[*.]+ )|::\n|\n(?=[^\n]+::$)",
            text, flags=re.M)
        long += [f"{path.relative_to(REPO)}: {len(block.split())} words: "
                 f"{block.strip()[:50]!r}"
                 for block in blocks if len(block.split()) > 120]
    assert not long, "\n".join(long)


def test_a_link_to_a_page_outside_the_pdf_says_it_is_online() -> None:
    sys.path.insert(0, str(REPO / "tools"))
    try:
        import build_manual_pdf as b
    finally:
        sys.path.pop(0)
    warnings: list[str] = []
    text = b._rewrite_xrefs("See xref:mcp:mcp-guide.adoc[the MCP server guide].", warnings)
    assert "[the MCP server guide (online)]" in text
    assert text.startswith("See link:")
    assert not warnings
