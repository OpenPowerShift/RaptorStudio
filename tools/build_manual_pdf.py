#!/usr/bin/env python3
"""Build the RAPTOR Studio PDF manual from the canonical AsciiDoc sources.

The checked-in master, ``manual/book.adoc``, is ordinary AsciiDoc.  This
script does the small amount of preparation a single-document PDF needs:

* it reads the chapter order from ``new_docs/book.adoc`` so the tutorial
  cannot drift from the book;
* it copies the source pages into ``manual/generated/src`` and rewrites
  Antora ``xref:`` targets to anchors in the one PDF document;
* it turns ``opsmodel::Name[]`` into a link to the companion model;
* it renders AsciiMath (inline ``stem:[...]`` and ``[stem]`` display
  blocks) to vector SVG with the vendored MathJax node package.  The
  linear Unicode conversion is kept only as a fallback when the optional
  converter is unavailable or fails (the HTML edition keeps MathJax);
* it converts the Markdown keyboard-shortcut page to AsciiDoc;
* it includes the reference pages that exist in the checkout, so the PDF
  builds before and after the in-flight reference-documentation PRs land.

Then it runs Asciidoctor PDF with the RAPTOR Studio theme and writes the
requested PDF.

Usage::

    python tools/build_manual_pdf.py
    python tools/build_manual_pdf.py --status published --version 0.13.0
    python tools/build_manual_pdf.py --check

The build needs Ruby and the ``asciidoctor-pdf`` gem (2.3.x).  CI installs
both; a local checkout can use mise/rbenv or a system Ruby.  Fonts and cover
art are committed, so no network access is needed during the build.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "manual"
GENERATED = MANUAL / "generated"
SRC = GENERATED / "src"
THEME = MANUAL / "theme" / "raptor-studio-theme.yml"
THEMESDIR = MANUAL / "theme"
FONTSDIR = MANUAL / "theme" / "fonts"
BOOK = MANUAL / "book.adoc"
TUTORIAL_BOOK = REPO / "new_docs" / "book.adoc"
CHAPTERS = REPO / "new_docs" / "chapters"
DOCS = REPO / "docs"
DOCS_SITE = REPO / "docs-site"
FORMULA_SCRIPT = DOCS_SITE / "tools" / "render_formulas.js"
FORMULA_MAX_WIDTH_PT = 430.0
FORMULA_INLINE_MAX_WIDTH_PT = 210.0

sys.path.insert(0, str(DOCS_SITE / "tools"))
from build_content import REFERENCE_MODULES, reference_source  # noqa: E402

#: Page-name -> anchor used by the single-document PDF.  Chapters carry an
#: explicit [[anchor]]; the reference pages get a wrapper anchor in the
#: generated include (see ``reference_includes``).
PAGE_ANCHORS = {
    "manual.adoc": "reference-manual",
    "dialogs.adoc": "reference-dialogs",
    "panels.adoc": "reference-panels",
    "ui-reference.adoc": "reference-ui",
    "manual-reference.adoc": "reference-ui",
    "command-index.adoc": "reference-command-index",
    "advisor.adoc": "reference-advisor",
    "help.adoc": "reference-help",
    "formulas.adoc": "formulas",
    "KEYBOARD_SHORTCUTS.md": "keyboard-shortcuts",
    "keyboard-shortcuts.adoc": "keyboard-shortcuts",
}

#: Module names used by Antora's xref macro; only needed to recognise a
#: target, not to resolve it.
MODULES = {
    "user-guide-start", "user-guide-modelling", "user-guide-operations",
    "user-guide-analysis", "user-guide-appendices", "reference",
    "formulas", "mcp", "formats", "analytical", "engine", "development",
    *REFERENCE_MODULES,
}

#: AsciiMath names that become a single Unicode glyph.  Longest names first
#: so ``eta`` does not eat the ``eta`` in another word.
GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
    "epsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ",
    "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ",
    "nu": "ν", "xi": "ξ", "omicron": "ο", "pi": "π", "rho": "ρ",
    "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ",
    "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ",
    "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}

SYMBOLS = {
    "+-": "±", "xx": "×", "~~": "≈", "!=": "≠", "<=": "≤",
    ">=": "≥", "->": "→", "=>": "⇒", "//": "/", "dot": "·",
    "integral": "∫", "int": "∫", "sum": "∑", "prod": "∏",
    "oo": "∞", "infty": "∞", "inf": "∞", "dif": "d", "prop": "∝",
    "in": "∈", "notin": "∉",
    "sub": "⊂", "sup": "⊃", "AA": "∀", "EE": "∃",
}

SUBSCRIPT = dict(zip(
    "0123456789+-=()aehijklmnoprstuvx",
    "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ"))
SUPERSCRIPT = dict(zip(
    "0123456789+-=()abcdefghijklmnoprstuvwxyz",
    "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ"))


def _read_version() -> str:
    with (REPO / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)["project"]["version"]


def _git_revision() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO,
            check=True, capture_output=True, text=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _first_anchor(text: str) -> str | None:
    match = re.search(r"^\[\[([A-Za-z0-9_.:-]+)\]\]", text, re.MULTILINE)
    return match.group(1) if match else None


def _strip_document_header(text: str) -> str:
    """Drop a source page's own document title and document attributes.

    The PDF has one document title.  A page that starts with ``= Title``
    keeps its body; a page that starts with ``[[anchor]]`` keeps the anchor
    (it is a section, not a document).
    """
    lines = text.splitlines()
    index = 0
    if lines and lines[0].startswith("= "):
        index = 1
    # Attributes belong to the page's own document, not to the combined PDF.
    while index < len(lines):
        line = lines[index]
        if not line.strip() or line.startswith(":"):
            index += 1
            continue
        break
    if index:
        lines = lines[index:]
    return "\n".join(lines).lstrip("\n")


def _substitute_scripts(text: str, marker: str, table: dict[str, str]) -> str:
    """Keep linear sub/superscripts; they are searchable and font-safe.

    Unicode subscripts are not present in every body font (IBM Plex Sans
    lacks several), and a missing glyph in a printed manual is worse than an
    underscore.  ``A_o`` and ``p^n`` are the notation used in the prose.
    """
    out: list[str] = []
    i = 0
    while i < len(text):
        if text[i] != marker:
            out.append(text[i])
            i += 1
            continue
        j = i + 1
        if j >= len(text):
            out.append(marker)
            i += 1
            continue
        if text[j] in "{(":
            depth = 1
            k = j + 1
            while k < len(text) and depth:
                if text[k] == text[j]:
                    depth += 1
                elif text[k] == {"{": "}", "(": ")"}[text[j]]:
                    depth -= 1
                k += 1
            body = text[j + 1:k - 1] if depth == 0 else text[j + 1:]
            out.append(f"{marker}({body})")
            i = k
            continue
        match = re.match(r"[A-Za-z0-9]+", text[j:])
        if not match:
            out.append(marker)
            i += 1
            continue
        body = match.group(0)
        out.append(marker + body)
        i = j + len(body)
    return "".join(out)

def _replace_calls(text: str, name: str, open_glyph: str, close_glyph: str) -> str:
    """Replace ``name(inner)`` with ``open_glyph inner close_glyph``."""
    pattern = re.compile(rf"\b{re.escape(name)}\s*\(")
    pos = 0
    out: list[str] = []
    while True:
        match = pattern.search(text, pos)
        if not match:
            out.append(text[pos:])
            break
        out.append(text[pos:match.start()])
        depth = 1
        k = match.end()
        while k < len(text) and depth:
            if text[k] == "(":
                depth += 1
            elif text[k] == ")":
                depth -= 1
            k += 1
        inner = text[match.end():k - 1] if depth == 0 else text[match.end():]
        out.append(f"{open_glyph}{inner}{close_glyph}")
        pos = k
    return "".join(out)


def _asciimath(text: str) -> str:
    """A readable Unicode rendering of the AsciiMath subset the manual uses.

    It is intentionally not a TeX renderer: the result is real text, so it
    can be selected, searched, copied and read by a screen reader.  The
    formulas are short and this notation is unambiguous for them.
    """
    # Protect quoted labels such as "Green" and "all Red" from operator
    # substitution, then put them back without the quotes.
    quoted: list[str] = []

    def hold(match: re.Match[str]) -> str:
        quoted.append(match.group(1))
        return f"\x00{len(quoted) - 1}\x01"

    work = re.sub(r'"([^"]*)"', hold, text)

    # Functions first, while their parentheses are still visible.
    work = _replace_calls(work, "sqrt", "√(", ")")
    work = _replace_calls(work, "ceil", "⌈", "⌉")
    work = _replace_calls(work, "floor", "⌊", "⌋")
    work = _replace_calls(work, "binom", "C(", ")")

    # Word-sized operators and Greek names.
    for name in sorted(GREEK, key=len, reverse=True):
        work = re.sub(rf"\b{name}\b", GREEK[name], work)
    for name in sorted(SYMBOLS, key=len, reverse=True):
        work = re.sub(
            rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])",
            SYMBOLS[name], work)
    work = work.replace("...", "…")
    work = work.replace(" - ", " − ")
    work = work.replace("+-", "±").replace("xx", "×")

    # Sub/superscripts after the words above have become glyphs.
    work = _substitute_scripts(work, "_", SUBSCRIPT)
    work = _substitute_scripts(work, "^", SUPERSCRIPT)

    # Tidy spaces around operators without touching text labels.
    work = re.sub(r"\s*/\s*", " / ", work)
    work = re.sub(r"\s*([=<>≤≥≠≈±×·])\s*", r" \1 ", work)
    work = re.sub(r"\s+", " ", work).strip()

    # Restore held labels.
    def release(match: re.Match[str]) -> str:
        return quoted[int(match.group(1))]

    work = re.sub(r"\x00(\d+)\x01", release, work)
    return work


def _escape_inline(text: str) -> str:
    """Make converted formula text literal inside ``[.formula]#...#``.

    Underscores and carets are left alone: a single ``_o`` is not emphasis
    in Asciidoctor, and a backslash would be printed literally.  The
    characters that would start another inline construct are escaped.
    """
    for char in ("*", "#", "[", "]", "`"):
        text = text.replace(char, "\\" + char)
    return text


class FormulaRenderer:
    """Batch-render AsciiMath to SVG with the vendored MathJax Node package.

    The linear Unicode fallback is used only when Node.js / mathjax-full
    is unavailable or a single formula fails to convert; a normal build
    has no raw ``stem:`` markers or linear placeholders in the generated
    AsciiDoc.
    """

    def __init__(self, out_dir: Path, *, node: str | None = None,
                 script: Path | None = None) -> None:
        self.out_dir = Path(out_dir)
        self.node = node or _find_node()
        self.script = Path(script) if script is not None else FORMULA_SCRIPT
        default_script = script is None
        modules = DOCS_SITE / "node_modules" / "mathjax-full"
        self.enabled = bool(
            self.node and self.script.is_file()
            and (not default_script or modules.is_dir()))
        self.error: str = ""
        self._next_id = 0
        self._cache: dict[tuple[str, bool, float], str] = {}

    def render(self, requests: list[dict]) -> list[str | None]:
        """Render requests in one Node invocation; return SVG filenames/None."""
        results: list[str | None] = [None] * len(requests)
        pending: list[int] = []
        payload: list[dict] = []
        for index, req in enumerate(requests):
            key = (str(req["expr"]), bool(req.get("display")),
                   float(req.get("max_width") or 0))
            cached = self._cache.get(key)
            if cached is not None:
                results[index] = cached
            else:
                pending.append(index)
                payload.append({"expr": key[0], "display": key[1],
                                "max_width": key[2]})
        if not payload or not self.enabled:
            return results
        try:
            proc = subprocess.run(
                [self.node, str(self.script)],
                input=json.dumps({"formulas": payload}), text=True,
                capture_output=True, cwd=REPO, check=False)
        except OSError as exc:
            self.error = str(exc)
            return results
        if proc.returncode != 0:
            self.error = (proc.stderr or proc.stdout or "").strip()
            return results
        try:
            parsed = json.loads(proc.stdout)
            rendered = parsed.get("results") or []
        except (json.JSONDecodeError, AttributeError) as exc:
            self.error = f"invalid formula renderer output: {exc}"
            return results
        self.out_dir.mkdir(parents=True, exist_ok=True)
        for index, item in zip(pending, rendered):
            if not item.get("ok") or not item.get("svg"):
                continue
            self._next_id += 1
            filename = f"formula-{self._next_id:04d}.svg"
            (self.out_dir / filename).write_text(item["svg"], encoding="utf-8")
            key = (str(requests[index]["expr"]),
                   bool(requests[index].get("display")),
                   float(requests[index].get("max_width") or 0))
            self._cache[key] = filename
            results[index] = filename
        return results


def _find_node() -> str | None:
    explicit = os.environ.get("RAPTOR_NODE")
    if explicit:
        return explicit if Path(explicit).is_file() else None
    return shutil.which("node")


def _escape_attr(text: str, *, inline: bool = True) -> str:
    """Escape alt text so AsciiDoc keeps the AsciiMath expression literal.

    AsciiMath includes ``((...))`` (indexterm syntax), ``"`` labels and
    ``[...]`` brackets.  Inline image attributes run AsciiDoc inline
    substitutions, so wrap them in a pass-through; block image alt text
    does not expand macros, so neutralise the markup sequences directly.
    """
    escaped = (text.replace("&", "&amp;").replace('"', "&quot;")
               .replace("\n", " ").replace("\r", " "))
    if inline:
        return f"pass:[{escaped.replace(']', '\\]')}]"
    escaped = escaped.replace("((", "( (").replace("))", ") )")
    return escaped.replace("<<", "&lt;&lt;").replace(">>", "&gt;&gt;")


#: A [stem] display block: [stem], ++++, expression lines, ++++.
_STEM_BLOCK_RE = re.compile(
    r"(?m)^\[stem\][ \t]*\r?\n\+\+\+\+[ \t]*\r?\n"
    r"(.*?)\r?\n\+\+\+\+[ \t]*$", re.S)


def _append_inline_stem(parts: list[tuple], text: str) -> None:
    pos = 0
    needle = "stem:["
    while True:
        start = text.find(needle, pos)
        if start < 0:
            parts.append(("text", text[pos:]))
            return
        parts.append(("text", text[pos:start]))
        depth = 1
        i = start + len(needle)
        in_quote = False
        while i < len(text) and depth:
            char = text[i]
            if char == '"':
                in_quote = not in_quote
            elif not in_quote:
                if char == "[":
                    depth += 1
                elif char == "]":
                    depth -= 1
            i += 1
        formula = (text[start + len(needle):i - 1]
                   if depth == 0 else text[start + len(needle):])
        parts.append(("formula", formula, False))
        pos = i


def _split_stem(text: str) -> list[tuple]:
    """Return text/formula parts, with display blocks before inline."""
    parts: list[tuple] = []
    pos = 0
    for match in _STEM_BLOCK_RE.finditer(text):
        _append_inline_stem(parts, text[pos:match.start()])
        parts.append(("formula", match.group(1).strip(), True))
        pos = match.end()
    _append_inline_stem(parts, text[pos:])
    return parts


def _replace_stem(text: str, *, renderer: FormulaRenderer | None = None,
                  warnings: list[str] | None = None) -> str:
    """Render every AsciiMath formula to an SVG image or linear fallback."""
    parts = _split_stem(text)
    tokens: list[object] = []
    requests: list[dict] = []
    for part in parts:
        if part[0] == "text":
            if part[1]:
                tokens.append(part[1])
        else:
            tokens.append(len(requests))
            requests.append({
                "expr": part[1], "display": bool(part[2]),
                "max_width": (FORMULA_MAX_WIDTH_PT if part[2]
                              else FORMULA_INLINE_MAX_WIDTH_PT),
            })
    names = (renderer.render(requests) if renderer is not None
             else [None] * len(requests))
    out: list[str] = []
    for token in tokens:
        if isinstance(token, str):
            out.append(token)
            continue
        req = requests[token]
        name = names[token] if token < len(names) else None
        if name:
            if req["display"]:
                alt = _escape_attr(req["expr"], inline=False)
                out.append(f'image::{name}[alt="{alt}",role=formula]')
            else:
                alt = _escape_attr(req["expr"])
                out.append(f'image:{name}[alt="{alt}",role=formula]')
        else:
            if (renderer is not None and renderer.enabled
                    and warnings is not None):
                warnings.append(
                    "formula rendered as linear fallback: "
                    f"{req['expr'][:60]}")
            linear = _escape_inline(_asciimath(req["expr"]))
            out.append(f"[.formula]#{linear}#")
    return "".join(out)


def _page_anchor_for(page: str, xref_text: str | None = None) -> str | None:
    module, _, name = page.rpartition(":")
    if module in REFERENCE_MODULES:
        # Two modules can hold a page of the same name.
        return f"{module}-{name.removesuffix('.adoc')}"
    if name in PAGE_ANCHORS:
        return PAGE_ANCHORS[name]
    path = CHAPTERS / name
    if path.is_file():
        anchor = _first_anchor(path.read_text(encoding="utf-8"))
        if anchor:
            return anchor
    return None


def _online_url(page: str) -> str | None:
    """The public docs page for a source that is not in this PDF."""
    if ":" not in page:
        return None
    module, _, name = page.partition(":")
    if module not in MODULES:
        return None
    name = re.sub(r"\.(adoc|md)$", ".html", name)
    if module == "ROOT":
        return f"{{manual-site-url}}raptor-studio/{name}"
    return f"{{manual-site-url}}raptor-studio/{module}/{name}"


def _rewrite_xrefs(text: str, warnings: list[str]) -> str:
    pattern = re.compile(r"xref:([^\[\]\n]+?)\[([^\]]*)\]")

    def repl(match: re.Match[str]) -> str:
        target = match.group(1).strip()
        label = match.group(2)
        page, _, anchor = target.partition("#")
        if not page:
            return f"<<{anchor},{label}>>" if label else f"<<{anchor}>>"
        anchor = anchor or _page_anchor_for(page)
        if anchor:
            return f"<<{anchor},{label}>>" if label else f"<<{anchor}>>"
        url = _online_url(page)
        if url:
            return f"link:{url}[{label or page}]"
        warnings.append(f"unresolved xref target: {target}")
        return label or target

    return pattern.sub(repl, text)


def _rewrite_opsmodel(text: str) -> str:
    pattern = re.compile(r"opsmodel:([A-Za-z0-9_.-]+)\[([^\]]*)\]")
    return pattern.sub(
        lambda m: (f"link:{REPO_URL}/blob/main/new_docs/models/"
                   f"{m.group(1)}.rbds[`models/{m.group(1)}.rbds`]"),
        text)


REPO_URL = "https://github.com/OpenPowerShift/RaptorStudio"


def _shift_headings(text: str, levels: int) -> str:
    """Move section headings down by *levels* without a leveloffset attribute.

    Asciidoctor's ``:leveloffset:`` is stateful around includes and a part
    title after a shifted include can be parsed as a chapter.  Shifting the
    generated copy is deterministic and leaves the master's parts alone.
    """
    if levels <= 0:
        return text
    out: list[str] = []
    fenced = False
    fence = ""
    for line in text.splitlines():
        if line.startswith(("----", "....", "++++", "////")):
            if not fenced:
                fenced, fence = True, line[:4]
            elif line.startswith(fence):
                fenced = False
            out.append(line)
            continue
        if not fenced and re.match(r"^=+ ", line):
            line = "=" * levels + line
        out.append(line)
    return "\n".join(out)


def _convert_answers(text: str) -> str:
    """Turn the book's collapsible answer blocks into titled sidebars.

    A PDF has no collapsible details.  An example block would print
    "Example 1. Answers"; a sidebar keeps the title "Answers" and gives the
    key a quiet background that reads as a reveal, not another example.
    """
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        if (lines[i] in (".Answer", ".Answers")
                and i + 2 < len(lines)
                and lines[i + 1].strip() == "[%collapsible]"
                and lines[i + 2].strip() == "===="):
            out.append(lines[i])
            out.append("****")
            i += 3
            while i < len(lines) and lines[i].strip() != "====":
                out.append(lines[i])
                i += 1
            out.append("****")
            i += 1  # the closing ====
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def _normalise(text: str, *, source: str, warnings: list[str],
               shift: int = 0, formulas: FormulaRenderer | None = None) -> str:
    text = _strip_document_header(text)
    # Glyphs the body font does not carry, and a collapsible marker that has
    # no meaning in a printed PDF.
    text = text.replace("▸", "→")
    text = text.replace("⟳", "Reload")
    text = text.replace("⌂", "Home")
    text = _convert_answers(text)
    text = text.replace("[%collapsible]\n", "")
    text = _rewrite_xrefs(text, warnings)
    text = _rewrite_opsmodel(text)
    text = _replace_stem(text, renderer=formulas, warnings=warnings)
    if source.startswith("appendix-"):
        # Use Asciidoctor's appendix style (Appendix A, B, ...), and do not
        # print "Chapter 34. Appendix: Glossary".
        text = re.sub(r"^== Appendix: ", "== ", text, flags=re.MULTILINE)
        if not re.search(r"^\[appendix\]", text, flags=re.MULTILINE):
            text = re.sub(r"^(== )", r"[appendix]\n\1", text,
                          count=1, flags=re.MULTILINE)
    return _shift_headings(text, shift)


def _book_chapter_order() -> list[str]:
    if not TUTORIAL_BOOK.is_file():
        return sorted(p.name for p in CHAPTERS.glob("*.adoc"))
    out = []
    for match in re.finditer(r"^include::chapters/([^\[\]]+)\[\]",
                             TUTORIAL_BOOK.read_text(encoding="utf-8"),
                             re.MULTILINE):
        name = match.group(1).strip()
        if (CHAPTERS / name).is_file():
            out.append(name)
    return out


def _copy_source(rel: str, text: str) -> str:
    target = SRC / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return f"src/{rel}"


def _stage_images() -> Path:
    """Copy the tutorial images, substituting an embeddable diagram font.

    Prawn SVG (the renderer Asciidoctor PDF uses) cannot load a system font
    from an SVG's ``font-family`` attribute and silently falls back to the
    non-embedded Helvetica base font.  The generated diagrams name
    ``Helvetica, Arial, sans-serif``; point them at the embedded IBM Plex
    Sans so they stay vector, searchable and consistent with the prose.
    """
    source = REPO / "new_docs" / "images"
    target = GENERATED / "images"
    shutil.copytree(source, target, dirs_exist_ok=True)
    for svg in target.glob("*.svg"):
        text = svg.read_text(encoding="utf-8")
        if "Helvetica" not in text and "Arial" not in text:
            continue
        text = text.replace("Helvetica, Arial, sans-serif", "IBM Plex Sans")
        text = text.replace("Helvetica", "IBM Plex Sans")
        text = text.replace("Arial", "IBM Plex Sans")
        svg.write_text(text, encoding="utf-8")
    return target


def _join_md_paragraphs(lines: list[str]) -> list[str]:
    """Join wrapped Markdown paragraph lines before inline conversion.

    KEYBOARD_SHORTCUTS.md wraps bold text across a line (``*Bring to
    Front* and *Bring`` / ``Forward*``).  Converting one line at a time
    leaves literal underscores in the PDF.
    """
    joined: list[str] = []
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            joined.append(" ".join(part.strip() for part in paragraph))
            paragraph.clear()

    for line in lines:
        starts_block = (
            not line.strip() or line.startswith(("#", "|", "- ", "* ", "+ ", ">"))
            or re.match(r"^\d+\.\s", line))
        if starts_block:
            flush()
            joined.append(line)
        else:
            paragraph.append(line)
    flush()
    return joined


def _md_to_asciidoc(text: str) -> str:
    """Convert the small Markdown subset used by KEYBOARD_SHORTCUTS.md."""
    lines = _join_md_paragraphs(text.splitlines())
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            if level == 1:
                # The chapter wrapper supplies the title.
                index += 1
                continue
            # Markdown ## is a top section in the generated chapter; the
            # shift step adds one more level for the chapter wrapper.
            out.append("=" * level + " " + line[level:].strip())
            index += 1
            continue
        if (line.startswith("|") and index + 1 < len(lines)
                and re.match(r"^\|[-|: ]+\|$", lines[index + 1])):
            header = [c.strip() for c in line.strip().strip("|").split("|")]
            widths = "1,3" if len(header) == 2 else ",".join(
                ["1"] * len(header))
            out.append(f'[cols="{widths}",options="header"]')
            out.append("|===")
            out.append("| " + " | ".join(_md_inline(c) for c in header))
            index += 2
            while index < len(lines) and lines[index].startswith("|"):
                cells = [c.strip() for c in
                         lines[index].strip().strip("|").split("|")]
                out.append("| " + " | ".join(_md_inline(c) for c in cells))
                index += 1
            out.append("|===")
            continue
        if line.startswith("- "):
            out.append("* " + _md_inline(line[2:]))
            index += 1
            continue
        if line.startswith("\\*"):
            out.append("pass:[*]" + line[2:])
            index += 1
            continue
        if re.match(r"^\d+\.\s", line):
            out.append(". " + _md_inline(re.sub(r"^\d+\.\s", "", line)))
            index += 1
            continue
        out.append(_md_inline(line))
        index += 1
    return "\n".join(out).strip() + "\n"


def _md_inline(text: str) -> str:
    text = text.replace("▸", "→")
    text = re.sub(r"\*\*([^*]+)\*\*", r"*\1*", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"_\1_", text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"link:\2[\1]", text)
    return text


def _write_generated(warnings: list[str]) -> None:
    if GENERATED.exists():
        shutil.rmtree(GENERATED)
    SRC.mkdir(parents=True)
    GENERATED.mkdir(parents=True, exist_ok=True)
    _stage_images()
    formula_renderer = FormulaRenderer(GENERATED / "images")
    if not formula_renderer.enabled:
        warnings.append(
            "MathJax formula renderer unavailable (Node.js 20+ and "
            "`npm ci` in docs-site are needed); formulas use linear fallback")

    order = _book_chapter_order()
    appendices = [name for name in order if name.startswith("appendix-")]
    tutorial = [name for name in order if not name.startswith("appendix-")]

    # Tutorial chapters: their level-1 headings become level-2 chapters.
    tutorial_lines = [
        "// Generated by tools/build_manual_pdf.py -- do not edit.",
    ]
    for name in tutorial:
        text = (CHAPTERS / name).read_text(encoding="utf-8")
        rel = _copy_source(f"new_docs/chapters/{name}",
                           _normalise(text, source=name, warnings=warnings,
                                      formulas=formula_renderer))
        tutorial_lines.append(f"include::{rel}[]")
    (GENERATED / "tutorial-includes.adoc").write_text(
        "\n".join(tutorial_lines) + "\n", encoding="utf-8")

    # Reference pages.  Each page is wrapped in a level-2 chapter heading and
    # included at leveloffset +2, so its own level-1 headings become level-3
    # sections inside that chapter.
    reference: list[str] = [
        "// Generated by tools/build_manual_pdf.py -- do not edit.",
    ]

    def add_page(filename: str, anchor: str, title: str,
                 include_title: bool = False) -> None:
        path = DOCS / filename
        if not path.is_file():
            return
        text = path.read_text(encoding="utf-8")
        text = _normalise(text, source=filename, warnings=warnings, shift=1,
                          formulas=formula_renderer)
        rel = _copy_source(f"docs/{filename}", text)
        reference.append(f"[[{anchor}]]")
        reference.append(f"== {title}")
        reference.append(f"include::{rel}[]")
        reference.append("")

    add_page("manual.adoc", "reference-manual", "Using this reference")
    add_page("help.adoc", "reference-help", "Getting help")
    #: The list that opens each group of chapters.
    lists = {"reference-window": ("panels.adoc", "reference-panels",
                                  "Panels"),
             "reference-dialogs": ("dialogs.adoc", "reference-dialogs",
                                   "Dialogs")}
    for module, stems in REFERENCE_MODULES.items():
        if module in lists:
            add_page(*lists[module])
        for stem in stems:
            source = REPO / reference_source(module, stem)
            heading = re.search(r"^= (.+)$",
                                source.read_text(encoding="utf-8"), re.M)
            assert heading is not None, source
            add_page(str(source.relative_to(DOCS)), f"{module}-{stem}",
                     heading.group(1))
    if (DOCS / "manual-reference.adoc").is_file():
        # ui-reference.adoc includes this page; stage it even when it is not
        # a top-level chapter, so the include resolves.
        text = (DOCS / "manual-reference.adoc").read_text(encoding="utf-8")
        _copy_source(
            "docs/manual-reference.adoc",
            _normalise(text, source="manual-reference.adoc",
                       warnings=warnings, shift=1, formulas=formula_renderer))
    if (DOCS / "ui-reference.adoc").is_file():
        add_page("ui-reference.adoc", "reference-ui", "Every ribbon control")
    elif (DOCS / "manual-reference.adoc").is_file():
        add_page("manual-reference.adoc", "reference-ui", "Every ribbon control")
    add_page("advisor.adoc", "reference-advisor", "The Advisor")
    add_page("command-index.adoc", "reference-command-index", "Command index")
    if len(reference) == 1:
        reference.append(
            "The reference pages are not available in this checkout.")
    (GENERATED / "reference-includes.adoc").write_text(
        "\n".join(reference) + "\n", encoding="utf-8")

    # Keyboard shortcuts: Markdown -> AsciiDoc, then the section headings
    # become level-3 sections under the chapter.
    shortcuts = DOCS / "KEYBOARD_SHORTCUTS.md"
    shortcut_lines = [
        "// Generated by tools/build_manual_pdf.py -- do not edit.",
    ]
    if shortcuts.is_file():
        converted = _md_to_asciidoc(shortcuts.read_text(encoding="utf-8"))
        converted = _shift_headings(converted, 1)
        rel = _copy_source("docs/keyboard-shortcuts.adoc", converted)
        shortcut_lines += [
            "[[keyboard-shortcuts]]",
            "== Keyboard shortcuts",
            f"include::{rel}[]",
        ]
    else:
        shortcut_lines.append(
            "The keyboard-shortcut page is not available in this checkout.")
    (GENERATED / "keyboard-shortcuts-includes.adoc").write_text(
        "\n".join(shortcut_lines) + "\n", encoding="utf-8")

    # Formulas.
    formula_lines = [
        "// Generated by tools/build_manual_pdf.py -- do not edit.",
    ]
    formulas = DOCS / "formulas.adoc"
    if formulas.is_file():
        text = _normalise(formulas.read_text(encoding="utf-8"),
                          source="formulas.adoc", warnings=warnings, shift=1,
                          formulas=formula_renderer)
        rel = _copy_source("docs/formulas.adoc", text)
        formula_lines += [
            "[[formulas-chapter]]",
            "== Reliability formulas",
            f"include::{rel}[]",
        ]
    else:
        formula_lines.append("The formulas page is not available in this checkout.")
    (GENERATED / "formulas-includes.adoc").write_text(
        "\n".join(formula_lines) + "\n", encoding="utf-8")

    # Appendices: from the book's own include order, minus the tutorial.
    appendix_lines = [
        "// Generated by tools/build_manual_pdf.py -- do not edit.",
    ]
    if not appendices:
        appendices = sorted(p.name for p in CHAPTERS.glob("appendix-*.adoc"))
    for name in appendices:
        text = (CHAPTERS / name).read_text(encoding="utf-8")
        rel = _copy_source(f"new_docs/chapters/{name}",
                           _normalise(text, source=name, warnings=warnings,
                                      formulas=formula_renderer))
        appendix_lines.append(f"include::{rel}[]")
    (GENERATED / "appendix-includes.adoc").write_text(
        "\n".join(appendix_lines) + "\n", encoding="utf-8")


def _require_inputs() -> list[str]:
    missing = []
    for path in (BOOK, THEME, FONTSDIR, THEMESDIR / "cover-background.png",
                 THEMESDIR / "cover-emblem.png"):
        if not path.exists():
            missing.append(str(path.relative_to(REPO)))
    if not any((FONTSDIR).glob("*.ttf")):
        missing.append("manual/theme/fonts/*.ttf")
    return missing


def _run_asciidoctor(output: Path, attrs: dict[str, str],
                     command: str | None, strict: bool = False) -> None:
    executable = command or shutil.which("asciidoctor-pdf")
    if executable is None:
        # A gem-installed binstub may have a shebang that points at a Ruby
        # outside PATH; `ruby -S` runs the same script with the current Ruby.
        executable = "asciidoctor-pdf"
    cmd = [executable, "-o", str(output)]
    for key, value in attrs.items():
        cmd += ["-a", f"{key}={value}"]
    if strict:
        cmd.append("--failure-level=WARN")
    cmd.append(str(BOOK))
    print("+", " ".join(cmd), flush=True)
    try:
        result = subprocess.run(cmd, cwd=MANUAL, check=False)
    except FileNotFoundError:
        result = None
    if result is None or result.returncode == 127:
        # A gem-installed binstub may have a shebang that points at a Ruby
        # outside PATH; `ruby -S` runs the same script with the current Ruby.
        cmd = ["ruby", "-S", "asciidoctor-pdf"] + cmd[1:]
        print("+", " ".join(cmd), flush=True)
        result = subprocess.run(cmd, cwd=MANUAL, check=False)
    if result.returncode != 0:
        raise SystemExit(f"asciidoctor-pdf failed with exit code {result.returncode}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", help="manual version (default: pyproject.toml)")
    parser.add_argument("--status", choices=("unstable", "published"),
                        default="unstable",
                        help="build channel (default: unstable)")
    parser.add_argument("--date", help="build date shown on the cover")
    parser.add_argument("--output", type=Path,
                        help="PDF path (default: manual/raptor-studio-manual[-unstable].pdf)")
    parser.add_argument("--asciidoctor-pdf",
                        help="path to the asciidoctor-pdf executable")
    parser.add_argument("--check", action="store_true",
                        help="check the inputs and generated sources only")
    parser.add_argument("--strict", action="store_true",
                        help="treat Asciidoctor warnings as errors")
    args = parser.parse_args()

    missing = _require_inputs()
    if missing:
        print("Missing manual inputs:", file=sys.stderr)
        for item in missing:
            print(f"  - {item}", file=sys.stderr)
        return 1

    version = args.version or _read_version()
    if args.status == "unstable" and not version.endswith("-unstable"):
        version = f"{version}-unstable"
    status = ("Unstable preview" if args.status == "unstable"
              else "Published release")
    channel = args.status
    date = args.date
    if not date:
        epoch = os.environ.get("SOURCE_DATE_EPOCH")
        when = (dt.datetime.fromtimestamp(int(epoch), dt.timezone.utc)
                if epoch else dt.datetime.now(dt.timezone.utc))
        date = when.strftime("%d %B %Y").lstrip("0")
    output = args.output or (MANUAL / (
        "raptor-studio-manual-unstable.pdf" if channel == "unstable"
        else "raptor-studio-manual.pdf"))
    if not output.is_absolute():
        # asciidoctor-pdf runs with cwd=manual/ so its include paths resolve;
        # a relative --output is relative to the repository, not that cwd.
        output = (REPO / output).resolve()

    print(f"RAPTOR Studio manual {version} ({status}), {date}")
    if args.check:
        print(f"book: {BOOK.relative_to(REPO)}")
        print(f"theme: {THEME.relative_to(REPO)}")
        print(f"fonts: {len(list(FONTSDIR.glob('*.ttf')))} files")
        print(f"output would be: {output.relative_to(REPO)}")
        return 0

    warnings: list[str] = []
    _write_generated(warnings)
    if warnings:
        for warning in warnings:
            print(f"warning: {warning}", file=sys.stderr)
        if args.strict:
            return 1

    output.parent.mkdir(parents=True, exist_ok=True)
    attrs = {
        "manual-version": version,
        "manual-status": status,
        "manual-channel": channel,
        "manual-date": date,
        "manual-revision": _git_revision(),
        "manual-source-url": REPO_URL,
        "manual-site-url": "https://openpowershift.github.io/RaptorStudio/",
        "manual-unstable-url": (
            "https://openpowershift.github.io/RaptorStudio/manual/"
            "raptor-studio-manual-unstable.pdf"),
        "manual-latest-url": (
            "https://github.com/OpenPowerShift/RaptorStudio/releases/latest/"
            "download/raptor-studio-manual.pdf"),
        "manual-issues-url": f"{REPO_URL}/issues",
        "imagesdir": str(GENERATED / "images"),
        "pdf-theme": str(THEME),
        "pdf-themesdir": str(THEMESDIR),
        "pdf-fontsdir": str(FONTSDIR),
    }
    _run_asciidoctor(output, attrs, args.asciidoctor_pdf, strict=args.strict)
    if not output.is_file() or output.stat().st_size < 50_000:
        print(f"PDF was not produced or is implausibly small: {output}",
              file=sys.stderr)
        return 1
    try:
        shown = output.resolve().relative_to(REPO)
    except ValueError:
        shown = output
    print(f"wrote {shown} "
          f"({output.stat().st_size / 1024 / 1024:.1f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
