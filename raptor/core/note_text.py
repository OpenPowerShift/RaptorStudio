"""Line wrapping and a small Markdown subset for note annotations.

The canvas lays a note out with QTextDocument; SVG has no Qt. This module
is the Qt-free approximation: wrapping at a given box width and font size,
plus inline **bold**, *italic* and `code` runs for the SVG writer.
Unsupported Markdown is shown as plain text.

Wrapping works on the *visible* text and carries each run's style across
a line break, so a bold phrase never leaves literal ``**`` markers at the
start of the next line (#461). Widths come from a small per-character
table rather than one average factor: ``W`` and ``M`` are much wider than
``i`` and ``.``, and a flat estimate let long uppercase runs overflow the
box.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

#: Inline markers may not be followed by whitespace and may not close
#: before whitespace, as in CommonMark. That keeps arithmetic such as
#: ``2 * 3 * 4`` literal (#461).
_INLINE = re.compile(
    r"(\*\*(?=\S).+?(?<=\S)\*\*|\*(?=\S).+?(?<=\S)\*|`[^`]+`)")

#: Run shape: (visible text, bold, italic, code).
Run = tuple[str, bool, bool, bool]

#: Relative glyph widths, in em. A conservative default keeps a line from
#: overflowing when the SVG has no font metrics to measure with.
_NARROW = set("iljI.,:;!'|`()[]{}")
_WIDE = set("MW@%&")


def glyph_width(ch: str) -> float:
    """Approximate one character's advance as a share of the font size."""
    if ch.isspace():
        return 0.3
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 1.0
    if ch in _NARROW:
        return 0.3
    if ch in _WIDE:
        return 0.9
    if ch.isupper():
        return 0.66
    return 0.55


def text_width(text: str, font_size: float = 10.0) -> float:
    """Approximate the drawn width of *text* at *font_size* px."""
    return sum(glyph_width(ch) for ch in str(text)) * float(font_size)


def inline_runs(line: str) -> Iterable[Run]:
    """``(text, bold, italic, code)`` runs for a note line.

    Only the subset the canvas understands is recognised; unmatched
    markers stay in the text.
    """
    for part in _INLINE.split(line):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            yield part[2:-2], True, False, False
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            yield part[1:-1], False, True, False
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            yield part[1:-1], False, False, True
        else:
            yield part, False, False, False


def _paragraph_tokens(line: str) -> list[Run]:
    """Words and single spaces for one paragraph, keeping run styles."""
    tokens: list[Run] = []
    for text, bold, italic, code in inline_runs(line):
        for part in re.findall(r"\S+|\s+", text):
            if part.isspace():
                # Keep spaces plain: a marker around a trailing space
                # would not be legal Markdown when a line is re-emitted.
                if tokens and tokens[-1][0] != " ":
                    tokens.append((" ", False, False, False))
            else:
                tokens.append((part, bold, italic, code))
    return tokens


def _runs_width(runs: Iterable[Run], font_size: float) -> float:
    return sum(text_width(text, font_size) for text, *_ in runs)


def _merge(runs: list[Run]) -> list[Run]:
    """Join adjacent runs that share a style."""
    out: list[Run] = []
    for run in runs:
        if out and out[-1][1:] == run[1:]:
            out[-1] = (out[-1][0] + run[0], *run[1:])
        else:
            out.append(run)
    return out


def _trim(runs: list[Run]) -> list[Run]:
    """Drop a trailing plain space before a line is emitted."""
    out = list(runs)
    while out and out[-1][0] == " ":
        out.pop()
    if out and out[-1][0].endswith(" ") and not any(out[-1][1:]):
        out[-1] = (out[-1][0].rstrip(), *out[-1][1:])
        if not out[-1][0]:
            out.pop()
    return _merge(out)


def _split_word(word: str, width: float, font_size: float) -> list[str]:
    """Split a word too wide for one line, keeping every character."""
    chunks: list[str] = []
    current = ""
    for ch in word:
        if current and text_width(current + ch, font_size) > width:
            chunks.append(current)
            current = ch
        else:
            current += ch
    if current:
        chunks.append(current)
    return chunks or [word]


def _elide(text: str, width: float, font_size: float) -> list[Run]:
    """The tail of a clipped note, cut to *width* with an ellipsis."""
    text = " ".join(text.split())
    if not text:
        return []
    tail = "\u2026"
    while text and text_width(text + tail, font_size) > width:
        text = text[:-1]
    text = text.rstrip()
    return [(text + tail, False, False, False)] if text else [(tail, False, False, False)]


def _wrap_paragraph(line: str, width: float, font_size: float) -> list[list[Run]]:
    """Styled lines for one paragraph, wrapped to *width*."""
    line = re.sub(r"^#{1,6}\s+", "", line.strip())
    line = re.sub(r"^[-*+]\s+", "", line)
    if not line:
        return [[]]
    out: list[list[Run]] = []
    current: list[Run] = []
    pending_space = False
    for token in _paragraph_tokens(line):
        text, bold, italic, code = token
        if text == " ":
            pending_space = bool(current)
            continue
        space = [(" ", False, False, False)] if pending_space else []
        if current and _runs_width(current + space, font_size) + text_width(
                text, font_size) > width:
            out.append(_trim(current))
            current = []
            space = []
        if space:
            current.extend(space)
        if text_width(text, font_size) > width:
            if current:
                out.append(_trim(current))
                current = []
            chunks = _split_word(text, width, font_size)
            for chunk in chunks[:-1]:
                out.append([(chunk, bold, italic, code)])
            current = [(chunks[-1], bold, italic, code)]
        else:
            current.append((text, bold, italic, code))
        pending_space = True
    if current:
        out.append(_trim(current))
    return out or [[]]


def wrap_runs(text: str, width: float, font_size: float = 10.0,
              height: float | None = None) -> list[list[Run]]:
    """Styled lines for *text* at *width* (and at most *height*).

    Each line is a list of runs; a run's style survives a line break, so
    the caller can draw bold/italic/code without re-parsing Markdown.
    When *height* cuts the text, the last visible line ends in an
    ellipsis.
    """
    limit = max(4.0, float(width))
    size = max(1.0, float(font_size))
    out: list[list[Run]] = []
    for raw in str(text or "").splitlines():
        out.extend(_wrap_paragraph(raw, limit, size))
    if not out:
        out = [[]]
    if height is not None:
        max_lines = max(1, int((max(0.0, float(height)) - 2.0)
                               // (size * 1.25)))
        if len(out) > max_lines:
            keep = out[:max_lines - 1]
            tail = " ".join("".join(r[0] for r in line)
                            for line in out[max_lines - 1:])
            keep.append(_elide(tail, limit, size))
            out = keep
    return out


def _serialize(run: Run) -> str:
    text, bold, italic, code = run
    if bold:
        return f"**{text}**"
    if italic:
        return f"*{text}*"
    if code:
        return f"`{text}`"
    return text


def wrap_note(text: str, width: float, font_size: float = 10.0,
              height: float | None = None) -> list[str]:
    """*text* wrapped to *width* px at *font_size*, keeping explicit lines.

    List markers and heading hashes are removed; long words are split only
    when a single word cannot fit, so a URL does not make an empty line.
    Markdown markers are re-emitted on every line, so no line carries an
    unmatched marker. *height*, when given, limits the visible lines and
    ends the last one with an ellipsis.
    """
    lines = wrap_runs(text, width, font_size, height)
    return ["".join(_serialize(run) for run in line) for line in lines] or [""]
