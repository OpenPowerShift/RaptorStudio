"""Line wrapping and a small Markdown subset for note annotations.

The canvas lays a note out with QTextDocument; SVG has no Qt. This module
is the Qt-free approximation: wrapping at a given box width and font size
(within a few percent of the canvas), plus inline **bold**, *italic* and
`code` runs for the SVG writer. Unsupported Markdown is shown as plain
text.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

#: Average glyph width as a share of the font size (the same estimate the
#: SVG writer uses elsewhere).
GLYPH_WIDTH = 0.6

_INLINE = re.compile(r"(\*\*.+?\*\*|\*.+?\*|`.+?`)")


def wrap_note(text: str, width: float, font_size: float = 10.0) -> list[str]:
    """*text* wrapped to *width* px at *font_size*, keeping explicit lines.

    List markers and heading hashes are removed; long words are split only
    when a single word cannot fit, so a URL does not make an empty line.
    """
    chars = max(8, int(float(width) / max(1.0, font_size * GLYPH_WIDTH)))
    out: list[str] = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        line = re.sub(r"^#{1,6}\s+", "", line)
        line = re.sub(r"^[-*+]\s+", "", line)
        if not line:
            out.append("")
            continue
        current = ""
        for word in line.split():
            while len(word) > chars:
                if current:
                    out.append(current)
                    current = ""
                out.append(word[:chars])
                word = word[chars:]
            if current and len(current) + 1 + len(word) > chars:
                out.append(current)
                current = word
            else:
                current = f"{current} {word}".strip()
        out.append(current)
    return out or [""]


def inline_runs(line: str) -> Iterable[tuple[str, bool, bool, bool]]:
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
