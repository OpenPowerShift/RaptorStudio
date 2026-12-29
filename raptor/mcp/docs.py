"""Tutorial-doc search and read-back for the ``search_docs``/``read_doc``
tools.

Search works on **paragraphs**, not single lines, and requires every term
of a multi-word query to appear (so ``"capacity analysis system capacity"``
matches a passage that discusses all of them).  ``read_doc`` returns the
full text of the RBDS format guide, the MCP guide chapter, or any tutorial
chapter, so a client that cannot read MCP resources can still read the
documentation as data.
"""
from __future__ import annotations

import re
from pathlib import Path

from raptor.bundled import data_root

REPO = data_root()
CHAPTERS = REPO / "new_docs" / "chapters"
RBDS_FORMAT = REPO / "docs" / "RBDS_FORMAT.md"
RBDS_SCHEMA = REPO / "docs" / "rbds.schema.json"
IEC61078_DOC = REPO / "docs" / "IEC61078.md"
ANALYTICAL_DOC = REPO / "docs" / "ANALYTICAL.md"
MCP_GUIDE = CHAPTERS / "ch16-mcp.adoc"
MCP_DOCS = REPO / "docs" / "MCP.md"
MCP_REFERENCE = REPO / "docs" / "MCP-reference.md"

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_TITLE_RE = re.compile(r"^==\s+(?P<title>.+)$")          # AsciiDoc chapters
_ANCHOR_RE = re.compile(r"^\[\[(?P<anchor>[^\]]+)\]\]\s*$")
_MD_TITLE_RE = re.compile(r"^#{1,6}\s+(?P<title>.+)$")   # Markdown reference docs


#: AsciiDoc blocks whose lines are kept as written, comment marks included
#: (listing, literal, passthrough, fenced code).
_VERBATIM_RE = re.compile(r"^(-{4,}|\.{4,}|\+{4,}|```.*)$")
_COMMENT_BLOCK_RE = re.compile(r"^/{4,}$")


def without_comments(text: str) -> str:
    """AsciiDoc *text* as a reader sees it: no `////` comment blocks and no
    `//` line comments. Both hold the authors' check notes, whose run ids and
    numbers come from other sessions. A `//` line inside a listing stays."""
    out: list[str] = []
    fence = ""             # the delimiter that ends the block we are in
    hidden = False         # that block is a comment
    for line in text.splitlines():
        mark = line.rstrip()
        if fence:
            closes = mark == fence
            if not hidden:
                out.append(line)
            if closes:
                fence, hidden = "", False
            continue
        if _COMMENT_BLOCK_RE.match(mark):
            fence, hidden = mark, True
            continue
        if _VERBATIM_RE.match(mark):
            fence = "```" if mark.startswith("```") else mark
        elif line.startswith("//") and not line.startswith("///"):
            continue
        out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def read_text(path: Path) -> str:
    """A documentation file as it is served: an AsciiDoc page without its
    comments, anything else unchanged."""
    text = path.read_text(encoding="utf-8", errors="replace")
    return without_comments(text) if path.suffix.lower() == ".adoc" else text


def _chapter_files() -> list[Path]:
    if not CHAPTERS.is_dir():
        return []
    return sorted(CHAPTERS.glob("*.adoc"))


#: Markdown reference docs that aren't tutorial chapters but carry
#: information an agent needs (the .rbds format guide's topology rules,
#: dependency semantics, etc.) -- included in `search_docs` so this isn't
#: findable only by already knowing to `read_doc` it by name.
def _reference_docs() -> list[Path]:
    return [p for p in (RBDS_FORMAT, IEC61078_DOC, ANALYTICAL_DOC) if p.is_file()]


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text)]


def _paragraphs(path: Path) -> list[dict[str, str]]:
    """Split a doc into paragraphs, tracking the nearest preceding
    heading as ``chapter`` and (AsciiDoc only) the nearest preceding
    ``[[anchor]]``. AsciiDoc chapters use ``== Title``; Markdown
    reference docs (``.md``) use ``#``..``######`` and carry no anchors."""
    try:
        lines = read_text(path).splitlines()
    except OSError:
        return []

    is_md = path.suffix.lower() == ".md"
    title_re = _MD_TITLE_RE if is_md else _TITLE_RE
    chapter = path.stem
    anchor = ""
    paras: list[dict[str, str]] = []
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            text = " ".join(s.strip() for s in buffer if s.strip())
            if text:
                paras.append({"chapter": chapter, "anchor": anchor, "text": text})
            buffer.clear()

    for line in lines:
        title = title_re.match(line)
        if title:
            flush()
            chapter = title.group("title").strip()
            continue
        if not is_md:
            anchor_match = _ANCHOR_RE.match(line)
            if anchor_match:
                flush()
                anchor = anchor_match.group("anchor")
                continue
        if not line.strip():
            flush()
            continue
        buffer.append(line)
    flush()
    return paras


def _term_pattern(term: str) -> re.Pattern[str]:
    """A query word where a word starts, so "spare" finds "spares". A word of
    one or two letters must be the whole word: the "a" of "SE of a difference"
    counted every letter a, and the longest passage won."""
    start = r"(?<![A-Za-z0-9])" + re.escape(term)
    return re.compile(start + r"(?![A-Za-z0-9])" if len(term) <= 2 else start)


def search_chapters(query: str, *, limit: int = 5) -> list[dict[str, str]]:
    """Return up to *limit* passages containing **all** terms of *query*.

    Searches both the tutorial chapters and the Markdown reference docs
    (currently ``docs/RBDS_FORMAT.md``) -- a topology/format rule that
    only exists in the reference doc must still turn up for a plain
    query, not only for a caller who already knows to `read_doc` it by
    name.  Each result is ``{chapter, file, anchor, text, score}``.
    Paragraphs that hold the query as a phrase come first, then by total term
    frequency, then doc order (tutorial chapters first, in chapter order,
    then reference docs).  AsciiDoc comments are not searched.
    """
    terms = _tokens(query)
    if not terms:
        return []

    patterns = [_term_pattern(t) for t in terms]
    phrase = " ".join(terms)
    scored: list[tuple[bool, int, int, dict[str, str]]] = []
    paths = _chapter_files() + _reference_docs()
    for order, path in enumerate(paths):
        rel = str(path.relative_to(REPO))
        for para in _paragraphs(path):
            low = para["text"].lower()
            counts = [len(p.findall(low)) for p in patterns]
            if all(counts):
                freq = sum(counts)
                whole = len(terms) > 1 and phrase in " ".join(_tokens(low))
                scored.append((not whole, -freq, order, {
                    "chapter": para["chapter"],
                    "file": rel,
                    "anchor": para["anchor"],
                    "text": para["text"][:600],
                    "score": str(freq),
                }))

    scored.sort(key=lambda item: item[:3])
    return [item[3] for item in scored[:limit]]


#: Friendly names for the docs ``read_doc`` can return.
_DOC_ALIASES: dict[str, Path] = {
    "rbds": RBDS_FORMAT,
    "rbds-format": RBDS_FORMAT,
    "rbds_format": RBDS_FORMAT,
    "format": RBDS_FORMAT,
    "rbds-schema": RBDS_SCHEMA,
    "schema": RBDS_SCHEMA,
    "iec61078": IEC61078_DOC,
    "analytical": ANALYTICAL_DOC,
    "formulas": REPO / "docs" / "formulas.adoc",
    "formula": REPO / "docs" / "formulas.adoc",
    "analytic": ANALYTICAL_DOC,
    "solver": ANALYTICAL_DOC,
    "iec-61078": IEC61078_DOC,
    "61078": IEC61078_DOC,
    "dependency": CHAPTERS / "ch-dependency.adoc",
    "dependencies": CHAPTERS / "ch-dependency.adoc",
    # the concept chapter; the big-model tools are in ch10-hierarchy.adoc
    "hierarchy": CHAPTERS / "ch-gauge-network.adoc",
    "hierarchies": CHAPTERS / "ch-gauge-network.adoc",
    "assembly": CHAPTERS / "ch-gauge-network.adoc",
    "assemblies": CHAPTERS / "ch-gauge-network.adoc",
    "part-library": CHAPTERS / "ch-gauge-network.adoc",
    # resources (crews, a crane), queues and logistics delays
    "crews": CHAPTERS / "ch-crews.adoc",
    "crew": CHAPTERS / "ch-crews.adoc",
    "resources": CHAPTERS / "ch-crews.adoc",
    "resource": CHAPTERS / "ch-crews.adoc",
    "crane": CHAPTERS / "ch-crews.adoc",
    "logistics": CHAPTERS / "ch-crews.adoc",
    "logistics-delay": CHAPTERS / "ch-crews.adoc",
    # "mcp" and "guide" mean the MCP server guide (setup, options, task
    # recipes): the User Guide chapter, `mcp-guide`, no longer has the setup
    "mcp": MCP_DOCS,
    "mcp-guide": MCP_GUIDE,
    "mcp_guide": MCP_GUIDE,
    "mcp-docs": MCP_DOCS,
    "mcp_docs": MCP_DOCS,
    "mcp-server-guide": MCP_DOCS,
    "mcp-reference": MCP_REFERENCE,
    "mcp_reference": MCP_REFERENCE,
    "guide": MCP_DOCS,
}


def read_doc(name: str) -> dict[str, str]:
    """Return ``{name, file, text}`` for a named documentation source.

    *name* may be ``rbds`` (the format guide), ``mcp-docs`` (the human
    setup guide; also ``mcp`` and ``guide``), ``mcp-reference`` (the
    generated tool catalogue), ``mcp-guide`` (the User Guide chapter on
    working with an assistant), a chapter stem such as
    ``ch11-capacity``, a chapter title fragment, or a repo-relative path
    under ``docs/``/``new_docs/``.
    """
    key = name.strip().lower()
    if key in _DOC_ALIASES:
        return _load(name, _DOC_ALIASES[key])

    # Exact chapter stem / filename. `name` is untrusted: an absolute or
    # `..` path must not escape the docs trees (read_doc could otherwise
    # read /proc/self/environ and the HTTP bearer token).
    roots = (CHAPTERS.resolve(), RBDS_FORMAT.parent.resolve(),
             (REPO / "docs").resolve(), (REPO / "new_docs").resolve())
    for candidate in (CHAPTERS / f"{name}.adoc", CHAPTERS / name,
                      RBDS_FORMAT.parent / name, REPO / name):
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if not resolved.is_file():
            continue
        if not any(resolved == root or root in resolved.parents
                   for root in roots):
            continue
        return _load(name, resolved)

    # Chapter title fragment.
    for path in _chapter_files():
        for para in _paragraphs(path):
            if key and key in para["chapter"].lower():
                return _load(name, path)

    raise FileNotFoundError(
        f"no documentation named {name!r}; try 'rbds', 'mcp-docs' (the "
        f"human guide), 'mcp-reference' (the generated tool catalogue), "
        f"'mcp-guide' (the tutorial chapter), a chapter like "
        f"'ch11-capacity', or a path under docs/ or new_docs/"
    )


def _load(name: str, path: Path) -> dict[str, str]:
    try:
        rel = str(path.relative_to(REPO))
    except ValueError:
        rel = str(path)
    return {
        "name": name,
        "file": rel,
        "text": read_text(path),
    }
