#!/usr/bin/env python3
"""Build the Antora content tree for the RAPTOR Studio documentation site.

The repository keeps one canonical copy of every document:

* ``new_docs/chapters/*.adoc`` for the User Guide
* ``docs/*.adoc`` and ``docs/engine-design/*.adoc`` for the reference pages
* ``docs/*.md`` and ``docs/design/*.md`` for the hand-written guides

Antora needs a stricter layout than those directories use (one component,
several modules, one page per file, resource-ID links).  This script maps
the canonical files into that layout under ``docs-site/content`` without
copying the prose by hand.  It is deterministic: run it again and the
output is byte-identical.  ``check_content.py`` verifies that every source
document is mapped exactly once and that every generated xref, image and
model link resolves.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "docs-site"
CONTENT = SITE / "content"
MODULES = CONTENT / "modules"
NEW_DOCS = ROOT / "new_docs"
DOCS = ROOT / "docs"
BUILD = SITE / "build"

COMPONENT = "raptor-studio"

# ---------------------------------------------------------------------------
# The map: canonical source -> Antora module/page
# ---------------------------------------------------------------------------

CHAPTER_MODULES: dict[str, list[str]] = {
    "user-guide-start": [
        "ch00-welcome",
        "ch01-first-model",
    ],
    "user-guide-modelling": [
        "ch02-redundancy",
        "ch-dependency",
        "ch03-voting",
        "ch-gauge-network",
        "ch04-distributions",
        "ch06-many-trials",
        "ch-exact",
        "ch05-repair",
        "ch-transients",
    ],
    "user-guide-operations": [
        "ch07-sparing",
        "ch-crews",
        "ch08-standby",
        "ch09-preventive",
        "ch10-hierarchy",
        "ch11-capacity",
        "ch12-cost",
        "ch-capstone-windfarm",
    ],
    "user-guide-analysis": [
        "ch13-weaklink",
        "ch-drivers",
        "ch-testing-fixes",
        "ch-advisor",
        "ch-debugger",
        "ch-capstone-hospital",
        "ch-events",
        "ch-phasing",
        "ch-capstone-flight",
        "ch-cli",
        "ch-model-management",
        "ch16-mcp",
        "ch-capstone-solar",
    ],
    "user-guide-appendices": [
        "appendix-glossary",
        "appendix-hand-checks",
        "appendix-iec61078",
        "appendix-developer-options",
    ],
}

#: Chapter file name -> Antora page, for links written against the source tree.
CHAPTER_PAGES = {
    f"{stem}.adoc": (module, f"{stem}.adoc")
    for module, stems in CHAPTER_MODULES.items()
    for stem in stems
}

#: The Reference Manual's chapters: Antora module -> file stems, in reading
#: order.  ``reference-window`` holds the pages of ``docs/reference/window``.
REFERENCE_MODULES: dict[str, list[str]] = {
    "reference-commands": [
        "file",
        "model",
        "arrange",
        "data",
        "analyse",
        "simulate",
        "debug",
        "results",
        "view",
        "help-tab",
        "canvas-menus",
    ],
    "reference-window": [
        "main-window",
        "model-explorer",
        "inspector",
        "part-library",
        "data-tables",
        "run-panel",
        "results",
        "advisor-and-tags",
        "debug-panels",
    ],
    "reference-dialogs": [
        "settings",
        "distributions-and-data",
        "pools-and-phases",
        "files-and-versions",
        "export-and-print",
        "studies",
        "precision-sweep-compare",
        "debugger",
        "editing-and-finding",
    ],
    "reference-topics": [
        "building-diagrams",
        "hierarchies",
        "patterns",
        "running",
        "reading-results",
        "choosing-an-analysis",
        "stepping",
        "files",
        "standards-and-fidelity",
    ],
    "reference-cli": [
        "conventions",
        "running",
        "checking",
        "studies",
        "editing",
        "files-and-output",
        "debugging",
        "setup",
    ],
}


def reference_source(module: str, stem: str) -> str:
    """Repository path of a Reference Manual chapter."""
    return f"docs/reference/{module.removeprefix('reference-')}/{stem}.adoc"


#: AsciiDoc pages that are already written as standalone documents.
ADOC_PAGES: list[tuple[str, str, str]] = [
    ("docs/help.adoc", "reference", "help.adoc"),
    ("docs/dialogs.adoc", "reference", "dialogs.adoc"),
    ("docs/panels.adoc", "reference", "panels.adoc"),
    ("docs/manual.adoc", "reference", "manual.adoc"),
    ("docs/command-index.adoc", "reference", "command-index.adoc"),
    *((reference_source(module, stem), module, f"{stem}.adoc")
      for module, stems in REFERENCE_MODULES.items() for stem in stems),
    ("docs/ui-reference.adoc", "reference", "ui-reference.adoc"),
    ("docs/advisor.adoc", "reference", "advisor.adoc"),
    ("docs/formulas.adoc", "formulas", "formulas.adoc"),
    ("docs/engine-design/README.adoc", "engine", "index.adoc"),
    ("docs/engine-design/block-lifecycle.adoc", "engine", "block-lifecycle.adoc"),
    ("docs/engine-design/decisions.adoc", "engine", "decisions.adoc"),
    ("docs/engine-design/dependency-backflow.adoc", "engine", "dependency-backflow.adoc"),
    ("docs/engine-design/events-and-phases.adoc", "engine", "events-and-phases.adoc"),
    ("docs/engine-design/fev-mode.adoc", "engine", "fev-mode.adoc"),
    ("docs/engine-design/hierarchy-status.adoc", "engine", "hierarchy-status.adoc"),
    ("docs/engine-design/kickoff-and-runs.adoc", "engine", "kickoff-and-runs.adoc"),
    ("docs/engine-design/method-map.adoc", "engine", "method-map.adoc"),
    ("docs/engine-design/module-map.adoc", "engine", "module-map.adoc"),
    ("docs/engine-design/node-status-and-cold-standby.adoc", "engine", "node-status-and-cold-standby.adoc"),
    ("docs/engine-design/pools-spares-resources.adoc", "engine", "pools-spares-resources.adoc"),
    ("docs/engine-design/scheduler-and-ordering.adoc", "engine", "scheduler-and-ordering.adoc"),
    ("docs/engine-design/state-coverage.adoc", "engine", "state-coverage.adoc"),
    ("docs/engine-design/state-machine.adoc", "engine", "state-machine.adoc"),
]

#: Markdown pages converted to AsciiDoc by pandoc.
MD_PAGES: list[tuple[str, str, str]] = [
    ("docs/ACCESSIBILITY.md", "reference", "accessibility.adoc"),
    ("docs/DRIVERS.md", "reference", "drivers.adoc"),
    ("docs/SINCE_RAPTOR7.md", "reference", "since-raptor-7.adoc"),
    ("docs/KEYBOARD_SHORTCUTS.md", "reference", "keyboard-shortcuts.adoc"),
    ("docs/LOCALISATION.md", "reference", "localisation.adoc"),
    ("docs/PROJECT_HEALTH.md", "reference", "project-health.adoc"),
    ("docs/SPREADSHEET_IMPORT.md", "reference", "spreadsheet-import.adoc"),
    ("docs/TAGS.md", "reference", "tags.adoc"),
    ("docs/UNDO_HISTORY.md", "reference", "undo-history.adoc"),
    ("docs/VERSION_HISTORY.md", "reference", "version-history.adoc"),
    ("docs/MCP.md", "mcp", "mcp-guide.adoc"),
    ("docs/MCP-reference.md", "mcp", "mcp-reference.adoc"),
    ("docs/RBDS_FORMAT.md", "formats", "rbds-format.adoc"),
    ("docs/RBDZ_FORMAT.md", "formats", "rbdz-format.adoc"),
    ("docs/AWB_FORMAT.md", "formats", "awb-format.adoc"),
    ("docs/AWB_VALIDATION.md", "formats", "awb-validation.adoc"),
    ("docs/ANALYTICAL.md", "analytical", "analytical.adoc"),
    ("docs/IEC61078.md", "analytical", "iec61078.adoc"),
    ("docs/design/analytic-solver.md", "analytical", "design-analytic-solver.adoc"),
    ("docs/design/canvas-scale-grid-annotations.md", "development", "design-canvas.adoc"),
    ("docs/design/ui-guidelines.md", "development", "ui-guidelines.adoc"),
    ("docs/FEATURE_DECISIONS.md", "development", "feature-decisions.adoc"),
    ("docs/ROADMAP.md", "development", "roadmap.adoc"),
    ("CONTRIBUTING.md", "development", "contributing.adoc"),
    ("RELEASING.md", "development", "releasing.adoc"),
    ("SECURITY.md", "development", "security.adoc"),
    ("THIRD_PARTY_NOTICES.md", "development", "third-party-notices.adoc"),
]

#: Source files deliberately not published as pages, with the reason.
EXCLUDED: dict[str, str] = {
    "README.md": "the documentation home page is the site overview",
    "NOTICE.md": "licensing notice; linked from the footer and LICENSE",
    "LICENSE": "licence text; linked from the footer",
    "new_docs/book.adoc": "master chapter list; not a published page",
    "new_docs/README.md": "developer notes for the docs sources and Antora build",
    "docs/manual-reference.adoc": "partial included by the reference manual",
}

MODULE_TITLES = {
    "ROOT": "RAPTOR Studio",
    "user-guide-start": "User Guide: Getting started",
    "user-guide-modelling": "User Guide: Modelling",
    "user-guide-operations": "User Guide: Operations and systems",
    "user-guide-analysis": "User Guide: Analysis and insight",
    "user-guide-appendices": "User Guide: Appendices",
    "reference": "Reference",
    "reference-commands": "Reference: Commands",
    "reference-window": "Reference: Window and panels",
    "reference-dialogs": "Reference: Dialogs",
    "reference-topics": "Reference: How it works",
    "reference-cli": "Reference: Command line",
    "formulas": "Formulas",
    "mcp": "MCP server",
    "formats": "File formats",
    "analytical": "Analytical solver",
    "engine": "Engine design",
    "development": "Development",
}

MODULE_INTROS = {
    "user-guide-start": (
        "Install the application, meet the window, and build your first "
        "reliability block diagram. These two chapters are the shortest "
        "path from an empty canvas to a number you can defend."
    ),
    "user-guide-modelling": (
        "Add the modelling ideas that make a diagram behave like the real "
        "system: redundancy, dependency, voting, hierarchies, life laws, "
        "trial counts, exact checks, repair and warm-up transients."
    ),
    "user-guide-operations": (
        "Run a system the way an organisation runs it: spares, crews and "
        "logistics delays, cold standby, preventive maintenance, rates and "
        "bulk edits on a big model, flow and energy, cost, and an O&M "
        "contract for the wind farm."
    ),
    "user-guide-analysis": (
        "Turn results into decisions: rank weak links, attribute downtime, "
        "test fixes before you pay, check a model with the Advisor and the "
        "debugger, model demands and mission phases, automate and version "
        "a study, and work with an AI assistant; capstones on a hospital's "
        "theatres, an airliner and a desert solar plant."
    ),
    "user-guide-appendices": (
        "The glossary, the hand-check formulas, the IEC 61078 position "
        "statement and the developer options for checking the engine."
    ),
    "reference": (
        "Where to look something up: how to use the reference, the index of "
        "every command, the lists of dialogs and panels, the Advisor rules, "
        "keyboard shortcuts, accessibility, localisation, tags, history and "
        "project health."
    ),
    "reference-commands": (
        "One entry for every command in the window, with a chapter for each "
        "ribbon tab: where it is, when it is available, what it does, how to "
        "undo it, and the terminal command that does the same."
    ),
    "reference-window": (
        "The main window and each of its panels: what it shows, what every "
        "control does, and what an empty panel means."
    ),
    "reference-dialogs": (
        "Every dialog, field by field, with its buttons, its checks and what "
        "happens when you accept or cancel."
    ),
    "reference-topics": (
        "How the parts work together: building a diagram, hierarchies, "
        "seeds and cores, reading results, choosing an analysis, stepping, "
        "files, and where RAPTOR Studio follows standards and Raptor 7."
    ),
    "reference-cli": (
        "One entry for every raptor command: what it is for, its options, "
        "worked examples and the matching command in the window."
    ),
    "formulas": (
        "Every metric the engine reports, the importance measures and the "
        "distribution table, as equations on one page."
    ),
    "mcp": (
        "The Model Context Protocol server: install, connect a client, "
        "learn the concepts, follow task recipes, and look up every tool."
    ),
    "formats": (
        "The model file, the archive and the Availability Workbench "
        "interchange, with their validation rules and worked examples."
    ),
    "analytical": (
        "The exact static solver: what it can answer, what it refuses, how "
        "to call it, and where RAPTOR Studio stands against IEC 61078."
    ),
    "engine": (
        "One page per group of engine procedures, naming the Raptor 7 "
        "procedure each part reproduces and the evidence that it matches."
    ),
    "development": (
        "Contributor and maintainer material: test tiers, release process, "
        "security policy, third-party notices and design notes."
    ),
}

#: Module index pages list their module's pages in this order.
MODULE_PAGE_ORDER = {
    **{module: [f"{stem}.adoc" for stem in stems]
       for module, stems in REFERENCE_MODULES.items()},
    "reference": [
        "manual.adoc",
        "command-index.adoc",
        "help.adoc",
        "dialogs.adoc",
        "panels.adoc",
        "ui-reference.adoc",
        "advisor.adoc",
        "keyboard-shortcuts.adoc",
        "accessibility.adoc",
        "localisation.adoc",
        "tags.adoc",
        "undo-history.adoc",
        "version-history.adoc",
        "project-health.adoc",
        "spreadsheet-import.adoc",
        "drivers.adoc",
        "since-raptor-7.adoc",
    ],
    "mcp": ["mcp-guide.adoc", "mcp-reference.adoc"],
    "formats": [
        "rbds-format.adoc",
        "rbdz-format.adoc",
        "awb-format.adoc",
        "awb-validation.adoc",
    ],
    "analytical": [
        "analytical.adoc",
        "iec61078.adoc",
        "design-analytic-solver.adoc",
    ],
    "development": [
        "contributing.adoc",
        "releasing.adoc",
        "security.adoc",
        "third-party-notices.adoc",
        "feature-decisions.adoc",
        "roadmap.adoc",
        "design-canvas.adoc",
    ],
}

#: Repository-relative document paths used by Markdown links.
DOC_PATH_MAP: dict[str, tuple[str, str]] = {
    **CHAPTER_PAGES,
    "RBDS_FORMAT.md": ("formats", "rbds-format.adoc"),
    "RBDZ_FORMAT.md": ("formats", "rbdz-format.adoc"),
    "AWB_FORMAT.md": ("formats", "awb-format.adoc"),
    "AWB_VALIDATION.md": ("formats", "awb-validation.adoc"),
    "MCP.md": ("mcp", "mcp-guide.adoc"),
    "MCP-reference.md": ("mcp", "mcp-reference.adoc"),
    "ANALYTICAL.md": ("analytical", "analytical.adoc"),
    "IEC61078.md": ("analytical", "iec61078.adoc"),
    "KEYBOARD_SHORTCUTS.md": ("reference", "keyboard-shortcuts.adoc"),
    "ACCESSIBILITY.md": ("reference", "accessibility.adoc"),
    "LOCALISATION.md": ("reference", "localisation.adoc"),
    "TAGS.md": ("reference", "tags.adoc"),
    "UNDO_HISTORY.md": ("reference", "undo-history.adoc"),
    "VERSION_HISTORY.md": ("reference", "version-history.adoc"),
    "PROJECT_HEALTH.md": ("reference", "project-health.adoc"),
    "SPREADSHEET_IMPORT.md": ("reference", "spreadsheet-import.adoc"),
    "DRIVERS.md": ("reference", "drivers.adoc"),
    "SINCE_RAPTOR7.md": ("reference", "since-raptor-7.adoc"),
    "FEATURE_DECISIONS.md": ("development", "feature-decisions.adoc"),
    "ROADMAP.md": ("development", "roadmap.adoc"),
    "CONTRIBUTING.md": ("development", "contributing.adoc"),
    "RELEASING.md": ("development", "releasing.adoc"),
    "SECURITY.md": ("development", "security.adoc"),
    "THIRD_PARTY_NOTICES.md": ("development", "third-party-notices.adoc"),
    "docs/engine-design/README.adoc": ("engine", "index.adoc"),
}

@dataclass
class Page:
    module: str
    name: str
    title: str
    src: Path
    text: str
    anchors: dict[str, str | None] = field(default_factory=dict)
    kind: str = "adoc"

    @property
    def rid(self) -> str:
        return f"{self.module}:{self.name}"

    @property
    def src_rel(self) -> str:
        return str(self.src.relative_to(ROOT))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def fail(message: str) -> None:
    print(f"build_content.py: {message}", file=sys.stderr)
    raise SystemExit(1)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def title_of_adoc(text: str, default: str) -> str:
    for line in text.splitlines():
        m = re.match(r"^=\s+(.+)$", line)
        if m:
            return m.group(1).strip()
    return default


def split_chapter(path: Path) -> tuple[str, str, str]:
    """Return (anchor, title, body) for a tutorial chapter.

    Chapters start with ``[[anchor]]`` then ``== Title``; Antora wants a
    level-0 title.  The body keeps every other line untouched.
    """
    anchor = ""
    title = ""
    body: list[str] = []
    for line in read(path).splitlines(keepends=True):
        stripped = line.strip()
        if not anchor:
            m = re.fullmatch(r"\[\[([\w.\-]+)\]\]", stripped)
            if m:
                anchor = m.group(1)
                continue
        if not title:
            m = re.match(r"^==\s+(.+)$", stripped)
            if m:
                title = m.group(1).strip()
                continue
        body.append(line)
    if not title:
        fail(f"{path}: no '== Title' heading")
    return anchor, title, "".join(body)


def strip_embedded_toc(text: str) -> str:
    out: list[str] = []
    for line in text.splitlines(keepends=True):
        if re.match(r"^:toc:", line):
            continue
        if line.strip() == "toc::[]":
            continue
        out.append(line)
    return "".join(out)


def safe_anchor(anchor: str) -> str:
    """Asciidoctor IDs must start with a letter or underscore."""
    return anchor if re.match(r"^[A-Za-z_]", anchor) else f"_{anchor}"


def slugify(text: str) -> str:
    """GitHub-style heading slug used by the hand-written Markdown docs."""
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"[*_~]", "", text)
    text = text.strip().lower()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    return text or "section"


def markdown_headings(text: str) -> list[tuple[int, str, str]]:
    """Return (level, title, anchor) for every Markdown heading."""
    headings: list[tuple[int, str, str]] = []
    pending_anchor: str | None = None
    in_fence = False
    fence = ""
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            marker = stripped[:3]
            if not in_fence:
                in_fence, fence = True, marker
            elif marker == fence:
                in_fence = False
            continue
        if in_fence:
            continue
        m = re.match(r'^\s*<a\s+id="([^"]+)"\s*></a>\s*$', line)
        if m:
            pending_anchor = m.group(1)
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if not m:
            continue
        level = len(m.group(1))
        title = m.group(2).strip()
        anchor = safe_anchor(pending_anchor or slugify(title))
        pending_anchor = None
        headings.append((level, title, anchor))
    return headings


def pandoc_markdown_to_asciidoc(path: Path) -> str:
    try:
        proc = subprocess.run(
            ["pandoc", "-f", "gfm", "-t", "asciidoc", "--wrap=none", str(path)],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        fail("pandoc is required to convert the Markdown guides; install pandoc")
    except subprocess.CalledProcessError as exc:
        fail(f"pandoc failed for {path}: {exc.stderr.strip()}")
    return proc.stdout


def convert_markdown(path: Path) -> tuple[str, str, dict[str, str | None]]:
    """Convert a Markdown guide to an Antora AsciiDoc page."""
    original = read(path)
    headings = markdown_headings(original)
    if not headings:
        fail(f"{path}: no Markdown heading found")
    title = headings[0][1]
    anchors: dict[str, str | None] = {headings[0][2]: None}
    for _, _, anchor in headings[1:]:
        anchors.setdefault(anchor, anchor)

    text = pandoc_markdown_to_asciidoc(path)
    lines = text.splitlines(keepends=True)
    # Pandoc adds an anchor for the document title; the mapping above is
    # authoritative, so drop those and insert ours in heading order.
    lines = [ln for ln in lines if not re.fullmatch(r"\[\[[^\]]+\]\]\s*\n?", ln)]

    heading_positions = [i for i, ln in enumerate(lines) if re.match(r"^=+\s+", ln)]
    if len(heading_positions) != len(headings):
        fail(
            f"{path}: pandoc produced {len(heading_positions)} headings for "
            f"{len(headings)} Markdown headings"
        )

    out: list[str] = []
    heading_index = 0
    previous_level = 1
    for line in lines:
        m = re.match(r"^=+\s+(.*)$", line)
        if m:
            level, _, anchor = headings[heading_index]
            heading_index += 1
            # Markdown permits skipped levels (a '###' directly under '#');
            # AsciiDoc does not.  Keep the outline sensible by never moving
            # more than one level deeper than the previous heading.
            new_level = 1 if heading_index == 1 else min(level, previous_level + 1)
            new_level = max(new_level, 2 if heading_index > 1 else 1)
            previous_level = new_level
            out.append(f"[[{anchor}]]\n")
            out.append("=" * new_level + " " + m.group(1) + "\n")
            continue
        out.append(line)
    converted = "".join(out)
    converted = re.sub(r"\n{3,}", "\n\n", converted)
    return title, converted, anchors


# ---------------------------------------------------------------------------
# Page collection
# ---------------------------------------------------------------------------

def collect_pages() -> list[Page]:
    pages: list[Page] = []
    for module, stems in CHAPTER_MODULES.items():
        for stem in stems:
            src = NEW_DOCS / "chapters" / f"{stem}.adoc"
            anchor, title, body = split_chapter(src)
            # The source chapter uses '== Title' then '=== Section'.  Antora
            # wants a level-0 title, so promote every heading by one level.
            body = "".join(
                line[1:] if re.match(r"^={3,}[ \t]+\S", line) else line
                for line in body.splitlines(keepends=True)
            )
            # Keep any chapter document attributes directly under the title;
            # a blank line would turn them into paragraph text.
            text = f"[[{anchor}]]\n= {title}\n{body}"
            pages.append(Page(module, f"{stem}.adoc", title, src, text,
                              anchors={anchor: None}, kind="chapter"))

    for src_rel, module, name in ADOC_PAGES:
        src = ROOT / src_rel
        text = strip_embedded_toc(read(src))
        title = title_of_adoc(text, src.stem.replace("-", " ").title())
        if src_rel == "docs/engine-design/README.adoc":
            title = "Engine design"
        if src_rel == "docs/manual.adoc":
            text = text.replace(
                "include::manual-reference.adoc[]",
                "include::partial$manual-reference.adoc[]",
            )
        anchors: dict[str, str | None] = {}
        for line in text.splitlines():
            m = re.fullmatch(r"\[\[([\w.\-]+)\]\]", line.strip())
            if m:
                anchors.setdefault(m.group(1), m.group(1))
        pages.append(Page(module, name, title, src, text, anchors=anchors))

    for src_rel, module, name in MD_PAGES:
        src = ROOT / src_rel
        title, text, anchors = convert_markdown(src)
        pages.append(Page(module, name, title, src, text, anchors=anchors,
                          kind="markdown"))

    # Mermaid is a ~3 MB browser bundle; load it only on pages that use it.
    for page in pages:
        if "[mermaid]" not in page.text or ":page-mermaid:" in page.text:
            continue
        lines = page.text.splitlines(keepends=True)
        for i, line in enumerate(lines):
            if re.match(r"^=\s+", line):
                lines.insert(i + 1, ":page-mermaid: true\n")
                break
        page.text = "".join(lines)
    ensure_mathjax(pages)
    return pages


def page_uses_stem(text: str) -> bool:
    """True when the AsciiDoc page contains inline or block STEM markup."""
    return bool(re.search(r"stem:\[|^\[stem\]\s*$", text, re.MULTILINE))


def _has_header_attribute(text: str, attribute: str) -> bool:
    """True when *attribute* appears in the page header, not the body."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if re.match(r"^=\s+", line):
            for header_line in lines[index + 1:]:
                stripped = header_line.strip()
                if not stripped:
                    return False
                if stripped.startswith(attribute):
                    return True
            return False
    return False


def ensure_mathjax(pages: list[Page]) -> None:
    """Load the vendored MathJax on every page that contains STEM markup."""
    for page in pages:
        if (not page_uses_stem(page.text)
                or _has_header_attribute(page.text, ":page-mathjax:")):
            continue
        lines = page.text.splitlines(keepends=True)
        for i, line in enumerate(lines):
            if re.match(r"^=\s+", line):
                lines.insert(i + 1, ":page-mathjax: true\n")
                break
        else:
            lines.insert(0, ":page-mathjax: true\n")
        page.text = "".join(lines)


def build_anchor_map(pages: list[Page]) -> dict[str, tuple[Page, str | None, str]]:
    """anchor -> (page, fragment, title).  Page-top anchors have no fragment."""
    amap: dict[str, tuple[Page, str | None, str]] = {}
    for page in pages:
        for anchor, fragment in page.anchors.items():
            # Find the heading that follows the anchor, for link text.
            title = page.title
            lines = page.text.splitlines()
            for i, line in enumerate(lines):
                if line.strip() == f"[[{anchor}]]":
                    for nxt in lines[i + 1:i + 4]:
                        m = re.match(r"^=+\s+(.*)$", nxt)
                        if m:
                            title = m.group(1).strip()
                            break
                    break
            amap.setdefault(anchor, (page, fragment, title))
    return amap


# ---------------------------------------------------------------------------
# Reference rewriting
# ---------------------------------------------------------------------------

def page_ref(module: str, name: str, anchor: str | None = None) -> str:
    target = f"xref:{module}:{name}"
    if anchor:
        target += f"#{anchor}"
    return target


def rewrite_github_links(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        path, anchor, label = match.group(1), match.group(2), match.group(3)
        target = DOC_PATH_MAP.get(path) or DOC_PATH_MAP.get(Path(path).name)
        if target is None:
            return match.group(0)
        module, page = target
        return f"{page_ref(module, page, anchor.lstrip('#') if anchor else None)}[{label}]"

    text = re.sub(
        r"(?:link:)?https://github\.com/OpenPowerShift/RaptorStudio/blob/main/"
        r"([^\s\[\]]+?)(#[^\s\[\]]+)?\[([^\]]*)\]",
        repl,
        text,
        flags=re.IGNORECASE,
    )
    return text


def rewrite_internal_anchors(
    text: str, page: Page, amap: dict[str, tuple[Page, str | None, str]]
) -> str:
    def repl(match: re.Match[str]) -> str:
        anchor, label = match.group(1), match.group(2)
        target = amap.get(anchor)
        if target is None:
            return match.group(0)
        target_page, fragment, target_title = target
        if target_page is page:
            return match.group(0)
        text = label if label else target_title
        return f"{page_ref(target_page.module, target_page.name, fragment)}[{text}]"

    return re.sub(r"<<([A-Za-z0-9_.\-]+)(?:,([^>]*))?>>", repl, text)


def rewrite_markdown_links(
    text: str, page: Page, amap: dict[str, tuple[Page, str | None, str]]
) -> str:
    def doc_repl(match: re.Match[str]) -> str:
        path, anchor, label = match.group(1), match.group(2), match.group(3)
        target = DOC_PATH_MAP.get(Path(path).name)
        if target is None:
            return match.group(0)
        module, target_page = target
        if anchor:
            anchor_name = safe_anchor(anchor.lstrip("#"))
            resolved = amap.get(anchor_name)
            if resolved is not None:
                module, target_page = resolved[0].module, resolved[0].name
                return f"{page_ref(module, target_page, resolved[1])}[{label}]"
            return f"{page_ref(module, target_page, anchor_name)}[{label}]"
        return f"{page_ref(module, target_page)}[{label}]"

    text = re.sub(
        r"(?:link|xref):([A-Za-z0-9_./\-]+\.(?:md|adoc))"
        r"(#[A-Za-z0-9_.\-]+)?\[([^\]]*)\]",
        doc_repl,
        text,
    )

    def hash_repl(match: re.Match[str]) -> str:
        anchor, label = safe_anchor(match.group(1)), match.group(2)
        if anchor in page.anchors:
            return f"<<{anchor},{label}>>" if label else f"<<{anchor}>>"
        target = amap.get(anchor)
        if target is not None:
            return f"{page_ref(target[0].module, target[0].name, anchor)}[{label or target[2]}]"
        return match.group(0)

    text = re.sub(r"link:#([A-Za-z0-9_.\-]+)\[([^\]]*)\]", hash_repl, text)
    return text


def rewrite_images(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        target = match.group(1)
        attrs = match.group(2)
        if target.startswith(("http://", "https://", "media:")):
            return match.group(0)
        return f"image::media:{target}[{attrs}]"

    return re.sub(r"image::([^\[\s]+)\[([^\]]*)\]", repl, text)


def rewrite_models(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        name = match.group(1)
        stem = re.sub(r"\.(rbds|rbd)$", "", name)
        return f"xref:media:attachment$models/{stem}.rbds[Download {stem}.rbds]"

    return re.sub(r"opsmodel:([A-Za-z0-9_.\-]+)(?:\.(?:rbds|rbd))?\[\]", repl, text)


def rewrite_page(text: str, page: Page, amap: dict[str, tuple[Page, str | None, str]]) -> str:
    text = rewrite_github_links(text)
    text = rewrite_internal_anchors(text, page, amap)
    text = rewrite_markdown_links(text, page, amap)
    text = rewrite_images(text)
    text = rewrite_models(text)
    # A manual-reference include is a partial, not a page.
    text = text.replace("include::manual-reference.adoc[]", "include::partial$manual-reference.adoc[]")
    # Resource-URI examples in the MCP chapter look like AsciiDoc attribute
    # references (`{name}`, `{run_id}`, ...).  Escape the braces so they are
    # published literally instead of producing missing-attribute warnings.
    for attr in ("name", "model_id", "run_id", "section", "chapter",
                 "expression", "time", "run"):
        text = text.replace("{" + attr + "}", "\\{" + attr + "}")
    return text


# ---------------------------------------------------------------------------
# Module index pages and navigation
# ---------------------------------------------------------------------------

def write_module_index(module: str, pages: list[Page]) -> None:
    if module in ("ROOT", "engine", "formulas"):
        return
    module_pages = [p for p in pages if p.module == module]
    if not module_pages:
        return
    order = MODULE_PAGE_ORDER.get(module)
    if order:
        by_name = {p.name: p for p in module_pages}
        module_pages = [by_name[n] for n in order if n in by_name]
    title = MODULE_TITLES.get(module, module.replace("-", " ").title())
    intro = MODULE_INTROS.get(module, "")
    lines = [f"= {title}", "", intro, ""]
    for p in module_pages:
        lines.append(f"* xref:{p.name}[{p.title}]")
    if module == "formats":
        lines.append("")
        lines.append("* xref:media:attachment$rbds.schema.json[Download the `.rbds` JSON Schema]")
    lines.append("")
    path = MODULES / module / "pages" / "index.adoc"
    path.write_text("\n".join(lines), encoding="utf-8")


#: Models whose chapter does not use an `opsmodel::` macro.  The map is
#: explicit because a bare mention in another chapter is not the place to
#: send a reader who wants to learn the model.
EXPLICIT_MODEL_CHAPTERS = {
    "CarCare0": "ch09-preventive.adoc",
}


def write_models_page(pages: list[Page]) -> None:
    """A single download index for every tutorial model.

    Chapters link the model they use; this page also reaches the larger
    start-page examples (HospitalPower, AirlinerMission) that no single
    chapter owns.  The chapter column is derived from the `opsmodel::`
    macros in the canonical chapter text, so it cannot drift by hand.
    """
    chapter_by_model: dict[str, Page] = {}
    for page in pages:
        if page.kind != "chapter":
            continue
        for name in re.findall(r"opsmodel:([A-Za-z0-9_.\-]+)", page.text):
            stem = re.sub(r"\.(rbds|rbd)$", "", name)
            chapter_by_model.setdefault(stem, page)
    for stem, page_name in EXPLICIT_MODEL_CHAPTERS.items():
        for page in pages:
            if page.name == page_name:
                chapter_by_model[stem] = page
                break

    models = sorted(
        path for path in (NEW_DOCS / "models").iterdir()
        if path.is_file() and path.suffix in (".rbds", ".rbd")
    )
    lines = [
        "= Example models",
        "",
        "[.web-only]",
        "Every tutorial model is a `.rbds` file. Download one and open it in",
        "RAPTOR Studio with **File → Open**; the User Guide chapter that",
        "uses it explains what it shows. The larger start-page examples",
        "HospitalPower and AirlinerMission do not have a chapter; open them",
        "from the application's File page.",
        "",
        "[.app-only]",
        "Every tutorial model is a `.rbds` file. Select one to open it in",
        "RAPTOR Studio; the User Guide chapter that uses it explains what it",
        "shows. The larger start-page examples HospitalPower and",
        "AirlinerMission do not have a chapter; open them from the",
        "application's File page.",
        "",
        "[cols=\"2,2,4\",options=\"header\",role=\"models-table\"]",
        "|===",
        "| Model | File | Learn more",
        "",
    ]
    for path in models:
        chapter = chapter_by_model.get(path.stem)
        learn = (
            f"xref:{chapter.module}:{chapter.name}[Read the chapter]"
            if chapter is not None
            else "—"
        )
        lines.append(
            f"| `{path.stem}` | xref:media:attachment$models/{path.name}[Download {path.name}] | {learn}"
        )
    lines += ["|===", ""]
    dst = MODULES / "ROOT" / "pages" / "models.adoc"
    dst.write_text("\n".join(lines), encoding="utf-8")


def write_nav() -> None:
    nav = read(SITE / "content-src" / "nav.adoc")
    (MODULES / "ROOT" / "nav.adoc").write_text(nav, encoding="utf-8")


# ---------------------------------------------------------------------------
# Assets and vendor files
# ---------------------------------------------------------------------------

def copy_assets() -> None:
    media = MODULES / "media"
    images = media / "images"
    attachments = media / "attachments"
    images.mkdir(parents=True, exist_ok=True)
    attachments.mkdir(parents=True, exist_ok=True)
    for src in sorted((NEW_DOCS / "images").iterdir()):
        if src.is_file():
            shutil.copy2(src, images / src.name)
    (attachments / "models").mkdir(parents=True, exist_ok=True)
    for src in sorted((NEW_DOCS / "models").iterdir()):
        if src.is_file() and src.suffix in (".rbds", ".rbd"):
            shutil.copy2(src, attachments / "models" / src.name)
    # The README's animated GIFs are not used by a documentation page;
    # copying them would add several megabytes to every published site.
    schema = DOCS / "rbds.schema.json"
    if schema.is_file():
        shutil.copy2(schema, attachments / "rbds.schema.json")


def copy_partials() -> None:
    src = DOCS / "manual-reference.adoc"
    dst = MODULES / "reference" / "partials" / "manual-reference.adoc"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def copy_vendor() -> None:
    """Copy the locally installed Mermaid and MathJax into the UI bundle."""
    vendor = SITE / "supplemental-ui" / "js" / "vendor"
    vendor.mkdir(parents=True, exist_ok=True)
    mermaid = SITE / "node_modules" / "mermaid" / "dist" / "mermaid.min.js"
    if not mermaid.is_file():
        fail("mermaid is not installed; run `npm install` in docs-site")
    shutil.copy2(mermaid, vendor / "mermaid.min.js")

    mathjax_src = DOCS / "js" / "mathjax"
    mathjax_dst = SITE / "supplemental-ui" / "js" / "mathjax"
    if mathjax_dst.exists():
        shutil.rmtree(mathjax_dst)
    shutil.copytree(mathjax_src, mathjax_dst)
    config_src = DOCS / "js" / "mathjax-config.js"
    if config_src.is_file():
        shutil.copy2(config_src, SITE / "supplemental-ui" / "js" / "mathjax-config.js")


# ---------------------------------------------------------------------------
# Coverage manifest
# ---------------------------------------------------------------------------

def source_documents() -> list[Path]:
    files: list[Path] = []
    for base in (DOCS, NEW_DOCS / "chapters"):
        if base == NEW_DOCS / "chapters":
            files.extend(sorted(base.glob("*.adoc")))
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file() and path.suffix in (".adoc", ".md"):
                files.append(path)
    for name in (
        "README.md", "CONTRIBUTING.md", "RELEASING.md", "SECURITY.md",
        "THIRD_PARTY_NOTICES.md", "NOTICE.md", "LICENSE",
    ):
        path = ROOT / name
        if path.is_file():
            files.append(path)
    for path in (NEW_DOCS / "book.adoc", NEW_DOCS / "README.md"):
        if path.is_file():
            files.append(path)
    return files


def write_manifest(pages: list[Page]) -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    mapped = {p.src_rel for p in pages}
    excluded = {str((ROOT / name).relative_to(ROOT)) for name in EXCLUDED}
    manifest_pages = [
        {
            "module": p.module,
            "page": p.name,
            "title": p.title,
            "src": p.src_rel,
            "kind": p.kind,
        }
        for p in pages
    ]
    known = {(p.module, p.name) for p in pages}
    for path in sorted((MODULES).glob("*/pages/*.adoc")):
        module = path.parent.parent.name
        name = path.name
        if (module, name) in known:
            continue
        title = path.stem.replace("-", " ").title()
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("= "):
                title = line[2:].strip()
                break
        manifest_pages.append({
            "module": module,
            "page": name,
            "title": title,
            "src": f"generated:{module}/{name}",
            "kind": "generated",
        })
    manifest = {
        "component": COMPONENT,
        "pages": manifest_pages,
        "excluded": [
            {"src": src, "reason": reason} for src, reason in sorted(EXCLUDED.items())
        ],
        "sources": sorted(str(p.relative_to(ROOT)) for p in source_documents()),
        "mapped_sources": sorted(mapped),
        "excluded_sources": sorted(excluded),
    }
    (BUILD / "content-manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    if CONTENT.exists():
        shutil.rmtree(CONTENT)
    MODULES.mkdir(parents=True)

    pages = collect_pages()
    amap = build_anchor_map(pages)

    # antora.yml
    antora = f"""\
name: {COMPONENT}
title: RAPTOR Studio
version: ~
nav:
  - modules/ROOT/nav.adoc
asciidoc:
  attributes:
    attribute-missing: skip
    experimental: ''
    icons: font
    kbd-role: kbd
    page-pagination: ''
    source-highlighter: highlight.js
    toclevels: 3
"""
    (CONTENT / "antora.yml").write_text(antora, encoding="utf-8")

    # Static ROOT pages and navigation.
    for src in sorted((SITE / "content-src" / "ROOT").glob("*.adoc")):
        dst = MODULES / "ROOT" / "pages" / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    write_nav()
    write_models_page(pages)

    # Generated pages.
    for page in pages:
        dst = MODULES / page.module / "pages" / page.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        text = rewrite_page(page.text, page, amap)
        dst.write_text(text, encoding="utf-8")

    # Module landing pages.
    for module in MODULE_TITLES:
        write_module_index(module, pages)

    copy_assets()
    copy_partials()
    copy_vendor()
    write_manifest(pages)

    if not args.quiet:
        print(
            f"build_content.py: {len(pages)} pages across "
            f"{len({p.module for p in pages})} modules; "
            f"manifest in docs-site/build/content-manifest.json"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
