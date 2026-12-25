"""Line wrapping and a small Markdown subset for note annotations.

The canvas lays a note out with QTextDocument; SVG has no Qt. This module
is the Qt-free approximation: wrapping at a given box width and font size,
plus inline **bold**, *italic* and `code` runs for the SVG writer.
Unsupported Markdown is shown as plain text.

Wrapping works on the *visible* text and carries each run's style across
a line break, so a bold phrase never leaves literal ``**`` markers at the
start of the next line (#461). Widths come from a per-character table
rather than one average factor: ``W`` and ``M`` are much wider than ``i``
and ``.``, and a flat estimate let long uppercase runs overflow the box.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

#: Inline markers may not be followed by whitespace and may not close
#: before whitespace, as in CommonMark. That keeps arithmetic such as
#: ``2 * 3 * 4`` literal (#461).
_INLINE = re.compile(
    r"(\*\*(?=\S).+?(?<=\S)\*\*"
    r"|(?<!\*)\*(?!\*)(?=\S).+?(?<=\S)\*(?!\*)|`[^`]+`)")

#: Run shape: (visible text, bold, italic, code).
Run = tuple[str, bool, bool, bool]

#: Line advance as a share of the font size. Qt's default line spacing is
#: about 1.33x the pixel size; using the same factor keeps the SVG/PDF
#: line count close to the canvas.
LINE_HEIGHT = 1.33

#: Glyph widths, in hundredths of an em: for each character the widest of
#: DejaVu Sans, Noto Sans and Liberation Sans, the usual sans-serif fonts of
#: the viewers an SVG or PDF is opened in. The SVG has no font metrics, so a
#: narrower estimate let lines overflow the box in the wider fonts (#461).
_ASCII_WIDTHS = {
    28: "'ijl",
    32: " ,.",
    34: ":;I",
    36: "f",
    37: "-",
    38: "/\\",
    40: "()[]t",
    41: "!",
    42: "r",
    46: "\"",
    50: "J`",
    53: "sz",
    55: "c",
    56: "*?L_|",
    58: "k",
    60: "vxy",
    62: "FTaeo",
    64: "$0123456789bdghnpqu{}",
    67: "EKPSY",
    69: "ABVXZ",
    73: "CR",
    74: "U",
    76: "HN",
    77: "D",
    78: "&G",
    79: "OQ",
    82: "w",
    84: "#+<=>^~",
    91: "M",
    96: "%",
    98: "m",
    99: "W",
    102: "@",
}
_WIDTHS = {ch: width / 100 for width, chars in _ASCII_WIDTHS.items()
           for ch in chars}
#: Bold text is this much wider (DejaVu Sans, the widest of the three).
_BOLD = 1.14
#: How much narrower a narrow font sets the same text. Used only to keep a
#: whole note in view when the wide estimate would cut its end.
_NARROW_FONT = 1.1
#: Punctuation that is much wider than the Latin default in common UI
#: fonts (and is East Asian "ambiguous").
_WIDE_PUNCT = set("\u2014\u2013\u2026\u2022")
#: Monospace runs are wider than the proportional default too.
_CODE_WIDTH = 0.62


def glyph_width(ch: str) -> float:
    """Approximate one character's advance as a share of the font size."""
    known = _WIDTHS.get(ch)
    if known is not None:
        return known
    if ch.isspace():
        return 0.32
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 1.0
    if ch in _WIDE_PUNCT:
        return 0.9
    if unicodedata.east_asian_width(ch) == "A":
        return 0.7
    return 0.72 if ch.isupper() else 0.62


def text_width(text: str, font_size: float = 10.0) -> float:
    """Approximate the drawn width of *text* at *font_size* px."""
    return sum(glyph_width(ch) for ch in str(text)) * float(font_size)


def inline_runs(line: str) -> Iterable[Run]:
    """``(text, bold, italic, code)`` runs for a note line.

    Only the subset the canvas understands is recognised; unmatched
    markers stay in the text. The regex decides what is a run, so a
    malformed ``** a**`` cannot be mistaken for bold by its delimiters.
    """
    pos = 0
    for match in _INLINE.finditer(line):
        if match.start() > pos:
            yield line[pos:match.start()], False, False, False
        part = match.group(0)
        if part.startswith("**"):
            yield part[2:-2], True, False, False
        elif part.startswith("*"):
            yield part[1:-1], False, True, False
        else:
            yield part[1:-1], False, False, True
        pos = match.end()
    if pos < len(line):
        yield line[pos:], False, False, False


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


def run_width(run: Run, font_size: float) -> float:
    """Approximate one styled run's advance at *font_size* px."""
    text, bold, _italic, code = run
    if code:
        width = len(text) * _CODE_WIDTH * float(font_size)
    else:
        width = text_width(text, font_size)
    return width * (_BOLD if bold else 1.0)


def _runs_width(runs: Iterable[Run], font_size: float) -> float:
    return sum(run_width(run, font_size) for run in runs)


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


def _graphemes(text: str) -> list[str]:
    """Split *text* at grapheme-cluster boundaries (an approximation).

    Long unbroken words still have to break somewhere; breaking between a
    base character and its combining mark, inside a ZWJ emoji or between a
    regional-indicator pair renders a dotted circle or a half flag.
    """
    clusters: list[str] = []
    regional = 0
    previous_zwj = False
    for ch in text:
        combining = (unicodedata.combining(ch)
                     or ch in ("\u200d", "\ufe0e", "\ufe0f", "\u20e3"))
        modifier = "\U0001F3FB" <= ch <= "\U0001F3FF"
        is_regional = "\U0001F1E6" <= ch <= "\U0001F1FF"
        pair = regional == 1 and is_regional
        if clusters and (combining or modifier or previous_zwj or pair):
            clusters[-1] += ch
            if pair:
                regional = 2
        else:
            clusters.append(ch)
            regional = 1 if is_regional else 0
        previous_zwj = ch == "\u200d"
    return clusters


def _split_word(word: str, width: float, font_size: float,
                code: bool = False) -> list[str]:
    """Split a word too wide for one line, keeping every character."""
    chunks: list[str] = []
    current = ""
    style: Run = (word, False, False, code)
    for ch in _graphemes(word):
        trial = (current + ch, *style[1:])
        if current and run_width(trial, font_size) > width:
            chunks.append(current)
            current = ch
        else:
            current += ch
    if current:
        chunks.append(current)
    return chunks or [word]


def _elide_runs(lines: list[list[Run]], width: float,
                font_size: float) -> list[Run]:
    """The tail of a clipped note, cut to *width* with an ellipsis.

    Styles are kept up to the cut; collapsing the tail to plain text lost
    the bold/italic/code styling of the visible part.
    """
    runs: list[Run] = []
    for line in lines:
        if not line:
            continue
        if runs:
            runs.append((" ", False, False, False))
        runs.extend(line)
    if not runs:
        return [("\u2026", False, False, False)]
    ellipsis = "\u2026"
    room = width - text_width(ellipsis, font_size)
    kept: list[Run] = []
    used = 0.0
    for text, bold, italic, code in runs:
        piece = ""
        for cluster in _graphemes(text):
            advance = run_width((cluster, bold, italic, code), font_size)
            if used + advance > room:
                break
            piece += cluster
            used += advance
        if piece:
            kept.append((piece, bold, italic, code))
        if len(piece) < len(text):
            break
    kept = _trim(kept)
    kept.append((ellipsis, False, False, False))
    return _merge(kept)


def _append_word(out: list[list[Run]], current: list[Run], token: Run,
                 width: float, font_size: float) -> list[Run]:
    """Append one word to *current*, flushing/splitting when it will not fit."""
    text, bold, italic, code = token
    if run_width(token, font_size) > width:
        if current:
            out.append(_trim(current))
            current = []
        chunks = _split_word(text, width, font_size, code)
        for chunk in chunks[:-1]:
            out.append([(chunk, bold, italic, code)])
        return [(chunks[-1], bold, italic, code)]
    current.append(token)
    return current


def _wrap_paragraph(line: str, width: float, font_size: float,
                    strip_block: bool = True) -> list[list[Run]]:
    """Styled lines for one paragraph, wrapped to *width*.

    *strip_block* removes Markdown heading/list markers, as a text note
    does; a shape caption keeps them literal, as the canvas does.
    """
    if strip_block:
        line = re.sub(r"^#{1,6}\s+", "", line.strip())
        line = re.sub(r"^[-*+]\s+", "", line)
    else:
        line = line.rstrip()
    if not line:
        return [[]]
    out: list[list[Run]] = []
    current: list[Run] = []
    pending_space = False
    for token in _paragraph_tokens(line):
        text = token[0]
        if text == " ":
            pending_space = bool(current)
            continue
        space = [(" ", False, False, False)] if pending_space else []
        if current and _runs_width(current + space, font_size) + run_width(
                token, font_size) > width:
            out.append(_trim(current))
            current = []
            space = []
        if space:
            current.extend(space)
        current = _append_word(out, current, token, width, font_size)
        # Only a source whitespace token may add a space. A style change
        # between adjacent runs (`**Bold**.`, ``use `x`.``) must not.
        pending_space = False
    if current:
        out.append(_trim(current))
    return out or [[]]


def wrap_runs(text: str, width: float, font_size: float = 10.0,
              height: float | None = None,
              strip_block: bool = True) -> list[list[Run]]:
    """Styled lines for *text* at *width* (and at most *height*).

    Each line is a list of runs; a run's style survives a line break, so
    the caller can draw bold/italic/code without re-parsing Markdown.
    When *height* cuts the text, the last visible line ends in an
    ellipsis. Text that fits when a narrow font is assumed is not cut: a
    line that may be a little too wide is better than a lost sentence.
    """
    limit = max(4.0, float(width))
    size = max(1.0, float(font_size))

    def wrapped(room: float) -> list[list[Run]]:
        lines: list[list[Run]] = []
        for raw in str(text or "").splitlines():
            lines.extend(_wrap_paragraph(raw, room, size, strip_block))
        return lines or [[]]

    out = wrapped(limit)
    if height is not None:
        max_lines = max(1, int((max(0.0, float(height)) - 2.0)
                               // (size * LINE_HEIGHT)))
        if len(out) > max_lines:
            tighter = wrapped(limit * _NARROW_FONT)
            if len(tighter) <= max_lines:
                return tighter
            keep = out[:max_lines - 1]
            keep.append(_elide_runs(out[max_lines - 1:], limit, size))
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
              height: float | None = None,
              strip_block: bool = True) -> list[str]:
    """*text* wrapped to *width* px at *font_size*, keeping explicit lines.

    List markers and heading hashes are removed; long words are split only
    when a single word cannot fit, so a URL does not make an empty line.
    Markdown markers are re-emitted on every line, so no line carries an
    unmatched marker. *height*, when given, limits the visible lines and
    ends the last one with an ellipsis.
    """
    lines = wrap_runs(text, width, font_size, height, strip_block)
    return ["".join(_serialize(run) for run in line) for line in lines] or [""]
