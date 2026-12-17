"""Shared syntax colours and HTML highlighting for debugger expressions.

The editor paints its own spans (state literals keep the accessible canvas
tints), but the Expression help page, dock rows and tooltips show the same
language and should read the same way.  This module keeps the palette and a
small lexer in one place so every view agrees on what is a function, context,
property, keyword, number, state or parenthesis depth.
"""
from __future__ import annotations

import html
import re

from PySide6.QtGui import QColor, QFont, QFontDatabase

from raptor.core.debug.expr import CONTEXTS, FUNCTIONS
from raptor.core.debug.refs import (
    ACTIVE_STATES, MISSION_STATES, STATE_ENUMS, SYSTEM_COLOURS, state_labels,
)
from raptor.gui.resources.design_tokens import active_colour

_KEYWORDS = frozenset({"and", "or", "not", "True", "False", "true", "false"})

#: A small palette for balanced parentheses, chosen by nesting depth.  The
#: light and dark variants both keep >= 4.5:1 contrast on the editor surface.
_LIGHT_PARENS = (
    "#1D4ED8", "#B45309", "#6D28D9", "#0F766E", "#BE185D", "#4D7C0F",
    "#0E7490", "#9A3412",
)
_DARK_PARENS = (
    "#93C5FD", "#FCD34D", "#C4B5FD", "#5EEAD4", "#F9A8D4", "#BEF264",
    "#67E8F9", "#FDBA74",
)


def _state_words() -> set[str]:
    words: set[str] = set()
    for kind in STATE_ENUMS:
        for label, token in state_labels(kind):
            words.add(token)
            words.add(label)
    words.update(ACTIVE_STATES)
    words.update(SYSTEM_COLOURS)
    words.update(MISSION_STATES)
    return {word for word in words if word.isidentifier()}


_STATES = _state_words()


def syntax_colours() -> dict:
    """Foreground colours for the active theme."""
    c = active_colour()
    surface = c.get("surface", "#FFFFFF")
    light = QColor(surface).lightness() > 128
    accent = c.get("accent", "#1371BB")
    relation = c.get("relationship", "#8A4B08")
    text = c.get("text", "#132238")
    return {
        "text": text,
        "muted": c.get("muted", "#5D7080"),
        "accent": accent,
        "keyword": "#6D28D9" if light else "#C4B5FD",
        "function": accent,
        "context": accent,
        "property": relation,
        "string": "#166534" if light else "#86EFAC",
        "number": relation,
        "state": "#0F5E3A" if light else "#86EFAC",
        "parens": _LIGHT_PARENS if light else _DARK_PARENS,
        "valid": c.get("go", "#197E3A"),
        "invalid": c.get("stop", "#C62828"),
    }


def paren_colour(depth: int) -> str:
    colours = syntax_colours()["parens"]
    return colours[max(0, int(depth)) % len(colours)]


_TOKEN_RE = re.compile(
    r"(?P<string>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')"
    r"|(?P<number>\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)"
    r"|(?P<property>\.[A-Za-z_]\w*)"
    r"|(?P<ident>[A-Za-z_]\w*)"
    r"|(?P<paren>[()\[\]])"
)


def syntax_spans(  # noqa: C901, PLR0912
        text: str) -> list[tuple[int, int, str, int]]:
    """`(start, end, category, depth)` spans for one expression string."""
    spans: list[tuple[int, int, str, int]] = []
    depth = 0
    for m in _TOKEN_RE.finditer(text):
        kind = m.lastgroup or ""
        start, end = m.start(), m.end()
        if kind == "string":
            spans.append((start, end, "string", 0))
        elif kind == "number":
            spans.append((start, end, "number", 0))
        elif kind == "property":
            spans.append((start, end, "property", 0))
        elif kind == "paren":
            ch = m.group(0)
            if ch in "([":
                spans.append((start, end, "paren", depth))
                depth += 1
            else:
                depth = max(0, depth - 1)
                spans.append((start, end, "paren", depth))
        elif kind == "ident":
            word = m.group(0)
            following = text[end:].lstrip()[:1]
            if following == "(" or word in FUNCTIONS:
                spans.append((start, end, "function", 0))
            elif word in _KEYWORDS:
                spans.append((start, end, "keyword", 0))
            elif word in CONTEXTS:
                spans.append((start, end, "context", 0))
            elif word in _STATES:
                spans.append((start, end, "state", 0))
            else:
                spans.append((start, end, "text", 0))
    return spans


def highlight_html(text: str) -> str:
    """Escaped HTML for *text* with syntax colours as inline spans."""
    colours = syntax_colours()
    spans = syntax_spans(text)
    out: list[str] = []
    pos = 0
    for start, end, category, depth in spans:
        if start > pos:
            out.append(html.escape(text[pos:start]))
        colour = (colours["parens"][depth % len(colours["parens"])]
                  if category == "paren" else colours.get(
                      category, colours["text"]))
        weight = ("font-weight:600;" if category in (
            "function", "keyword", "state", "paren") else "")
        out.append(
            f'<span style="color:{colour};{weight}">'
            f'{html.escape(text[start:end])}</span>')
        pos = end
    if pos < len(text):
        out.append(html.escape(text[pos:]))
    return "".join(out)


def syntax_tooltip(name: str) -> str:
    """Hover explanation for one function, context, keyword or state word."""
    word = str(name or "")
    if word in FUNCTIONS:
        info = FUNCTIONS[word]
        return f"{info.signature} — {info.summary}"
    if word in CONTEXTS:
        return f"{word} — {CONTEXTS[word]}"
    if word == "and":
        return "and — true only when both sides are true"
    if word == "or":
        return "or — true when either side is true"
    if word == "not":
        return "not — inverts a true/false value"
    if word in ("True", "False", "true", "false"):
        return f"{word} — boolean constant"
    if word in _STATES:
        return f"{word} — state value (quotes optional)"
    return ""


def monospace_font(point_size: int | None = None) -> QFont:
    """Fixed-pitch font used everywhere an expression is shown."""
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    if point_size is not None:
        font.setPointSize(max(1, int(point_size)))
    elif font.pointSize() < 9:
        font.setPointSize(9)
    return font


def rich_expression_html(text: str) -> str:
    """Escaped HTML with syntax colours and monospace font, preserving lines."""
    lines = str(text).split("\n")
    body = "<br>".join(highlight_html(line) for line in lines)
    return f'<span style="font-family:monospace">{body}</span>'


def operator_tooltip(token: str) -> str:
    return {
        "==": "== — true when both sides are equal",
        "!=": "!= — true when the sides differ",
        ">=": ">= — greater than or equal to",
        "<=": "<= — less than or equal to",
        ">": "> — greater than",
        "<": "< — less than",
        "(": "( — opens a group or argument list (pairs share a colour)",
        ")": ") — closes a group or argument list (pairs share a colour)",
        "[": "[ — opens a reference list",
        "]": "] — closes a reference list",
    }.get(token, "")
