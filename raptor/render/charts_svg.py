"""ChartSpec -> SVG, for reports, the command line and MCP.

The same spec the GUI paints (`raptor.gui.ui.chart_widget`), drawn the same
way: round 1-2-5 ticks with gridlines from `raptor.api.insight.axes`, values
in the chart's own format (percent, money or plain), element names in a
gutter beside the bars, and a key for the cause colours and patterns.  Plain
SVG with no dependency; text is escaped and the output is deterministic (the
same spec always gives the same bytes), so a committed snapshot is a
meaningful test.
"""
from __future__ import annotations

import html
import itertools
import math
import re
from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from raptor.api.insight.attribution import CAUSE_LABELS
from raptor.api.insight.axes import (
    FAN_LINE_MIN, compact, currency, fit_dots, fit_dots_shared, format_value, log_ticks, nice_range, nice_ticks, pct,
    period_axis, place_labels, ribbon_coverage, stack, stack_range, tick_text,
)
from raptor.api.insight import palette as _palette
from raptor.api.insight.charts import ChartSpec
from raptor.core.atomic_io import atomic_write_text

WIDTH = 760
HEIGHT = 400
PAD = 16
TITLE_H = 48
KEY_H = 18
CAPTION_H = 26
CHAR_W = 6.4          # mean advance of an 11 px sans-serif character
LINE_H = 14

INK = "#132238"
MUTED = "#5D7080"
GRID = "#D7E0E8"
ACCENT = "#1371BB"
STOP = "#C62828"
UP = "#1E7D57"
DOWN = "#C93939"
DEGRADED = "#BB7E16"
_TONES = {"up": UP, "degraded": DEGRADED, "down": DOWN, "accent": ACCENT,
          "muted": MUTED, "ink": INK}

#: Cause fills, matching the GUI palette; every cause but repair also has a
#: pattern so the chart reads without colour.
class _CauseColours(Mapping[str, str]):
    """Live view of the active palette's light fills."""

    def __getitem__(self, cause: str) -> str:
        return _palette.colour(cause)

    def __contains__(self, cause: object) -> bool:
        # Mapping's default would call __getitem__, which falls back to
        # "other" and therefore claims every string is a known cause. An
        # unknown key must still fall back to Other in `_cause_fill`.
        return cause in _palette.colours()

    def __iter__(self):
        return iter(_palette.colours())

    def __len__(self) -> int:
        return len(_palette.colours())

    def items(self):
        return _palette.colours().items()


#: The active palette's light fills, kept live for every renderer.
CAUSE_COLOURS = _CauseColours()
_PATTERN_PATHS = {
    "repair": "",
    "wait_spare": "M0,4 l4,-4 M-1,1 l2,-2 M3,5 l2,-2",
    "wait_resource": "M0,0 l4,4 M-1,3 l2,2 M3,-1 l2,2",
    "logistics": "M0,2 h4 M0,6 h4",
    "pm": "M0,0 v4 M4,4 v4",
    "pm_wait": "M0,0 h4 M0,4 h4",
    "dependency": "M0,0 l4,4 M4,0 l-4,4",
    "done": "M0,0 l4,4 M4,0 l-4,4 M0,2 h4 M2,0 v4",
    "other": "M0,0 h2 v2 h-2 z",
    "purchase": "",
    "operating": "M0,2 h4",
    "sparing": "M0,4 l4,-4 M-1,1 l2,-2 M3,5 l2,-2",
    "disposal": "M0,0 l4,4 M4,0 l-4,4",
    "spare_pool": "M0,2 h4 M0,6 h4",
    "resource": "M0,0 l4,4 M-1,3 l2,2 M3,-1 l2,2",
    "event": "M0,0 v4 M4,4 v4",
    "downtime": "M0,0 l4,4 M4,0 l-4,4 M0,2 h4 M2,0 v4",
    "lost_flow": "",
}


def _fmt(value: float) -> str:
    return f"{value:.6g}"


def _esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) \
        and math.isfinite(float(value))


def _shrink(text: str, width: float) -> str:
    """Text that fits `width`, with an ellipsis when it has to lose letters."""
    if _width(text) <= width:
        return text
    while text and _width(text + "…") > width:
        text = text[:-1]
    return text + "…"


def _width(text: str) -> float:
    return len(str(text)) * CHAR_W


def _tokens(text: str) -> list[tuple[str, bool]]:
    """(piece, starts a new word) - words split after `_ - /` and after a
    dot followed by a letter as well, so an element name such as
    Ground_Control can break at its underscore (but 10.4 never breaks)."""
    out: list[tuple[str, bool]] = []
    for word in str(text).split():
        for i, piece in enumerate(re.split(r"(?<=[_\-/])(?=.)|(?<=\.)(?=[A-Za-z])", word)):
            out.append((piece, i == 0))
    return out


def _wrap(text: str, width: float, *, size: int = 11) -> list[str]:
    """`text` broken into lines no wider than `width`, never shortened.

    Saved charts go into reports and slides, where a name cut to "Gro…"
    is useless: a name too long for its space takes more lines instead
    (and a single piece longer than a line breaks at the line's edge)."""
    room = max(1, int(width / (CHAR_W * size / 11)))
    lines: list[str] = []
    line = ""
    for piece, new_word in _tokens(text):
        while len(piece) > room:
            if line:
                lines.append(line)
                line = ""
            lines.append(piece[:room])
            piece = piece[room:]
        joined = (f"{line} {piece}" if new_word else line + piece) if line else piece
        if len(joined) <= room:
            line = joined
        else:
            lines.append(line)
            line = piece
    if line:
        lines.append(line)
    return lines or [""]


def _darker(colour: str) -> str:
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return f"#{int(r * 0.6):02x}{int(g * 0.6):02x}{int(b * 0.6):02x}"


def _luminance(colour: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def _contrast(a: str, b: str) -> float:
    la, lb = _luminance(a), _luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _ink_on(colour: str) -> str:
    """The near-black or white ink with the higher WCAG contrast on `colour`."""
    return max(("#111111", "#ffffff"), key=lambda ink: _contrast(colour, ink))


def _cause_fill(cause: str) -> str:
    cause = cause if cause in CAUSE_COLOURS else "other"
    return (f"url(#pat-{cause})" if _PATTERN_PATHS.get(cause)
            else _palette.colour(cause))


def _cause_defs() -> list[str]:
    out = ["<defs>"]
    for cause in CAUSE_COLOURS:
        colour = _palette.colour(cause)
        path = _PATTERN_PATHS.get(cause, "")
        if not path:
            continue
        out.append(
            f"<pattern id='pat-{cause}' width='4' height='4' "
            "patternUnits='userSpaceOnUse'>"
            f"<rect width='4' height='4' fill='{colour}'/>"
            f"<path d='{path}' stroke='{_darker(colour)}' stroke-width='1'/>"
            "</pattern>")
    out.append("</defs>")
    return out


def _text(x: float, y: float, body: str, *, size: int = 11,
          anchor: str = "start", weight: str = "400",
          colour: str = INK) -> str:
    return (f"<text x='{_fmt(x)}' y='{_fmt(y)}' font-size='{size}' "
            f"font-weight='{weight}' text-anchor='{anchor}' "
            f"fill='{colour}' font-family='sans-serif'>{_esc(body)}</text>")


def _lines(x: float, y: float, lines: Sequence[str], *, size: int = 11,
           anchor: str = "start", weight: str = "400", colour: str = INK,
           step: float = LINE_H) -> str:
    """Several lines, one text element each (no tspans, which SVG Tiny
    renderers and slide software place inconsistently); `y` is the first
    line's baseline."""
    return "\n".join(_text(x, y + i * step, line, size=size, anchor=anchor,
                           weight=weight, colour=colour)
                     for i, line in enumerate(lines))


def _name_lines(out: list[str], right: float, middle: float, name: str,
                width: float) -> None:
    """An element name right-aligned in a gutter, wrapped, centred on `middle`."""
    lines = _wrap(name, width)
    first = middle + 4 - (len(lines) - 1) * LINE_H / 2
    out.append(_lines(right, first, lines, anchor="end"))


def _gutter(area: _Box, names: Sequence[str], rows: int, share: float = 0.4) -> float:
    """A name gutter: as wide as the longest name, at most `share` of the
    width, widened to half when the names would need more lines than a row
    has room for."""
    natural = max((_width(n) for n in names), default=0.0) + 10
    gutter = min(area.width * share, natural)
    band = (area.height - 3 * LINE_H) / max(1, rows)
    fits = max(1, int(band / LINE_H))
    if any(len(_wrap(n, gutter - 8)) > fits for n in names):
        gutter = min(area.width * 0.5, natural)
    return gutter


def _rect(x: float, y: float, w: float, h: float, fill: str, extra: str = "") -> str:
    return (f"<rect x='{_fmt(x)}' y='{_fmt(y)}' width='{_fmt(max(0.0, w))}' "
            f"height='{_fmt(max(0.0, h))}' fill='{fill}'{extra}/>")


def _line(x1: float, y1: float, x2: float, y2: float, colour: str, *,
          width: float = 1.0, dash: str = "") -> str:
    style = f" stroke-dasharray='{dash}'" if dash else ""
    return (f"<line x1='{_fmt(x1)}' y1='{_fmt(y1)}' x2='{_fmt(x2)}' "
            f"y2='{_fmt(y2)}' stroke='{colour}' stroke-width='{_fmt(width)}'{style}/>")


@dataclass
class _Box:
    left: float
    top: float
    right: float
    bottom: float

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.bottom - self.top


@dataclass
class _Frame:
    box: _Box
    x_low: float
    x_high: float
    y_low: float
    y_high: float
    x_log: bool = False

    def x(self, value: float) -> float:
        low, high, v = self.x_low, self.x_high, value
        if self.x_log:
            low, high, v = math.log10(low), math.log10(high), math.log10(max(value, 1e-300))
        if high <= low:
            return (self.box.left + self.box.right) / 2
        return self.box.left + (v - low) / (high - low) * self.box.width

    def y(self, value: float) -> float:
        if self.y_high <= self.y_low:
            return (self.box.top + self.box.bottom) / 2
        return self.box.bottom - (value - self.y_low) / (self.y_high - self.y_low) \
            * self.box.height


def _frame(out: list[str], spec: ChartSpec, area: _Box, *,
           x_range: tuple[float, float], y_range: tuple[float, float],
           x_fmt: str = "", y_fmt: str = "", x_log: bool = False,
           x_ticks: Sequence[float] | None = None,
           y_ticks: Sequence[float] | None = None,
           x_label: str | None = None, y_label: str | None = None,
           y_axis: bool = True) -> _Frame:
    yt = list(y_ticks) if y_ticks is not None else nice_ticks(*y_range, 5)
    xt = list(x_ticks) if x_ticks is not None else nice_ticks(*x_range, 6)
    y_text = [tick_text(t, yt, fmt=y_fmt) for t in yt]
    x_text = ([_short(t) for t in xt] if x_log
              else [tick_text(t, xt, fmt=x_fmt) for t in xt])
    gutter = max([_width(t) for t in y_text] + [10]) + 6
    y_title = (y_label if y_label is not None else spec.y_label) or ""
    x_title = (x_label if x_label is not None else spec.x_label) or ""
    left = area.left + gutter + (LINE_H + 4 if y_title else 0)
    bottom = area.bottom - LINE_H - 4 - (LINE_H + 2 if x_title else 0)
    box = _Box(left, area.top + LINE_H / 2, area.right - 8, bottom)
    frame = _Frame(box, x_range[0], x_range[1], y_range[0], y_range[1], x_log)
    for t in yt:
        out.append(_line(box.left, frame.y(t), box.right, frame.y(t), GRID))
    for t, text in zip(yt, y_text, strict=True):
        out.append(_text(box.left - 6, frame.y(t) + 4, text, size=10,
                         anchor="end", colour=MUTED))
    last_right = -1e9
    for t, text in zip(xt, x_text, strict=True):
        x = frame.x(t)
        out.append(_line(x, box.bottom, x, box.bottom + 4, MUTED))
        if x - _width(text) / 2 < last_right + 6:
            continue
        out.append(_text(x, box.bottom + 15, text, size=10, anchor="middle",
                         colour=MUTED))
        last_right = x + _width(text) / 2
    out.append(_line(box.left, box.bottom, box.right, box.bottom, MUTED))
    if y_axis:
        out.append(_line(box.left, box.top, box.left, box.bottom, MUTED))
    if x_title:
        out.append(_text((box.left + box.right) / 2, box.bottom + 31, x_title,
                         anchor="middle"))
    if y_title:
        cy = (box.top + box.bottom) / 2
        cx = area.left + 10
        out.append(f"<text x='{_fmt(cx)}' y='{_fmt(cy)}' font-size='11' "
                   f"text-anchor='middle' fill='{INK}' font-family='sans-serif' "
                   f"transform='rotate(-90 {_fmt(cx)} {_fmt(cy)})'>"
                   f"{_esc(y_title)}</text>")
    if _ANIMATED.get():
        out.append(f"{_PLOT_MARK}{_fmt(box.left)} {_fmt(box.width)}")
    return frame


def _target(spec: ChartSpec) -> float | None:
    return next((float(m["value"]) for m in spec.marks
                 if m.get("kind") == "target" and _number(m.get("value"))), None)


def _own_target_label(spec: ChartSpec) -> str:
    """A reference line's own name ("no change"), or "" for a target."""
    return next((str(m.get("label") or "") for m in spec.marks
                 if m.get("kind") == "target"), "")


def _target_word(spec: ChartSpec) -> str:
    """"target" for the Charts page's target, "threshold" for a summary's."""
    return next((str(m["label"]) for m in spec.marks
                 if m.get("kind") == "target" and m.get("label")), "threshold")


def _target_line(out: list[str], frame: _Frame, value: float, *,
                 horizontal: bool, label: str) -> None:
    box = frame.box
    if not label:
        if horizontal:
            out.append(_line(box.left, frame.y(value), box.right, frame.y(value),
                             STOP, width=1.6, dash="5,3"))
        else:
            out.append(_line(frame.x(value), box.top, frame.x(value), box.bottom,
                             STOP, width=1.6, dash="5,3"))
        return
    w = _width(label) + 8
    if horizontal:
        y = frame.y(value)
        out.append(_line(box.left, y, box.right, y, STOP, width=1.6, dash="5,3"))
        out.append(_rect(box.right - w, y - LINE_H - 1, w, LINE_H, "#ffffff"))
        out.append(_text(box.right - 4, y - 4, label, size=10, anchor="end",
                         colour=STOP))
    else:
        x = frame.x(value)
        out.append(_line(x, box.top, x, box.bottom, STOP, width=1.6, dash="5,3"))
        left = x + 4 if x + 4 + w <= box.right else x - 4 - w
        out.append(_rect(left, box.top, w, LINE_H, "#ffffff"))
        out.append(_text(left + 4, box.top + 11, label, size=10, colour=STOP))


def _quartile_lines(out: list[str], spec: ChartSpec, frame: _Frame, *,
                    at_share: bool) -> None:
    """U16: the GUI's dotted quartile lines, labelled along the top."""
    box = frame.box
    fmt = _fmt_of(spec)
    row_edges = [-1e9] * 3
    for mark in spec.marks:
        if mark.get("kind") != "quartile" or not _number(mark.get("value")):
            continue
        x = frame.x(float(mark["share"]) if at_share else float(mark["value"]))
        out.append(_line(x, box.top, x, box.bottom, MUTED, width=1.0, dash="2,3"))
        label = (f"{mark.get('label', '')}: " if at_share else f"{mark.get('label', '')} ") \
            + format_value(float(mark["value"]), fmt, 4)
        w = _width(label) + 6
        left = min(max(box.left, x - w / 2), box.right - w)
        row = next((k for k, edge in enumerate(row_edges)
                    if left >= edge + 4), None)
        if row is None:
            continue
        row_edges[row] = left + w
        top = box.top + LINE_H * (1 + row) + 2
        out.append(_rect(left, top, w, LINE_H, "#ffffff"))
        out.append(_text(left + w / 2, top + 11, label, size=10, anchor="middle",
                         colour=MUTED))


def _fmt_of(spec: ChartSpec) -> str:
    return str(spec.provenance.get("format", ""))


# -- charts that draw themselves (`raptor.render.story_html`) -------------

#: Set while `render(animated=True)` draws. A plain SVG carries none of this.
_ANIMATED: ContextVar[bool] = ContextVar("raptor_svg_animated", default=False)
#: Left by `_frame`: what follows is the data, and where the plot is.
_PLOT_MARK = "<!--plot "


def _step(out: list[str], start: int, how: str) -> None:
    """Group what was drawn since `start` as one step of the animation."""
    if _ANIMATED.get() and len(out) > start:
        out[start:] = [f"<g class='step {how}'>", *out[start:], "</g>"]


def _sweepable(body: list[str], sweep: bool) -> list[str]:
    """The drawn chart with its data in a group the page can uncover from
    left to right. The clip starts open, so a page without scripts (or on
    paper) shows the finished chart."""
    at = next((i for i, part in enumerate(body) if part.startswith(_PLOT_MARK)), None)
    if at is None:
        return body
    left, width = (float(v) for v in body[at][len(_PLOT_MARK):].split())
    rest = [part for part in body[at + 1:] if not part.startswith(_PLOT_MARK)]
    if not sweep:
        return body[:at] + rest
    return [*body[:at],
            "<clipPath id='pat-sweep'><rect class='sweep' x='0' y='0' "
            f"width='{_fmt(left + width + 40)}' height='4000' "
            f"data-left='{_fmt(left)}' data-width='{_fmt(width + 40)}'/></clipPath>",
            "<g clip-path='url(#pat-sweep)'>", *rest, "</g>"]


# -- the charts ----------------------------------------------------------


def _dot_plot(spec: ChartSpec, area: _Box) -> list[str]:
    values: list[float] = []
    for dot in (spec.series[0].get("dots", []) if spec.series else []):
        if _number(dot.get("value")):
            values.extend([float(dot["value"])] * max(1, int(dot.get("count", 1))))
    if not values:
        return []
    target = _target(spec)
    fmt = _fmt_of(spec)
    if spec.provenance.get("x_range"):
        low, high = (float(v) for v in spec.provenance["x_range"])
    else:
        low, high = nice_range(
            min(values + ([target] if target is not None else [])),
            max(values + ([target] if target is not None else [])), 5,
            share=fmt == "percent")
        pad = max(1e-9, (high - low) * 0.03)
        low, high = low - pad, high + pad
    out: list[str] = []
    frame = _frame(out, spec, area, x_range=(low, high), y_range=(0, 1),
                   x_fmt=fmt, y_ticks=[], y_label="", y_axis=False)
    box = frame.box
    _quartile_lines(out, spec, frame, at_share=False)
    diameter, levels = fit_dots([frame.x(v) for v in values], box.height * 0.85)
    radius = diameter / 2 - 0.6
    if spec.provenance.get("arrival"):
        from raptor.api.insight.playback import landing_levels
        levels = landing_levels(levels)
    higher = spec.provenance.get("higher_is_better", True)
    for value, (x, level) in zip(values, levels, strict=True):
        start = len(out)
        y = box.bottom - diameter / 2 - level * diameter
        if target is None or (value >= target if higher else value <= target):
            out.append(f"<circle cx='{_fmt(x)}' cy='{_fmt(y)}' r='{_fmt(radius)}' "
                       f"fill='{ACCENT}'/>")
        else:
            out.append(f"<circle cx='{_fmt(x)}' cy='{_fmt(y)}' r='{_fmt(radius)}' "
                       f"fill='none' stroke='{STOP}' stroke-width='1.4'/>")
        _step(out, start, "drop")
    if target is not None:
        _target_line(out, frame, target, horizontal=False,
                     label=_own_target_label(spec)
                     or f"target {format_value(target, fmt, 5)}")
    return out


def _exceedance(spec: ChartSpec, area: _Box) -> list[str]:
    points = [p for p in (spec.series[0].get("points") or [])
              if _number(p.get("value")) and _number(p.get("share"))] \
        if spec.series else []
    if not points:
        return []
    fmt = _fmt_of(spec)
    target = _target(spec)
    values = [float(p["value"]) for p in points]
    # a second curve is what the first is compared with: drawn under it
    under = [[p for p in (row.get("points") or [])
              if _number(p.get("value")) and _number(p.get("share"))]
             for row in spec.series[1:]]
    every = values + [float(p["value"]) for row in under for p in row]
    if spec.provenance.get("x_range"):
        low, high = (float(v) for v in spec.provenance["x_range"])
    else:
        low, high = nice_range(
            min(every + ([target] if target is not None else [])),
            max(every + ([target] if target is not None else [])), 5,
            share=fmt == "percent")
        pad = max(1e-9, (high - low) * 0.03)
        low, high = low - pad, high + pad
    out: list[str] = []
    frame = _frame(out, spec, area, x_range=(0.0, 1.0), y_range=(low, high),
                   x_fmt="percent", y_fmt=fmt,
                   x_ticks=[i / 10 for i in range(11)])
    _quartile_lines(out, spec, frame, at_share=True)
    for row, colour in [*((r, MUTED) for r in under if r), (points, ACCENT)]:
        path = [f"M{_fmt(frame.x(0.0))},{_fmt(frame.y(float(row[0]['value'])))}"]
        previous = 0.0
        for point in row:
            share, value = float(point["share"]), float(point["value"])
            path.append(f"L{_fmt(frame.x(previous))},{_fmt(frame.y(value))}")
            path.append(f"L{_fmt(frame.x(share))},{_fmt(frame.y(value))}")
            previous = share
        out.append(f"<path d='{' '.join(path)}' fill='none' stroke='{colour}' "
                   "stroke-width='2.2'/>")
    if target is not None:
        higher = bool(spec.provenance.get("higher_is_better", True))
        met = max((float(p["share"]) for p in points
                   if (float(p["value"]) >= target if higher
                       else float(p["value"]) <= target)), default=0.0)
        _target_line(out, frame, target, horizontal=True,
                     label=f"target {format_value(target, fmt, 5)}: "
                           f"{pct(met)} of runs reach it")
    return out


_FIXED_KEYS = {"capacity_pareto": [("lost capacity", ACCENT), ("downtime", MUTED)],
               "ribbon": [("system up", UP), ("system down", DOWN)]}


def _swatch(x: float, y: float, fill: str, colour: str) -> str:
    """One key swatch. `fill` is a colour, or "line:<colour>[:dash]",
    "area:<colour>:<opacity>" or "whisker" for what is drawn that way."""
    if fill == "whisker":
        mid = y + 8.5
        return (f"<path d='M{x:.1f},{mid:.1f}h14M{x:.1f},{mid - 4:.1f}v8"
                f"M{x + 14:.1f},{mid - 4:.1f}v8' stroke='{colour}' "
                "stroke-width='1.2' fill='none'/>")
    if fill.startswith("line:"):
        parts = fill.split(":")
        dash = " stroke-dasharray='4,2'" if parts[2:] == ["dash"] else ""
        return (f"<line x1='{x:.1f}' y1='{y + 8.5:.1f}' x2='{x + 14:.1f}' "
                f"y2='{y + 8.5:.1f}' stroke='{parts[1]}' stroke-width='2'{dash}/>")
    if fill.startswith("area:"):
        _, tone, opacity = fill.split(":")
        return (f"<rect x='{x:.1f}' y='{y + 3:.1f}' width='14' height='11' "
                f"fill='{tone}' fill-opacity='{opacity}'/>")
    return _rect(x, y + 3, 14, 11, fill)


_SEM_KEYS = ("sem", "downtime_sem", "x_sem", "y_sem")


def _whisker_key(spec: ChartSpec) -> list[tuple[str, str]]:
    """The whiskers' key entry, when any row of the chart carries one."""
    if any(_number(r.get(k)) and float(r[k]) > 0 for r in spec.series for k in _SEM_KEYS):
        return [("± 2 standard errors", "whisker")]
    return []


def _whisker(out: list[str], lo: float, hi: float, at: float, *,
             vertical: bool = False, cap: float = 4.0) -> None:
    """An I-shaped ±2 SE whisker from `lo` to `hi` (px) across `at`, as
    the downtime Pareto draws it."""
    if vertical:
        out.append(_line(at, lo, at, hi, INK, width=1.2))
        out.append(_line(at - cap, lo, at + cap, lo, INK, width=1.2))
        out.append(_line(at - cap, hi, at + cap, hi, INK, width=1.2))
    else:
        out.append(_line(lo, at, hi, at, INK, width=1.2))
        out.append(_line(lo, at - cap, lo, at + cap, INK, width=1.2))
        out.append(_line(hi, at - cap, hi, at + cap, INK, width=1.2))


def _sem_of(row: dict, key: str) -> float:
    return float(row[key]) if _number(row.get(key)) and float(row[key]) > 0 else 0.0


def _key(spec: ChartSpec) -> list[tuple[str, str]]:  # noqa: C901, PLR0912
    """(label, fill) for every cause, series or layer the chart shows
    (`_swatch` says how a fill is drawn)."""
    if spec.kind in _FIXED_KEYS:
        return list(_FIXED_KEYS[spec.kind]) + _whisker_key(spec)
    if spec.kind == "stacked_bars":
        return [(str(part["label"]), str(part["colour"]))
                for part in spec.provenance.get("parts") or []]
    if spec.kind == "scatter":
        return _whisker_key(spec)
    if spec.kind == "exceedance":
        return [(str(row.get("name") or ""), f"line:{MUTED if i else ACCENT}")
                for i, row in enumerate(spec.series)] if len(spec.series) > 1 else []
    if spec.kind == "sunburst":
        from raptor.api.insight.hierarchy import SERIES_COLOURS
        roots = [node for node in spec.series if not node.get("parent")]
        roots.sort(key=lambda node: -float(node.get("value") or 0.0))
        return [(str(node.get("name") or ""),
                 SERIES_COLOURS[i % len(SERIES_COLOURS)])
                for i, node in enumerate(roots)]
    if spec.kind == "timeline":
        # the bands share a colour and differ in opacity: two plain swatches
        # of one colour could not be told apart
        from raptor.api.insight.timecharts import in_key
        out = []
        for layer in filter(in_key, spec.series):
            tone = layer.get("colour") or _TONES.get(str(layer.get("tone")), ACCENT)
            if layer.get("role") == "area":
                alpha = layer.get("alpha")
                fill = f"area:{tone}:{_fmt(float(alpha)) if isinstance(alpha, (int, float)) else '0.85'}"
            else:
                fill = f"line:{tone}" + (":dash" if layer.get("dash") else "")
            out.append((str(layer.get("name", "")), fill))
        return out
    seen: list[str] = []
    if spec.kind == "pareto":
        causes = [str(c) for row in spec.series for c in (row.get("causes") or {})]
    elif spec.kind in ("waterfall", "treemap", "icicle"):
        # a cell with no cause is drawn as Other, so Other is in the key
        causes = [str(row.get("cause") or "other") for row in spec.series
                  if not row.get("is_group")]
    elif spec.kind == "sankey":
        causes = [str(link.get("cause")) for link in spec.series
                  if link.get("cause")]
    else:
        causes = []
    for cause in causes:
        if cause not in seen:
            seen.append(cause)
    labels = {**CAUSE_LABELS, **(spec.provenance.get("group_labels") or {})}
    out = [(labels.get(c, c), _cause_fill(c)) for c in seen]
    if spec.kind == "pareto" and any(_number(r.get("sem")) for r in spec.series):
        out.append(("± 2 standard errors", "whisker"))   # the whiskers, explained
    return out


def _bars(spec: ChartSpec, area: _Box, rows: list[dict], *, fmt: str,
          labels: list[str], peak: float, x_label: str,
          draw: Callable[[list[str], _Frame, dict, float, float], float | None],
          ) -> list[str]:
    """Horizontal bars with names in a gutter and a value after each bar."""
    gutter = _gutter(area, [str(r["name"]) for r in rows], len(rows))
    value_w = max(_width(t) for t in labels) + 10
    plot = _Box(area.left + gutter, area.top,
                max(area.left + gutter + 40, area.right - value_w), area.bottom)
    out: list[str] = []
    frame = _frame(out, spec, plot, x_range=(0.0, peak), y_range=(0, 1),
                   x_fmt=fmt, y_ticks=[], y_label="", x_label=x_label)
    box = frame.box
    band = box.height / len(rows)
    bar_h = max(2.0, min(26.0, band * 0.64))
    for i, (row, label) in enumerate(zip(rows, labels, strict=True)):
        top = box.top + i * band + (band - bar_h) / 2
        start = len(out)
        end = draw(out, frame, row, top, bar_h)
        _name_lines(out, area.left + gutter - 8, top + bar_h / 2, str(row["name"]),
                    gutter - 8)
        out.append(_text(box.left + (end or 0.0) + 6, top + bar_h / 2 + 4, label,
                         size=10))
        _step(out, start, "grow")
    return out


def _pareto(spec: ChartSpec, area: _Box) -> list[str]:  # noqa: C901
    rows = [r for r in spec.series if _number(r.get("value"))]
    if not rows:
        return []
    fmt = _fmt_of(spec)
    money = fmt == "money"

    def label(row: dict) -> str:
        if money:
            text = format_value(float(row["value"]), "money")
            if _number(row.get("share")):
                text += f" ({pct(float(row['share']))})"
            return text
        text = format_value(float(row["value"]), fmt, 3)
        if _number(row.get("availability")):
            text += (" (availability "
                     + str(row.get("availability_text")
                           or format_value(float(row['availability']), 'percent', 5))
                     + ")")
        if row.get("mission") is False:
            text += " (non-mission)"
        if row.get("entered") is False:
            text += " (not entered)"
        return text

    # a share's uncertainty range stops at 0 and 100 %, and so does its axis
    ceiling = 1.0 if fmt == "percent" and all(float(r["value"]) <= 1.0
                                               for r in rows) else math.inf
    peak = max(min(ceiling, float(r["value"]) + 2 * float(r.get("sem") or 0))
               for r in rows)
    peak = min(ceiling, nice_range(0.0, peak or 1.0, 4)[1])

    def draw(out: list[str], frame: _Frame, row: dict, top: float, bar_h: float) -> float:
        width = frame.x(float(row["value"])) - frame.box.left
        causes = row.get("causes") or {}
        if causes:
            cursor = frame.box.left
            for cause, share in causes.items():
                part = width * float(share)
                out.append(_rect(cursor, top, part, bar_h, _cause_fill(cause)))
                cursor += part
        else:
            out.append(_rect(frame.box.left, top, width, bar_h, ACCENT))
        sem = float(row.get("sem") or 0.0)
        end = width
        if sem > 0:
            lo = frame.x(max(0.0, float(row["value"]) - 2 * sem))
            hi = frame.x(min(ceiling, float(row["value"]) + 2 * sem))
            mid = top + bar_h / 2
            out.append(_line(lo, mid, hi, mid, INK, width=1.2))
            out.append(_line(lo, mid - 4, lo, mid + 4, INK, width=1.2))
            out.append(_line(hi, mid - 4, hi, mid + 4, INK, width=1.2))
            end = max(end, hi - frame.box.left)
        return end

    return _bars(spec, area, rows, fmt=fmt, labels=[label(r) for r in rows],
                 peak=peak, x_label=spec.y_label, draw=draw)


def _points(fraction: float) -> str:
    value = 100 * abs(fraction)
    if value == 0:
        return "0"
    if value >= 1e-3:
        # three figures, as the caption: "-25 pts" sat beside "24.7 points"
        return f"{value:.3g}"
    places = max(0, min(9, 1 - math.floor(math.log10(value))))
    return f"{value:.{places}f}"


def _waterfall(spec: ChartSpec, area: _Box) -> list[str]:
    steps = [s for s in spec.series if _number(s.get("from")) and _number(s.get("to"))]
    if not steps:
        return []
    operational = spec.provenance.get("operational")
    ends = [float(s["to"]) for s in steps] + [float(s["from"]) for s in steps]
    if _number(operational) and _target(spec) is not None:
        ends.append(float(_target(spec) or 0.0))
    span = max(ends) - min(ends)
    low, high = nice_range(min(ends) - 0.35 * span, max(ends), 5)
    low = max(0.0, low)
    high = min(1.0, high) if max(ends) <= 1.0 else high
    columns = len(steps) + (1 if _number(operational) else 0)
    column_w = (area.width - 60) / columns
    names = [_wrap(str(s["name"]), column_w - 6, size=10) for s in steps]
    # Reserve the whole name band, not just the extra lines: the labels are
    # drawn below the frame and otherwise overlap the caption strip.
    extra = max(len(n) for n in names) * 12 + 6
    area = _Box(area.left, area.top, area.right, area.bottom - extra)
    out: list[str] = []
    frame = _frame(out, spec, area, x_range=(0, columns), y_range=(low, high),
                   y_fmt="percent", x_ticks=[], x_label="",
                   y_label="availability" if _number(operational) else spec.y_label)
    box = frame.box
    width = box.width / columns
    for i, step in enumerate(steps):
        start = len(out)
        x = box.left + i * width
        y0, y1 = frame.y(float(step["from"])), frame.y(float(step["to"]))
        out.append(_rect(x + width * 0.15, min(y0, y1), width * 0.7,
                         max(1.5, abs(y0 - y1)), _cause_fill(str(step.get("cause")))))
        drop = (f"−{_points(float(step['value']))} pts" if _number(operational)
                else f"{pct(float(step['value']))}")
        if max(y0, y1) + 16 < box.bottom:
            out.append(_text(x + width / 2, max(y0, y1) + 14, drop, size=10,
                             anchor="middle"))
        elif abs(y0 - y1) < LINE_H + 6:
            # a sliver on the axis: above it, clear of the column name
            out.append(_text(x + width / 2, min(y0, y1) - 4, drop, size=10,
                             anchor="middle"))
        else:
            # inside the bar: on a plate of the bar's colour, so the hatch
            # never runs through the figure
            fill = _palette.colour(str(step.get("cause")))
            out.append(_rect(x + width / 2 - _width(drop) / 2 - 3, min(y0, y1) + 3,
                             _width(drop) + 6, LINE_H, fill))
            out.append(_text(x + width / 2, min(y0, y1) + 14, drop, size=10,
                             anchor="middle", colour=_ink_on(fill)))
        out.append(_lines(x + width / 2, box.bottom + 15, names[i], size=10,
                          anchor="middle", step=12))
        _step(out, start, "fall")
    if not _number(operational):
        return out
    end = float(steps[-1]["to"])
    x = box.left + len(steps) * width
    start = len(out)
    out.append(_rect(x + width * 0.15, frame.y(end), width * 0.7,
                     max(1.5, box.bottom - frame.y(end)), ACCENT))
    out.append(_text(x + width / 2, frame.y(end) - 4, format_value(end, "percent", 6),
                     size=10, anchor="middle"))
    out.append(_text(x + width / 2, box.bottom + 15,
                     "achieved" if _number(operational) else "rest", size=10,
                     anchor="middle"))
    _step(out, start, "fall")
    target = _target(spec)
    if target is not None and low <= target <= high:
        # the window draws it; a saved waterfall had no target
        _target_line(out, frame, target, horizontal=True,
                     label=f"target {format_value(target, 'percent', 5)}")
    return out


def _ladder(spec: ChartSpec, area: _Box) -> list[str]:
    rows = [row for row in spec.series if _number(row.get("value"))]
    if not rows:
        return []
    values = [float(r["value"]) for r in rows]
    top_value = 1.0 if max(values) <= 1.0 else max(values)
    span = max(top_value - min(values), 1e-9)
    low, high = nice_range(min(values) - 0.6 * span, top_value, 4,
                           share=top_value <= 1.0)
    labels, previous = [], None
    for value in values:
        text = format_value(value, "percent", 6)
        if previous is not None and previous - value > 1e-12:
            text += f"  (−{_points(previous - value)} pts)"
        labels.append(text)
        previous = value
    return _ladder_zoomed(spec, area, rows, labels, (low, high),
                          [UP, ACCENT, "#7454A6"])


def _ladder_zoomed(spec: ChartSpec, area: _Box, rows: list[dict], labels: list[str],
                   x_range: tuple[float, float], colours: list[str]) -> list[str]:
    gutter = _gutter(area, [str(r["name"]) for r in rows], len(rows), 0.45)
    value_w = max(_width(t) for t in labels) + 10
    plot = _Box(area.left + gutter, area.top,
                max(area.left + gutter + 40, area.right - value_w), area.bottom)
    out: list[str] = []
    frame = _frame(out, spec, plot, x_range=x_range, y_range=(0, 1),
                   x_fmt="percent", y_ticks=[], y_label="",
                   x_label="availability (axis zoomed)")
    box = frame.box
    band = box.height / len(rows)
    bar_h = max(2.0, min(24.0, band * 0.6))
    for i, (row, label) in enumerate(zip(rows, labels, strict=True)):
        top = box.top + i * band + (band - bar_h) / 2
        right = frame.x(float(row["value"]))
        out.append(_rect(box.left, top, right - box.left, bar_h,
                         colours[i % len(colours)]))
        _name_lines(out, area.left + gutter - 8, top + bar_h / 2, str(row["name"]),
                    gutter - 8)
        out.append(_text(right + 6, top + bar_h / 2 + 4, label, size=10))
    return out


def _histogram(spec: ChartSpec, area: _Box) -> list[str]:
    bins = [b for b in spec.series if _number(b.get("lo")) and _number(b.get("hi"))
            and _number(b.get("count"))]
    if not bins:
        return []
    lo = max(float(bins[0]["lo"]), 1e-12)
    hi = max(float(bins[-1]["hi"]), lo * 10)
    peak = max(float(b["count"]) for b in bins) or 1.0
    decades = range(math.floor(math.log10(lo)), math.ceil(math.log10(hi)) + 1)
    steps = (1, 2, 5) if len(decades) <= 4 else (1,)
    ticks = [m * 10.0 ** k for k in decades for m in steps if lo <= m * 10.0 ** k <= hi]
    if len(ticks) < 2:
        ticks = sorted({lo, hi})
    y_range = nice_range(0.0, peak, 4)
    counts = nice_ticks(*y_range, 4)
    if all(float(b["count"]).is_integer() for b in bins):
        counts = [t for t in counts if float(t).is_integer()]
    out: list[str] = []
    frame = _frame(out, spec, area, x_range=(lo, hi), y_range=y_range,
                   y_ticks=counts, x_log=True, x_ticks=ticks, y_fmt="count",
                   x_label=f"{spec.x_label} (log scale)")
    for row in bins:
        x0, x1 = frame.x(float(row["lo"])), frame.x(float(row["hi"]))
        y = frame.y(float(row["count"]))
        out.append(_rect(x0 + 1, y, max(1.0, x1 - x0 - 2), frame.box.bottom - y,
                         ACCENT))
    last_right = -1e9
    for mark in spec.marks:
        if mark.get("kind") == "quantile" and _number(mark.get("value")):
            value = float(mark["value"])
            label = str(mark.get("label") or "")
            shown = _short(value)
            if shown not in label:
                label = f"{label} {shown}".strip()
            x = frame.x(value)
            width = _width(label) + 8
            if x - last_right < width + 4:
                label = ""
            else:
                last_right = x + width
            _target_line(out, frame, value, horizontal=False, label=label)
    return out


def _scatter_frame(out: list[str], spec: ChartSpec, area: _Box, points: list[dict], *,
                   square: bool = False, include: Sequence[tuple[float, float]] = (),
                   x_fmt: str | None = None, y_fmt: str | None = None) -> _Frame:
    xs = [float(p["x"]) for p in points] + [x for x, _y in include]
    ys = [float(p["y"]) for p in points] + [y for _x, y in include]
    fmt = _fmt_of(spec)
    x_high = nice_range(0.0, max(xs) * 1.08 or 1.0, 5)[1]
    y_high = nice_range(0.0, max(ys) * 1.12 or 1.0, 5)[1]
    if fmt == "percent":
        # shares stop at 100 % (the axes ran to 125 %)
        x_high = min(x_high, 1.0) if max(xs) <= 1.0 else x_high
        y_high = min(y_high, 1.0) if max(ys) <= 1.0 else y_high
    if square:
        x_high = y_high = max(x_high, y_high)
    if spec.provenance.get("x_log") and min(xs) > 0:
        lo, hi = min(xs) / 1.5, max(xs) * 1.5
        return _frame(out, spec, area, x_range=(lo, hi), y_range=(0.0, y_high),
                      x_log=True, x_ticks=log_ticks(lo, hi),
                      x_label=f"{spec.x_label} (log scale)",
                      x_fmt=fmt if x_fmt is None else x_fmt,
                      y_fmt=fmt if y_fmt is None else y_fmt)
    return _frame(out, spec, area, x_range=(0.0, x_high), y_range=(0.0, y_high),
                  x_fmt=fmt if x_fmt is None else x_fmt,
                  y_fmt=fmt if y_fmt is None else y_fmt)


def _label_points(out: list[str], frame: _Frame,
                  items: list[tuple[float, float, float, str]]) -> None:
    """Every point's label, none on top of another; a crowded one moves out
    on a thin leader to its dot."""
    box = frame.box
    placed = place_labels([(x, y, r) for x, y, r, _t in items],
                          [(_width(t) + 4, 12.0) for *_xy, t in items],
                          (box.left, box.top, box.width, box.bottom - box.top))
    for (x, y, radius, text), (rect, end) in zip(items, placed, strict=True):
        if end is not None:
            dx, dy = end[0] - x, end[1] - y
            dist = max(1e-6, (dx * dx + dy * dy) ** 0.5)
            out.append(_line(x + dx / dist * radius, y + dy / dist * radius,
                             end[0], end[1], MUTED))
        out.append(_text(rect[0] + rect[2] / 2, rect[1] + 10, text, size=10,
                         anchor="middle"))


def _xy(spec: ChartSpec) -> list[dict]:
    return [p for p in spec.series if _number(p.get("x")) and _number(p.get("y"))]


def _bubble(spec: ChartSpec, area: _Box) -> list[str]:
    points = _xy(spec)
    if not points:
        return []
    out: list[str] = []
    frame = _scatter_frame(out, spec, area, points,
                           x_fmt=spec.provenance.get("x_format", "percent"), y_fmt="")
    area_peak = max(float(p.get("area") or 0) for p in points) or 1.0
    labels = []
    for point in sorted(points, key=lambda p: -float(p.get("area") or 0)):
        x, y = frame.x(float(point["x"])), frame.y(float(point["y"]))
        radius = 4 + 20 * (float(point.get("area") or 0) / area_peak) ** 0.5
        out.append(f"<circle cx='{_fmt(x)}' cy='{_fmt(y)}' r='{_fmt(radius)}' "
                   f"fill='{ACCENT}' fill-opacity='0.43' stroke='{ACCENT}'/>")
        labels.append((x, y, radius, str(point["name"])))
    _label_points(out, frame, labels)
    return out


def _dots(out: list[str], frame: _Frame, points: list[dict]) -> None:
    labels = []
    for point in points:
        x, y = frame.x(float(point["x"])), frame.y(float(point["y"]))
        for key, vertical in (("x_sem", False), ("y_sem", True)):
            sem = _sem_of(point, key)
            if sem:
                axis = "y" if vertical else "x"
                value = float(point[axis])
                scale = frame.y if vertical else frame.x
                lo, hi = (scale(max(0.0, value - 2 * sem)),
                          scale(min(frame.y_high if vertical else frame.x_high,
                                    value + 2 * sem)))
                _whisker(out, lo, hi, x if vertical else y, vertical=vertical, cap=3.0)
        out.append(f"<circle cx='{_fmt(x)}' cy='{_fmt(y)}' r='4.5' fill='{ACCENT}'/>")
        labels.append((x, y, 5.0, str(point["name"])))
    _label_points(out, frame, labels)


def _quadrant(spec: ChartSpec, area: _Box) -> list[str]:
    points = _xy(spec)
    if not points:
        return []
    out: list[str] = []
    frame = _scatter_frame(out, spec, area, points, include=[(1.0, 1.0)])
    box = frame.box
    out.append(_line(frame.x(1.0), box.top, frame.x(1.0), box.bottom, MUTED, dash="4,3"))
    out.append(_line(box.left, frame.y(1.0), box.right, frame.y(1.0), MUTED, dash="4,3"))
    _dots(out, frame, points)
    return out


def _scatter(spec: ChartSpec, area: _Box) -> list[str]:
    points = _xy(spec)
    if not points:
        return []
    out: list[str] = []
    # room for the whiskers' far ends (shares stop at 100 % anyway)
    reach = [(float(p["x"]) + 2 * _sem_of(p, "x_sem"), float(p["y"]) + 2 * _sem_of(p, "y_sem"))
             for p in points]
    frame = _scatter_frame(out, spec, area, points, square=True, include=reach)
    if any(m.get("kind") == "diagonal" for m in spec.marks):
        box = frame.box
        out.append(_line(box.left, box.bottom, box.right, box.top, MUTED, dash="5,3"))
    _dots(out, frame, points)
    return out


def _polyline(points: list[tuple[float, float]], colour: str, width: float = 2.0) -> str:
    text = " ".join(f"{_fmt(x)},{_fmt(y)}" for x, y in points)
    return (f"<polyline points='{text}' fill='none' stroke='{colour}' "
            f"stroke-width='{_fmt(width)}'/>")


def _polygon(points: list[tuple[float, float]], colour: str, opacity: str) -> str:
    text = " ".join(f"{_fmt(x)},{_fmt(y)}" for x, y in points)
    return f"<polygon points='{text}' fill='{colour}' fill-opacity='{opacity}'/>"


def _convergence(spec: ChartSpec, area: _Box) -> list[str]:
    points = [p for p in spec.series if _number(p.get("mean"))]
    if not points:
        return []
    fmt = _fmt_of(spec)
    means = [float(p["mean"]) for p in points]
    spreads = [2 * float(p["sem"]) if _number(p.get("sem")) else 0.0 for p in points]
    upper = [m + s for m, s in zip(means, spreads, strict=True)]
    lower = [m - s for m, s in zip(means, spreads, strict=True)]
    # a share's +/- 2 SE band stops at 0 and 100 % (it drew a 125 % tick)
    held = [float(m["value"]) for m in spec.marks if m.get("in_range")]
    low, high = nice_range(min(lower + held), max(upper + held), 5,
                           share=fmt == "percent" and max(means) <= 1.0)
    n = len(points)
    out: list[str] = []
    frame = _frame(out, spec, area, x_range=(1.0, max(2.0, float(n))),
                   y_range=(low, high), x_fmt="count", y_fmt=fmt,
                   # whole runs only: one run gave ticks 1.2, 1.4
                   x_ticks=[t for t in nice_ticks(1.0, max(2.0, float(n)), 6)
                            if float(t).is_integer()],
                   y_label=str(spec.provenance.get("mean_label") or "running mean"))

    def pt(i: int, value: float) -> tuple[float, float]:
        return frame.x(i + 1), frame.y(min(high, max(low, value)))

    out.append(_polygon([pt(i, upper[i]) for i in range(n)]
                        + [pt(i, lower[i]) for i in reversed(range(n))],
                        ACCENT, "0.18"))
    mean_line = [pt(i, means[i]) for i in range(n)]
    out.append(_polyline(mean_line, ACCENT))
    taken: list[tuple[float, float, float, float]] = []
    clipped = [i for i in range(n) if upper[i] > high or lower[i] < low]
    if clipped:
        # A share's band is cut at 0/100 % (it is a normal approximation and
        # would run past the possible range); say so on the chart, so the
        # flat top is not read as the band's real edge (finding 6).
        for i in clipped:
            x0, x1 = frame.x(max(1, i + 0.5)), frame.x(min(n, i + 1.5))
            for edge, beyond in ((high, upper[i] > high), (low, lower[i] < low)):
                if beyond:
                    y = frame.y(edge)
                    out.append(_line(x0, y, x1, y, ACCENT, width=3.0, dash="5,2"))
        note = ("band cut at the axis: ±2 SE runs past "
                + format_value(high if any(upper[i] > high for i in clipped) else low, fmt, 5))
        taken.append(_place_label(out, frame, note, mean_line, taken))
    target = _target(spec)
    if target is not None and low <= target <= high:
        _target_line(out, frame, target, horizontal=True,
                     label=_own_target_label(spec)
                     or f"target {format_value(target, fmt, 5)}")
    median = next((float(m["value"]) for m in spec.marks
                   if m.get("kind") == "median" and _number(m.get("value"))),
                  None)
    if median is not None and low <= median <= high:
        y = frame.y(median)
        out.append(_line(frame.box.left, y, frame.box.right, y, MUTED,
                         width=1.2, dash="4,3"))
        label = f"median {format_value(median, fmt, 5)}"
        _place_label(out, frame, label, mean_line, taken, near=y)
    return out


def _place_label(out: list[str], frame: _Frame, label: str,
                 line: list[tuple[float, float]],
                 taken: list[tuple[float, float, float, float]],
                 near: float | None = None) -> tuple[float, float, float, float]:
    """Draw a 9 px label inside the plot where it touches neither `line`
    (the running mean) nor a box in `taken`, nor the axes: just above or
    below the horizontal line at `near` (the median), else in a top/bottom
    corner. A label used to sit on the median line where the mean also ran,
    or in the plot's top-left corner over the axis (C19). Returns its box."""
    box = frame.box
    w, h = _width(label) * 9 / 11 + 6, 12.0
    # the mean line, sampled every few px so a box between two points still hits it
    dense: list[tuple[float, float]] = []
    for (x0, y0), (x1, y1) in itertools.pairwise(line):
        steps = max(1, int(abs(x1 - x0) / 3))
        dense += [(x0 + (x1 - x0) * k / steps, y0 + (y1 - y0) * k / steps)
                  for k in range(steps)]
    dense += line[-1:]
    ys = ([near - h - 2, near + 3] if near is not None else []) + \
        [box.top + 3, box.bottom - h - 3]
    xs = [box.right - w - 4, box.left + 4, (box.left + box.right - w) / 2]

    def clear(x: float, y: float) -> bool:
        if y < box.top + 2 or y + h > box.bottom - 2:
            return False
        if any(x - 3 <= px <= x + w + 3 and y - 3 <= py <= y + h + 3 for px, py in dense):
            return False
        return not any(x < bx1 and bx0 < x + w and y < by1 and by0 < y + h
                       for bx0, by0, bx1, by1 in taken)

    spot = next(((x, y) for y in ys for x in xs if clear(x, y)), None)
    if spot is None:
        # nowhere clear: keep it inside the plot on a backing so it stays legible
        x, y = xs[0], min(max(ys[0], box.top + 2), box.bottom - h - 2)
        out.append(_rect(x - 2, y, w + 4, h, "#ffffff", " fill-opacity='0.85'"))
    else:
        x, y = spot
    out.append(_text(x + 3, y + h - 3, label, size=9))
    return x, y, x + w, y + h


def _event_marks(out: list[str], spec: ChartSpec, frame: _Frame,
                 t_start: float, t_end: float) -> None:
    """A labelled vertical line at a moment on the time axis (the
    reliability curve's "first PM")."""
    box = frame.box
    for mark in spec.marks:
        if mark.get("kind") != "event" or not _number(mark.get("value")):
            continue
        value = float(mark["value"])
        if not t_start <= value <= t_end:
            continue
        x = frame.x(value)
        out.append(_line(x, box.top, x, box.bottom, MUTED, width=1.2, dash="4,3"))
        label = str(mark.get("label") or "")
        if label:
            w = _width(label) + 8
            left = x + 4 if x + 4 + w <= box.right else x - 4 - w
            out.append(_rect(left, box.top + 2, w, LINE_H, "#ffffff"))
            out.append(_text(left + 4, box.top + 13, label, size=9))


def _curve(spec: ChartSpec, area: _Box) -> list[str]:
    for series in spec.series:
        points = [p for p in series.get("points") or []
                  if _number(p.get("x")) and _number(p.get("y"))]
        if not points:
            continue
        xs = [float(p["x"]) for p in points]
        ys = [float(p["y"]) for p in points]
        out: list[str] = []
        frame = _frame(out, spec, area, x_range=nice_range(min(xs), max(xs), 6),
                       y_range=nice_range(min(ys), max(ys), 5))
        out.append(_polyline([(frame.x(x), frame.y(y))
                              for x, y in zip(xs, ys, strict=True)], ACCENT))
        return out
    return []


def _capacity_pareto(spec: ChartSpec, area: _Box) -> list[str]:
    rows = spec.series
    if not rows:
        return []
    # the whiskers fit on the axis, which stops at 100 % like every share's
    peak = max(max(float(r.get("value") or 0) + 2 * _sem_of(r, "sem"),
                   float(r.get("downtime") or 0) + 2 * _sem_of(r, "downtime_sem"))
               for r in rows) or 1.0
    peak = min(1.0, nice_range(0.0, peak, 4)[1])
    gutter = _gutter(area, [str(r["name"]) for r in rows], len(rows))
    value_w = _width("100 %") + 10
    plot = _Box(area.left + gutter, area.top,
                max(area.left + gutter + 40, area.right - value_w), area.bottom)
    out: list[str] = []
    frame = _frame(out, spec, plot, x_range=(0.0, peak), y_range=(0, 1),
                   x_fmt="percent", y_ticks=[], y_label="", x_label="share")
    box = frame.box
    band = box.height / len(rows)
    bar_h = max(2.0, min(12.0, band * 0.32))
    for i, row in enumerate(rows):
        start = len(out)
        top = box.top + i * band + band / 2 - bar_h - 1
        for j, (key, colour, sem_key) in enumerate((("value", ACCENT, "sem"),
                                                    ("downtime", MUTED, "downtime_sem"))):
            value = float(row.get(key) or 0)
            y = top + j * (bar_h + 2)
            out.append(_rect(box.left, y, frame.x(value) - box.left, bar_h, colour))
            end = frame.x(value)
            sem = _sem_of(row, sem_key)
            if sem:
                # the same ±2 SE whisker as the downtime Pareto (C6)
                hi = frame.x(min(1.0, value + 2 * sem))
                _whisker(out, frame.x(max(0.0, value - 2 * sem)), hi, y + bar_h / 2,
                         cap=min(4.0, bar_h / 2 + 1))
                end = max(end, hi)
            out.append(_text(end + 4, y + bar_h - 1,
                             format_value(value, "percent", 3), size=9))
        _name_lines(out, area.left + gutter - 8, top + bar_h + 1, str(row["name"]),
                    gutter - 8)
        _step(out, start, "grow")
    return out


def _fan(spec: ChartSpec, area: _Box) -> list[str]:
    rows = [row for row in spec.series if _number(row.get("p50"))]
    if not rows:
        return []
    fmt = _fmt_of(spec)
    target = _target(spec)
    lows = [float(r["p5"]) for r in rows if _number(r.get("p5"))]
    highs = [float(r["p95"]) for r in rows if _number(r.get("p95"))]
    mids = [float(r["p50"]) for r in rows]
    low = min(lows + mids + ([target] if target is not None else []))
    high = max(highs + mids + ([target] if target is not None else []))
    low, high = nice_range(low, high, 5, share=fmt == "percent")
    if fmt == "percent":
        low, high = max(0.0, low), min(1.0, high)
    n = len(rows)
    out: list[str] = []
    x_range, x_ticks = period_axis(n)
    frame = _frame(out, spec, area, x_range=x_range,
                   y_range=(low, high), x_ticks=x_ticks,
                   x_fmt="count", y_fmt=fmt)
    if n < FAN_LINE_MIN:
        out.extend(_period_boxes(rows, frame))
    else:
        _fan_bands(out, rows, frame)
    if target is not None:
        _target_line(out, frame, target, horizontal=True,
                     label=f"{_target_word(spec)} {format_value(target, fmt, 5)}")
    return out


def _stacked_bars(spec: ChartSpec, area: _Box) -> list[str]:
    """One bar a year, its parts stacked from zero with a gap between them."""
    rows = spec.series
    if not rows:
        return []
    low, high = stack_range(rows)
    out: list[str] = []
    frame = _frame(out, spec, area, x_range=(0.5, len(rows) + 0.5),
                   y_range=(low, high), x_ticks=[], y_fmt=_fmt_of(spec))
    slot = frame.x(2) - frame.x(1)
    width = min(40.0, slot * 0.7)
    last_right = -1e9
    for i, row in enumerate(rows):
        x = frame.x(i + 1)
        for part, lo, hi in stack(row, spec.provenance["parts"]):
            top, bottom = frame.y(hi), frame.y(lo)
            gap = min(1.5, (bottom - top) * 0.3) if lo > 0 else 0.0
            out.append(_rect(x - width / 2, top, width, bottom - top - gap,
                             part["colour"]))
        text = str(row["name"])
        if x - _width(text) / 2 >= last_right + 6:
            out.append(_text(x, frame.box.bottom + 15, text, size=10,
                             anchor="middle", colour=MUTED))
            last_right = x + _width(text) / 2
    return out


def _period_boxes(rows: list[dict[str, Any]], frame: Any) -> list[str]:
    """One box per period: no line to suggest a trend between them."""
    out: list[str] = []
    half = min(40.0, (frame.x(2) - frame.x(1)) * 0.3)
    for i, r in enumerate(rows):
        x = frame.x(i + 1)
        if _number(r.get("p5")) and _number(r.get("p95")):
            out.append(_line(x, frame.y(float(r["p95"])), x, frame.y(float(r["p5"])),
                             ACCENT, width=1.5))
        if _number(r.get("p25")) and _number(r.get("p75")):
            top, bottom = frame.y(float(r["p75"])), frame.y(float(r["p25"]))
            out.append(_rect(x - half, top, 2 * half, bottom - top, ACCENT,
                             " fill-opacity='0.35'"))
        y = frame.y(float(r["p50"]))
        out.append(_line(x - half, y, x + half, y, ACCENT, width=2.5))
    return out


def _fan_bands(out: list[str], rows: list[dict[str, Any]], frame: Any) -> None:
    n = len(rows)
    mids = [float(r["p50"]) for r in rows]

    def pt(i: int, value: float) -> tuple[float, float]:
        return frame.x(i + 1), frame.y(value)

    for upper, lower, opacity in (("p95", "p5", "0.14"), ("p75", "p25", "0.28")):
        if all(_number(r.get(upper)) and _number(r.get(lower)) for r in rows):
            out.append(_polygon([pt(i, float(r[upper])) for i, r in enumerate(rows)]
                                + [pt(i, float(rows[i][lower]))
                                   for i in reversed(range(n))], ACCENT, opacity))
    out.append(_polyline([pt(i, mids[i]) for i in range(n)], ACCENT))


def _timeline_target_label(spec: ChartSpec, target: float, fmt: str) -> str:
    """"target 99 %", or for a capacity target (a line on the flow axis)
    "capacity target 95 % = 475"."""
    share = next((float(m["share"]) for m in spec.marks
                  if m.get("kind") == "target" and _number(m.get("share"))), None)
    if share is None:
        return f"target {format_value(target, fmt, 5)}"
    return (f"capacity target {format_value(share, 'percent', 5)} = "
            f"{format_value(target, fmt, 5)}")


def _timeline(spec: ChartSpec, area: _Box) -> list[str]:  # noqa: C901 - one pass per layer kind
    """Areas and lines over simulated time (`raptor.api.insight.timecharts`)."""
    layers = [layer for layer in spec.series if layer.get("t")]
    if not layers:
        return []
    labelled = [layer for layer in layers if layer.get("end_text")
                ] if spec.provenance.get("end_labels") else []
    label_w = 0.0
    if labelled:
        # right margin for the direct end labels (never over a third of the chart)
        label_w = min(max(_width(str(layer["end_text"])) for layer in labelled),
                      area.width * 0.4)
        area = _Box(area.left, area.top, area.right - label_w - 6, area.bottom)
    fmt = _fmt_of(spec)
    t_start = min(float(layer["t"][0]) for layer in layers)
    t_end = max(float(layer["t"][-1]) for layer in layers)
    low, high = (float(v) for v in (spec.provenance.get("y_range") or [0.0, 1.0])[:2])
    if high <= low:
        high = low + 1.0
    if fmt != "percent" and not spec.provenance.get("y_axis_exact"):
        low, high = nice_range(low, high, 5)
    ticks = nice_ticks(low, high, 5)
    if fmt == "percent" and high >= 1.0:
        # room above 100 %: a run that never went down drew its line on
        # the frame's top edge, and the chart looked empty
        high += (high - low) * 0.04
    out: list[str] = []
    frame = _frame(out, spec, area, x_range=(t_start, max(t_end, t_start + 1e-9)),
                   y_range=(low, high), y_fmt=fmt, y_ticks=ticks)

    def pt(t: float, value: float) -> tuple[float, float]:
        return frame.x(t), frame.y(min(high, max(low, value)))

    for layer in layers:
        ts = [float(x) for x in layer["t"]]
        colour = layer.get("colour") or _TONES.get(str(layer.get("tone")), ACCENT)
        if layer.get("role") == "area":
            alpha = layer.get("alpha")
            out.append(_polygon(
                [pt(t, float(v)) for t, v in zip(ts, layer["hi"], strict=True)]
                + [pt(t, float(v)) for t, v in zip(reversed(ts), reversed(layer["lo"]),
                                                    strict=True)],
                colour, _fmt(float(alpha)) if isinstance(alpha, (int, float)) else "0.85"))
            continue
        ys = [float(v) for v in layer["y"]]
        if layer.get("fill"):
            out.append(_polygon([pt(t, v) for t, v in zip(ts, ys, strict=True)]
                                + [pt(ts[-1], low), pt(ts[0], low)], colour, "0.16"))
        line = _polyline([pt(t, v) for t, v in zip(ts, ys, strict=True)], colour,
                         float(layer.get("width") or 1.5))
        if layer.get("dash"):
            line = line.replace("/>", " stroke-dasharray='5,3'/>")
        out.append(line)
    if labelled:
        _end_labels(out, frame, labelled, pt, label_w)
    target = _target(spec)
    if target is not None and low <= target <= high:
        _target_line(out, frame, target, horizontal=True,
                     label=_timeline_target_label(spec, target, fmt))
    median = next((float(m["value"]) for m in spec.marks
                   if m.get("kind") == "median" and _number(m.get("value"))),
                  None)
    if median is not None and low <= median <= high:
        y = frame.y(median)
        out.append(_line(frame.box.left, y, frame.box.right, y, MUTED,
                         width=1.2, dash="4,3"))
        label = f"median {format_value(median, fmt, 5)}"
        out.append(_text(frame.box.left + 4, y - 4, label, size=9))
    _event_marks(out, spec, frame, t_start, t_end)
    return out


def _end_labels(out: list[str], frame: _Frame, layers: list[dict],
                pt: Callable[[float, float], tuple[float, float]],
                label_w: float) -> None:
    """Name and end value beside each line's end, in the line's colour; labels
    nudged apart so none overlap, with a leader line from a moved one."""
    from raptor.api.insight.timecharts import spread_labels
    ends = [pt(float(layer["t"][-1]), float(layer["y"][-1])) for layer in layers]
    gap = LINE_H + 1.0
    placed = spread_labels([y for _x, y in ends], gap,
                           frame.box.top + gap / 2, frame.box.bottom - gap / 2)
    x = frame.box.right + 8
    for layer, (ex, ey), ly in zip(layers, ends, placed, strict=True):
        colour = layer.get("colour") or _TONES.get(str(layer.get("tone")), ACCENT)
        if abs(ly - ey) > 1.5:
            out.append(_line(ex, ey, x - 2, ly, colour, width=0.8))
        # a long name loses its tail, never the end value
        name, value = str(layer.get("name") or ""), str(layer.get("end_value") or "")
        text = f"{name} {value}".strip()
        while len(name) > 1 and _width(text) > label_w:
            name = name[:-2] + "…"
            text = f"{name} {value}".strip()
        out.append(_text(x, ly + 4, text, size=10, colour=colour, weight="600"))


@dataclass
class _Unlabelled:
    """A cell too small for its name: a number in the cell (when even that
    fits) and an entry in the footnote under the chart."""
    text: str
    share: float
    marker: tuple[float, float] | None = None
    number: int = 0


def _cell_text(out: list[str], x: float, y: float, w: float, h: float,
               cause: str, lines: Sequence[str]) -> bool:
    """Label a cell in full (name wrapped, then the amount) on a plate of
    the cell's colour.  Returns False, drawing nothing, when the whole label
    does not fit: a cell is never labelled with a shortened name."""
    if w < 28:
        return False
    wrapped = [part for line in lines for part in _wrap(line, w - 10, size=10)]
    if len(wrapped) * LINE_H + 3 > h:
        return False
    colour = _palette.colour(cause)
    ink = _ink_on(colour)
    top = y + 2
    for text in wrapped:
        out.append(_rect(x + 2, top, _width(text) * 10 / 11 + 6, LINE_H, colour))
        out.append(_text(x + 5, top + 11, text, size=10, colour=ink))
        top += LINE_H
    return True


def _footnote(missing: list[_Unlabelled], limit: int) -> list[str]:
    """The footnote's entries: every numbered cell, then the others by size
    while they are at least 0.5 % and there are fewer than `limit`, then one
    entry summing the rest (so the footnote never outgrows the chart)."""
    entries: list[str] = []
    rest: list[_Unlabelled] = []
    for item in sorted(missing, key=lambda m: (m.number == 0, m.number, -m.share)):
        if len(entries) < limit and (item.number or item.share >= 0.005):
            entries.append(f"({item.number}) {item.text}" if item.number else item.text)
        else:
            item.number = 0          # not in the footnote: no number drawn
            rest.append(item)
    if rest:
        entries.append(f"+ {len(rest)} smaller cells, together "
                       f"{format_value(sum(m.share for m in rest), 'percent', 3)}")
    return entries


def _pack(entries: list[str], width: float, *, size: int = 10,
          lead: str = "Not labelled in the chart:") -> list[str]:
    """Entries joined by " · " into lines no wider than `width`, an entry
    never split across lines unless it is wider than a line by itself."""
    room = width / (CHAR_W * size / 11)
    lines, line = [], lead
    for entry in entries:
        joined = f"{line} {entry}" if line == lead else f"{line} · {entry}"
        if len(joined) <= room:
            line = joined
        elif len(entry) > room:
            lines.append(line)
            *full, line = _wrap(entry, width, size=size)
            lines.extend(full)
        else:
            lines.append(line)
            line = entry
    lines.append(line)
    return lines


def _with_footnote(area: _Box,  # noqa: C901 - fit, then fall back in steps
                   draw: Callable[[_Box], tuple[list[str], list[_Unlabelled]]],
                   limit: int = 40) -> list[str]:
    """Draw cells in `area` less room for the footnote naming the cells too
    small to label, re-drawing until the footnote's height settles."""
    # The footnote keeps at most about a third of the height: with 186
    # cells it took the whole page and the cells were drawn 0 high.
    max_lines = max(2, int(area.height * 0.3 // LINE_H))

    def numbered(found: list[_Unlabelled]) -> None:
        number = 0
        for item in found:
            item.number = 0
            if item.marker is not None:
                number += 1
                item.number = number

    def footnote(found: list[_Unlabelled]) -> list[str]:
        cap = limit
        while True:
            numbered(found)
            packed = _pack(_footnote(found, cap), area.width) if found else []
            if len(packed) <= max_lines or cap <= 1:
                return packed
            cap = max(1, cap * 2 // 3)

    lines: list[str] = []
    out: list[str] = []
    missing: list[_Unlabelled] = []
    for _attempt in range(4):
        body = _Box(area.left, area.top, area.right,
                    area.bottom - (len(lines) * LINE_H + 6 if lines else 0))
        out, missing = draw(body)
        new = footnote(missing)
        if len(new) <= len(lines):
            break
        lines = new
    lines = footnote(missing)
    for item in missing:
        if item.marker is not None and item.number:
            mx, my = item.marker
            label = str(item.number)
            w = _width(label) * 9 / 11 + 6
            out.append(_rect(mx + 1, my + 1, w, 12, "#ffffff",
                             " fill-opacity='0.92' rx='2'"))
            out.append(_text(mx + 1 + w / 2, my + 10.5, label, size=9,
                             anchor="middle", colour=INK))
    if lines:
        out.append(_lines(area.left, area.bottom - len(lines) * LINE_H + 10, lines,
                          size=10, colour=MUTED))
    return out


def _treemap_amount(spec: ChartSpec, row: dict) -> str:
    """A cell's figure: a share as a percent, money with its share."""
    fmt = _fmt_of(spec)
    text = format_value(float(row["value"]), fmt, 3)
    if fmt != "percent" and _number(row.get("share")):
        text += f" ({pct(float(row['share']))})"
    return text


def _share(row: dict, total: float) -> float:
    if _number(row.get("share")):
        return float(row["share"])
    return float(row.get("value") or 0.0) / total if total else 0.0


def _treemap(spec: ChartSpec, area: _Box) -> list[str]:
    rows = [row for row in spec.series if float(row.get("w") or 0) > 0]
    if not rows:
        return []
    width = max(float(r["x"]) + float(r["w"]) for r in rows) or 1.0
    height = max(float(r["y"]) + float(r["h"]) for r in rows) or 1.0
    total = sum(float(r.get("value") or 0.0) for r in rows)
    outside = spec.provenance.get("outside_hierarchies")
    chip: list[str] = []
    if isinstance(outside, (int, float)) and not isinstance(outside, bool):
        # the remainder outside every hierarchy is a note, not a cell (C7)
        note = (f"{pct(float(outside))} of system downtime is outside any hierarchy "
                "(not drawn); the blocks below share the rest")
        note = _shrink(note, area.width - 12)
        chip = [_rect(area.left, area.top, _width(note) + 12, 18, "#EDF2F7",
                      " stroke='#8FA3B5' stroke-width='1' rx='3'"),
                _text(area.left + 6, area.top + 13, note, size=11, colour=INK)]
        area = _Box(area.left, area.top + 24, area.right, area.bottom)

    def draw(body: _Box) -> tuple[list[str], list[_Unlabelled]]:
        out: list[str] = list(chip)
        missing: list[_Unlabelled] = []
        group_labels: list[tuple[float, float, str, float]] = []
        for row in rows:
            x = body.left + float(row["x"]) / width * body.width
            y = body.top + float(row["y"]) / height * body.height
            w = float(row["w"]) / width * body.width
            h = float(row["h"]) / height * body.height
            if row.get("is_group"):
                # a hierarchy group is a background frame, not a cause cell:
                # its children carry the cause colours and the area
                out.append(_rect(x, y, w, h, "#EDF2F7",
                                 " stroke='#8FA3B5' stroke-width='1.3'"))
                if h >= 18 and w >= 24:
                    group_labels.append((x + 6, y + 15, str(row["name"]),
                                         w - 8))
                continue
            cause = str(row.get("cause") or "other")
            out.append(_rect(x, y, w, h, _cause_fill(cause),
                             " stroke='#ffffff' stroke-width='1.5'"))
            amount = _treemap_amount(spec, row)
            if not _cell_text(out, x, y, w, h, cause, [str(row["name"]), amount]):
                missing.append(_Unlabelled(
                    f"{row['name']}: {amount}", _share(row, total),
                    (x, y) if w >= 16 and h >= 14 else None))
        for x, y, name, label_w in group_labels:
            name = _shrink(name, label_w - 6)
            out.append(_rect(x - 2, y - 10, _width(name) + 6, 15, "#EDF2F7"))
            out.append(_text(x, y + 2, name, size=11, weight="600", colour=INK))
        return out, missing

    return _with_footnote(area, draw)


def _icicle(spec: ChartSpec, area: _Box) -> list[str]:
    rows = [row for row in spec.series if float(row.get("value") or 0) > 0]
    if not rows:
        return []
    columns = max(int(row["column"]) for row in rows) + 1
    total = sum(float(r["value"]) for r in rows if int(r["column"]) == 0) or 1.0

    def draw(region: _Box) -> tuple[list[str], list[_Unlabelled]]:
        body = _Box(region.left, region.top, region.right, region.bottom - LINE_H - 4)
        width = body.width / columns
        out: list[str] = []
        missing: list[_Unlabelled] = []
        for column in range(columns):
            y = body.top
            for row in (r for r in rows if int(r["column"]) == column):
                h = body.height * float(row["value"]) / total
                cause = str(row.get("cause") or "other")
                x = body.left + column * width
                out.append(_rect(x + 1, y + 1, max(1.0, width - 2), max(1.0, h - 2),
                                 _cause_fill(cause)))
                amount = format_value(float(row["value"]), "percent", 3)
                if not _cell_text(out, x + 1, y + 1, width - 2, h - 2, cause,
                                  [str(row["label"]), amount]):
                    missing.append(_Unlabelled(
                        f"step {column + 1} {row['label']}: {amount}",
                        float(row["value"]) / total,
                        (x + 1, y + 1) if h - 2 >= 14 else None))
                y += h
            if not (columns == 1 and spec.provenance.get("single_column")):
                out.append(_text(body.left + column * width + width / 2, body.bottom + 14,
                                 "first" if column == 0 else f"then (step {column + 1})",
                                 size=10, anchor="middle", colour=MUTED))
        return out, missing

    return _with_footnote(area, draw, limit=8)


#: Shades between the state colours: enough to look continuous, few enough
#: that neighbouring columns merge and a long run's row stays small.
_RIBBON_SHADES = 12


def _ribbon_cells(row: dict, box: _Box, start: float, end: float
                  ) -> list[tuple[float, float, str]]:
    """(x0, x1, colour) for a run's stretches that are not fully up.

    As the window paints it: a column takes the time-weighted mix of the
    states inside it. One pixel at least for every outage turned a run that
    was 98 % up solid red, and the partly-down amber was not drawn at all."""
    n = max(1, round(box.width))
    red = ribbon_coverage(row.get("red"), n, start, end)
    amber = ribbon_coverage(row.get("yellow"), n, start, end)

    def shade(i: int) -> tuple[int, int]:
        r, a = red[i], amber[i]
        if r + a > 1.0:
            r, a = r / (r + a), a / (r + a)
        return math.ceil(r * _RIBBON_SHADES), math.ceil(a * _RIBBON_SHADES)

    cells = []
    for (r, a), group in itertools.groupby(range(n), key=shade):
        columns = list(group)
        if r or a:
            total = max(_RIBBON_SHADES, r + a)
            colour = _blend(((UP, total - r - a), (DEGRADED, a), (DOWN, r)))
            cells.append((box.left + columns[0], box.left + columns[-1] + 1, colour))
    return cells


def _blend(parts: Sequence[tuple[str, int]]) -> str:
    """The weighted mean of some `#rrggbb` colours."""
    total = sum(weight for _colour, weight in parts) or 1
    return "#" + "".join(
        f"{round(sum(int(c[k:k + 2], 16) * w for c, w in parts) / total):02x}"
        for k in (1, 3, 5))


def _ribbon(spec: ChartSpec, area: _Box) -> list[str]:
    rows = [row for row in spec.series if row.get("span")]
    if not rows:
        return []
    start = min(float(row["start"]) for row in rows)
    end = max(float(row["end"]) for row in rows)
    out: list[str] = []
    labels = [str(row.get("label") or row.get("name") or "") for row in rows
              if row.get("name")]
    gutter = min(180.0, max((_width(name) for name in labels), default=0.0) + 18)
    plot = _Box(area.left + gutter, area.top, area.right, area.bottom)
    frame = _frame(out, spec, plot, x_range=(start, end),
                   y_range=(0.0, float(len(rows))), y_ticks=[],
                   y_label=(str(spec.y_label) if any(row.get("name") for row in rows)
                            else f"{len(rows)} of {spec.provenance['runs']:,} runs, best at the top"
                            if isinstance(spec.provenance.get("runs"), int)
                            and spec.provenance["runs"] > len(rows)
                            else f"{len(rows)} runs, best at the top"))
    box = frame.box
    height = box.height / len(rows)
    for i, row in enumerate(rows):
        y = box.top + i * height
        out.append(_rect(box.left, y, box.width, max(1.0, height - 0.4), UP))
        for x0, x1, colour in _ribbon_cells(row, box, start, end):
            out.append(_rect(x0, y, x1 - x0, max(1.0, height - 0.4), colour))
        if row.get("name"):
            out.append(_text(area.left + gutter - 6, y + height / 2 + 4,
                             _shrink(str(row.get("label") or row["name"]),
                                     gutter - 10), size=9, anchor="end"))
    return out


def _delta(spec: ChartSpec, area: _Box) -> list[str]:
    rows = spec.series
    if not rows:
        return []
    values = [float(row.get("value") or 0.0) for row in rows]
    if not any(abs(value) > 1e-12 for value in values):
        return []
    bound = max(max(abs(v) + (2 * float(r["sem"]) if _number(r.get("sem"))
                              and float(r["sem"]) > 0 else 0.0)
                    for v, r in zip(values, rows)), 1e-9)
    bound = nice_range(-bound, bound, 4)[1]
    labels = [str(row.get("name") or "") for row in rows]
    gutter = min(area.width * 0.4, _gutter(area, labels, len(rows)))
    out: list[str] = []
    fmt = "percent" if spec.provenance.get("format") == "percent" else ""
    frame = _frame(out, spec, area, x_range=(-bound, bound),
                   y_range=(0.0, float(len(rows))), y_ticks=[],
                   x_fmt=fmt, x_label=spec.x_label,
                   y_label="hierarchy")
    box = frame.box
    band = box.height / len(rows)
    bar_h = max(3.0, min(16.0, band * 0.45))
    zero = frame.x(0.0)
    out.append(_line(zero, box.top, zero, box.bottom, MUTED, width=1.2,
                     dash="4,3"))
    for i, row in enumerate(rows):
        value = float(row.get("value") or 0.0)
        y = box.top + i * band + (band - bar_h) / 2
        x = frame.x(value)
        colour = DOWN if value > 0 else UP if value < 0 else MUTED
        out.append(_rect(min(zero, x), y, max(1.0, abs(x - zero)), bar_h, colour))
        sem = float(row["sem"]) if _number(row.get("sem")) else 0.0
        if sem > 0:
            lo, hi = frame.x(value - 2 * sem), frame.x(value + 2 * sem)
            mid = y + bar_h / 2
            out.append(_line(lo, mid, hi, mid, INK, width=1.2))
            out.append(_line(lo, mid - 4, lo, mid + 4, INK, width=1.2))
            out.append(_line(hi, mid - 4, hi, mid + 4, INK, width=1.2))
        units = str(spec.provenance.get("units") or "")
        unit = " h" if units.lower().startswith("hour") else (
            f" {units}" if units else "")
        text = format_value(value, fmt, 3) + unit
        reach = max(x, frame.x(value + 2 * sem)) if value >= 0 else min(
            x, frame.x(value - 2 * sem))
        if value >= 0:
            left = reach + 4
            if left + _width(text) > box.right:
                left = zero - 4 - _width(text)
        else:
            left = reach - _width(text) - 4
            if left < box.left:
                left = zero + 4
        out.append(_text(left, y + bar_h - 2, text, size=10, anchor="start"))
        out.append(_text(area.left + gutter - 8, y + bar_h - 2,
                         _shrink(str(row.get("name") or ""), gutter - 10),
                         size=10, anchor="end"))
    return out


def _hops(spec: ChartSpec, area: _Box) -> list[str]:
    """Which hierarchy is worse, run by run: the quantile summary, or one
    run's bars when the spec carries a frame (the GUI's animation)."""
    rows = spec.series
    if not rows:
        return []
    low, high = (float(v) for v in spec.provenance.get("x_range") or (0.0, 1.0))
    gutter = min(area.width * 0.4, _gutter(area, [str(r.get("name") or "") for r in rows], len(rows)))
    out: list[str] = []
    plot = _Box(area.left + gutter, area.top, area.right, area.bottom)
    frame = _frame(out, spec, plot, x_range=(low, high),
                   y_range=(0.0, float(len(rows))), y_ticks=[],
                   x_fmt="percent", x_label=spec.x_label, y_label="")
    box = frame.box
    band = box.height / len(rows)
    index = spec.provenance.get("frame")
    shares = ([float(r["runs"][index]) for r in rows]
              if isinstance(index, int) else [])
    order = sorted(range(len(rows)), key=lambda i: -shares[i]) if shares else []
    diameter, all_levels = fit_dots_shared(
        [[frame.x(float(d["value"])) for d in row.get("dots") or []
          for _ in range(max(1, int(d.get("count", 1))))] for row in rows],
        max(8.0, band * 0.8), largest=10.0)
    for i, row in enumerate(rows):
        top = box.top + i * band
        mid = top + band / 2
        out.append(_text(plot.left - 6, mid + 4,
                         _shrink(str(row.get("name") or ""), gutter - 10),
                         size=10, anchor="end"))
        mean_x = frame.x(float(row.get("value") or 0.0))
        if shares:
            bar_h = max(4.0, min(24.0, band * 0.5))
            x = frame.x(shares[i])
            out.append(_rect(box.left, mid - bar_h / 2, max(1.0, x - box.left),
                             bar_h, ACCENT))
            rank = order.index(i) + 1
            out.append(_text(min(max(x, mean_x) + 6, box.right - 60), mid + 4,
                             f"#{rank} {pct(shares[i])}", size=10))
        else:
            levels = all_levels[i]
            for (x, level) in levels:
                y = top + band - 3 - diameter / 2 - level * diameter
                out.append(f"<circle cx='{_fmt(x)}' cy='{_fmt(y)}' "
                           f"r='{_fmt(diameter / 2 - 0.6)}' fill='{ACCENT}'/>")
        out.append(_line(mean_x, top + 2, mean_x, top + band - 2, INK,
                         width=1.6, dash="3,2"))
    return out


def _heat_colour(value: float, largest: float) -> str:
    """A sequential blue from the surface to the accent for 0..largest."""
    if largest <= 0:
        return "#F7FAFC"
    share = max(0.0, min(1.0, value / largest))
    lo = (247, 250, 252)
    hi = (19, 113, 187)
    rgb = tuple(round(lo[i] + (hi[i] - lo[i]) * share) for i in range(3))
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def _heatmap(spec: ChartSpec, area: _Box) -> list[str]:
    rows = spec.series
    columns = [str(item.get("key")) for item in
               spec.provenance.get("columns") or []]
    if not rows or not columns:
        return []
    labels = [str(item.get("label")) for item in spec.provenance.get("columns") or []]
    fm_gutter = max((_width(str(row.get("name") or "")) for row in rows), default=80)
    fm_gutter = min(max(90.0, fm_gutter + 14), area.width * 0.32)
    left = area.left + fm_gutter
    top = area.top + 30
    width = max(1.0, area.right - left)
    scale = spec.provenance.get("colour_scale") or None
    height = max(1.0, area.bottom - top - 12 - (18 if scale else 0))
    col_w = width / len(columns)
    row_h = height / len(rows)
    largest = max((float((row.get("cells") or {}).get(c) or 0.0)
                   for row in rows for c in columns), default=0.0)
    out: list[str] = []
    for i, label in enumerate(labels):
        x = left + i * col_w + col_w / 2
        out.append(_text(x, top - 8, _shrink(label, col_w - 4), size=9,
                         anchor="middle"))
    for i, row in enumerate(rows):
        y = top + i * row_h
        out.append(_text(left - 7, y + row_h / 2 + 4,
                         _shrink(str(row.get("name") or ""), fm_gutter - 10),
                         size=10, anchor="end"))
        for j, cause in enumerate(columns):
            value = float((row.get("cells") or {}).get(cause) or 0.0)
            x = left + j * col_w
            out.append(_rect(x + 1, y + 1, col_w - 2, row_h - 2,
                             _heat_colour(value, largest)))
            if col_w >= 38 and row_h >= 18:
                ink = "#ffffff" if value / largest > 0.55 else INK
                out.append(_text(x + col_w / 2, y + row_h / 2 + 4,
                                 f"{100 * value:.0f}%", size=9,
                                 anchor="middle", colour=ink))
    if scale:
        out += _colour_key(scale, largest, area.right, top + height + 8)
    return out


def _colour_key(scale: dict, largest: float, right: float, y: float) -> list[str]:
    """A heatmap's colour key under its grid, right-aligned: five swatches
    from `low` to `high` with their values and what a cell holds (C13)."""
    steps, swatch = 5, 14.0
    high = float(scale.get("high") or largest or 0.0)
    low = float(scale.get("low") or 0.0)
    fmt = str(scale.get("format") or "percent")
    high_text = format_value(high, fmt, 3)
    x = right - _width(high_text) * 0.8 - 4 - steps * swatch
    out = [_text(x - 4, y + 10, format_value(low, fmt, 3), size=9, anchor="end",
                 colour=MUTED)]
    for i in range(steps):
        value = low + (high - low) * i / (steps - 1)
        out.append(_rect(x + i * swatch, y, swatch, 12, _heat_colour(value, largest)))
    out.append(_text(x + steps * swatch + 4, y + 10, high_text, size=9,
                     colour=MUTED))
    label = str(scale.get("label") or "")
    if label:
        out.append(_text(x - 8 - _width(format_value(low, fmt, 3)) * 0.8, y + 10,
                         label, size=9, anchor="end", colour=MUTED))
    return out


def _sankey(spec: ChartSpec, area: _Box) -> list[str]:  # noqa: C901, PLR0915 - one flow layout
    nodes = list(spec.provenance.get("nodes") or [])
    links = spec.series
    if not nodes or not links:
        return []
    total_lost = next((float(n.get("value") or 0.0) for n in nodes
                       if n.get("id") == "lost"), 0.0)

    def amount_of(raw: float) -> str:
        return (compact(raw) if abs(raw) >= 1e6
                else f"{raw:,.0f}" if abs(raw) >= 1000 else f"{raw:,.4g}")

    def share_of(node: dict, amount: str) -> str:
        """A loss node's amount, with its share of the lost flow."""
        ident = str(node.get("id") or "")
        if total_lost <= 0 or not (ident.startswith(("cause-", "hier-"))
                                   or ident == "unattributed"):
            return amount
        return f"{amount} ({pct(float(node.get('value') or 0.0) / total_lost)})"

    unit = str(spec.provenance.get("units") or "")

    def amounts_of(node: dict, raw: float) -> list[str]:
        """Richest first; the headline nodes carry the unit, dropped first."""
        plain = share_of(node, amount_of(raw))
        if unit and str(node.get("id")) in ("generated", "delivered", "lost"):
            return [f"{plain} {unit}", plain, amount_of(raw)]
        return [plain, amount_of(raw)]

    columns = sorted({int(node.get("column") or 0) for node in nodes})
    first = [str(n.get("name") or "") for n in nodes
             if int(n.get("column") or 0) == columns[0]]
    last = [f"{n.get('name') or ''} · "
            f"{share_of(n, amount_of(float(n.get('value') or 0)))}"
            for n in nodes if int(n.get("column") or 0) == columns[-1]]
    def label_of(node: dict) -> str:
        name = str(node.get("name") or "")
        if str(node.get("id") or "").startswith("cause-"):
            return CAUSE_LABELS.get(str(node["id"])[6:], name)
        return name

    from raptor.api.insight.sankey_layout import fit_label as _fit_label
    from raptor.api.insight.sankey_layout import fit_lines as _fit_lines
    from raptor.api.insight.sankey_layout import horizontal as _horizontal
    left_pad, right_pad, span, fracs = _horizontal(
        area.width, len(columns), max((_width(x) for x in first), default=0),
        max((_width(x) for x in last), default=0),
        max((min(_width(label_of(n)), 66.0)
             for n in nodes if columns[0] < int(n.get('column') or 0) < columns[-1]),
            default=0),
        max((_width(w) for n in nodes if int(n.get('column') or 0) == columns[0]
             for w in label_of(n).split()), default=0))
    col_x = {col: area.left + left_pad + span * fracs[i]
             for i, col in enumerate(columns)}
    from raptor.api.insight.sankey_layout import layout as _flow_layout
    from raptor.api.insight.sankey_layout import spread_labels as _spread_labels
    # a few pixels of air above the caption: labels never touch it
    boxes, bands = _flow_layout(nodes, links, area.height - 6)
    placed = {str(node["id"]): (col_x[int(node.get("column") or 0)],
                                area.top + boxes[str(node["id"])][0],
                                boxes[str(node["id"])][1]) for node in nodes}
    out: list[str] = []
    # links behind nodes: each owns its own slot in both nodes
    for link, band in zip(links, bands, strict=True):
        if band is None:
            continue
        thickness, ys, yt = band
        x0 = placed[str(link["source"])][0]
        x1 = placed[str(link["target"])][0]
        ya, yb = area.top + ys, area.top + yt
        cause = str(link.get("cause") or "other")
        colour = _palette.colour(cause) if link.get("cause") else "#9FB3C8"
        cx = (x0 + 14 + x1) / 2
        out.append(
            f"<path d='M{_fmt(x0 + 14)},{_fmt(ya)} "
            f"C{_fmt(cx)},{_fmt(ya)} {_fmt(cx)},{_fmt(yb)} "
            f"{_fmt(x1)},{_fmt(yb)} L{_fmt(x1)},{_fmt(yb + thickness)} "
            f"C{_fmt(cx)},{_fmt(yb + thickness)} {_fmt(cx)},{_fmt(ya + thickness)} "
            f"{_fmt(x0 + 14)},{_fmt(ya + thickness)} Z' "
            f"fill='{colour}' fill-opacity='0.34'/>")
    def gap_after(node: dict) -> float:
        """Room from this node's column to the next one."""
        i = columns.index(int(node.get("column") or 0))
        return (col_x[columns[i + 1]] - col_x[columns[i]]) if i + 1 < len(columns) else span

    def side_lines(node: dict) -> list[str]:
        """First and middle column labels: the name survives the amount."""
        if int(node.get("column") or 0) == columns[0]:
            return _fit_lines(label_of(node), [], left_pad - 12, _width)
        raw = float(node.get("value") or 0)
        return _fit_lines(label_of(node), amounts_of(node, raw),
                          gap_after(node) - 20, _width)

    def two_lines(node: dict) -> bool:
        """A last-column label that would have to cut its name goes on two."""
        if int(node.get("column") or 0) != columns[-1]:
            return False
        full = f"{label_of(node)} · {share_of(node, amount_of(float(node.get('value') or 0)))}"
        return _width(full) > right_pad - 20

    centre_of: dict[str, float] = {}
    for col in columns:
        centre_of.update(_spread_labels(
            [(str(n["id"]), placed[str(n["id"])][1] + placed[str(n["id"])][2] / 2,
              (24.0 if two_lines(n) else 12.0)
              if int(n.get("column") or 0) == columns[-1]
              else 12.0 * len(side_lines(n)))
             for n in nodes if int(n.get("column") or 0) == col],
            area.top, area.bottom - 6))
    for node in nodes:
        x, y, h = placed[str(node["id"])]
        cy = centre_of[str(node["id"])]
        out.append(_rect(x, y, 14, h, "#6B7785"))
        label = label_of(node)
        raw = float(node.get('value') or 0)
        amount = share_of(node, amount_of(raw))
        if int(node.get("column") or 0) == 0:
            shown = side_lines(node)
            for n, text in enumerate(shown):
                out.append(_text(x - 6, cy + 4 - 6 * (len(shown) - 1) + 12 * n,
                                 text, size=10, anchor="end"))
        elif two_lines(node):
            out.append(_text(x + 18, cy - 2, _shrink(label, right_pad - 20), size=9))
            out.append(_text(x + 18, cy + 10, _shrink(
                amount if _width(amount) <= right_pad - 20 else amount_of(raw),
                right_pad - 20), size=9))
        elif int(node.get("column") or 0) == max(columns):
            out.append(_text(x + 18, cy + 4, _fit_label(
                label, amounts_of(node, raw), right_pad - 20, _width), size=9))
        else:
            shown = side_lines(node)
            for n, text in enumerate(shown):
                out.append(_text(x + 18, cy + 4 - 6 * (len(shown) - 1) + 12 * n,
                                 text, size=9))
    return out


def _arc_path(cx: float, cy: float, inner: float, outer: float,
              start: float, end: float) -> str:
    import math as _math
    large = 1 if end - start > _math.pi else 0
    p0 = (cx + inner * _math.cos(start), cy + inner * _math.sin(start))
    p1 = (cx + outer * _math.cos(start), cy + outer * _math.sin(start))
    p2 = (cx + outer * _math.cos(end), cy + outer * _math.sin(end))
    p3 = (cx + inner * _math.cos(end), cy + inner * _math.sin(end))
    return (f"M{_fmt(p0[0])},{_fmt(p0[1])} L{_fmt(p1[0])},{_fmt(p1[1])} "
            f"A{_fmt(outer)},{_fmt(outer)} 0 {large} 1 {_fmt(p2[0])},{_fmt(p2[1])} "
            f"L{_fmt(p3[0])},{_fmt(p3[1])} "
            f"A{_fmt(inner)},{_fmt(inner)} 0 {large} 0 {_fmt(p0[0])},{_fmt(p0[1])} Z")


def _mix_colour(colour: str, other: str, amount: float) -> str:
    a = tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(other[i:i + 2], 16) for i in (1, 3, 5))
    mixed = tuple(round(a[i] + (b[i] - a[i]) * amount) for i in range(3))
    return f"#{mixed[0]:02x}{mixed[1]:02x}{mixed[2]:02x}"


def _aria_label(spec: ChartSpec) -> str:
    """The title, with the hierarchy scope when the chart has one."""
    if not spec.scope:
        return spec.title
    from raptor.api.insight.hierarchy import scope_label
    return f"{spec.title} (scope: {scope_label(spec.scope)})"


def _sunburst(spec: ChartSpec, area: _Box) -> list[str]:
    from raptor.api.insight.hierarchy import SERIES_COLOURS, sunburst_layout
    nodes = sunburst_layout(spec.series)
    if not nodes:
        return []
    cx = (area.left + area.right) / 2
    cy = (area.top + area.bottom) / 2
    radius = min(area.width, area.height) / 2 - 12
    if radius <= 20:
        return []
    import math
    max_depth = max(int(node.get("depth") or 0) for node in nodes)
    inner = radius * 0.28
    ring = (radius - inner) / (max_depth + 1)
    out: list[str] = []
    for node in nodes:
        depth = int(node.get("depth") or 0)
        outer = inner + (depth + 1) * ring
        radius_in = inner + depth * ring
        start, end = float(node.get("start") or 0.0), float(node.get("end") or 0.0)
        root = int(node.get("root_index") or 0)
        colour = _mix_colour(SERIES_COLOURS[root % len(SERIES_COLOURS)],
                             "#FFFFFF", min(0.58, 0.14 * depth))
        out.append(f"<path d='{_arc_path(cx, cy, radius_in + 1.5, outer - 1.5, start, end)}' "
                   f"fill='{colour}' stroke='#ffffff' stroke-width='1'/>")
    placed: list[tuple[float, float, float, float]] = []
    for node in sorted(nodes, key=lambda item: int(item.get("depth") or 0)):
        depth = int(node.get("depth") or 0)
        start, end = float(node.get("start") or 0.0), float(node.get("end") or 0.0)
        span = end - start
        if depth == 0 or span < 0.30 or ring < 10:
            continue
        angle = (start + end) / 2
        label = str(node.get("name") or "").split(" > ")[-1]
        mid = inner + (depth + (0.85 if depth == 0 else 0.5)) * ring
        if span * mid < _width(label) * 1.2:
            continue
        x = cx + mid * math.cos(angle) - _width(label) / 2
        y = cy + mid * math.sin(angle) - 5
        box = (x - 2, y - 2, _width(label) + 4, 13)
        if (box[0] < area.left or box[0] + box[2] > area.right
                or box[1] < area.top or box[1] + box[3] > area.bottom):
            continue
        if any(not (box[0] + box[2] < other[0] or other[0] + other[2] < box[0]
                    or box[1] + box[3] < other[1] or other[1] + other[3] < box[1])
               for other in placed):
            continue
        placed.append(box)
        out.append(_text(x, y + 9, label, size=8, colour=_ink_on(colour)))
    centre = "System"
    if spec.scope and str(spec.scope.get("kind") or "") != "system":
        centre = str(spec.scope.get("name") or "System")
    out.append(_text(cx, cy + 4, centre, size=11, anchor="middle"))
    return out


def _scorecard(spec: ChartSpec, area: _Box) -> list[str]:  # noqa: C901
    from raptor.api.insight.charts import (
        scorecard_badge, scorecard_strip)
    rows = spec.series
    if not rows:
        return []
    columns = 2 if len(rows) > 2 else 1
    gap = 10.0
    width = (area.width - gap * (columns - 1)) / columns
    rows_n = (len(rows) + columns - 1) // columns
    height = (area.height - gap * (rows_n - 1)) / max(1, rows_n)
    dot_max = float(spec.provenance.get("dot_max") or 0.0)
    badge_colours = {"good": "#1B7F4B", "bad": "#B3261E", "neutral": MUTED}
    out: list[str] = []
    for i, row in enumerate(rows):
        col, line = i % columns, i // columns
        x = area.left + col * (width + gap)
        y = area.top + line * (height + gap)
        out.append(_rect(x, y, width, height, "#F5F9FC",
                         " stroke='#D7E0E8' stroke-width='1'"))
        out.append(_text(x + 8, y + 18, str(row.get("name") or ""),
                         size=11, weight="600"))
        value = float(row.get("value") or 0.0)
        out.append(_text(x + 8, y + 42, format_value(value, "percent", 3),
                         size=20, weight="600", colour=ACCENT if value else MUTED))
        compact_tile = height < 96
        if _number(row.get("sem")) and not compact_tile:
            out.append(_text(x + 8, y + 58, f"± {2 * float(row['sem']) * 100:.2g} pts",
                             size=9, colour=MUTED))
        badge = scorecard_badge(row)
        if badge is not None:
            out.append(_text(x + 8, y + (58 if compact_tile else 72), badge[1],
                             size=9, weight="600",
                             colour=badge_colours.get(badge[0], MUTED)))
        # the starters are elements, not outages (C9)
        members, starters = int(row.get('members') or 0), int(row.get('starters') or 0)
        detail = (f"{members} member{'s' if members != 1 else ''} · "
                  f"{starters} element{'s' if starters != 1 else ''} started outages")
        has_strip = bool(row.get("dots")) and height >= 64
        if not compact_tile:
            out.append(_text(x + 8, y + height - 8,
                             _shrink(detail, width * 0.5 - 16 if has_strip
                                     else width - 16),
                             size=9, colour=MUTED))
        cause = str(row.get("cause") or "")
        if cause:
            out.append(_text(x + width - 8, y + 18, CAUSE_LABELS.get(cause, cause),
                             size=9, anchor="end", colour=MUTED))
        dots = row.get("dots") or []
        if dots and height >= 64:
            out.extend(_strip(dots, dot_max, x + width * 0.5, x + width - 12,
                              y + height - 20, value, scorecard_strip))
    return out


def _strip(dots: list[dict], dot_max: float, left: float, right: float,
           base: float, mean: float, layout: Callable[..., list[tuple[float, int]]]) -> list[str]:
    """A tile's per-run dot strip on the scale shared by every tile, with
    the mean as a tick and 0 and the scale's end named under it."""
    from raptor.api.insight.charts import scorecard_scale_text
    radius = 2.4
    out = [_line(left, base, right, base, GRID)]
    for dx, level in layout(dots, dot_max, right - left, radius):
        out.append(f"<circle cx='{_fmt(left + dx)}' cy='{_fmt(base - radius - 1 - level * 2 * radius)}' "
                   f"r='{radius}' fill='{ACCENT}' fill-opacity='0.75'/>")
    if dot_max > 0:
        mx = left + mean / dot_max * (right - left)
        out.append(_line(mx, base - 24, mx, base + 3, INK, width=1.4))
    out.append(_text(left, base + 13, "0", size=8, colour=MUTED))
    out.append(_text(right, base + 13, scorecard_scale_text(dot_max),
                     size=8, anchor="end", colour=MUTED))
    if (right - left) - _width("0") - _width(scorecard_scale_text(dot_max)) \
            >= _width("each dot a slice of runs") + 12:
        # quantile slices: 120 runs draw at most 25 dots (C9)
        out.append(_text((left + right) / 2, base + 13, "each dot a slice of runs", size=8,
                         anchor="middle", colour=MUTED))
    return out


def _small_multiples(spec: ChartSpec, area: _Box) -> list[str]:
    facets = spec.facets
    if not facets:
        return []
    columns = 1 if len(facets) == 1 else 2 if len(facets) <= 4 else 3
    rows = (len(facets) + columns - 1) // columns
    gap = 12.0
    width = (area.width - gap * (columns - 1)) / columns
    height = (area.height - gap * (rows - 1)) / max(1, rows)
    out: list[str] = []
    for i, facet in enumerate(facets):
        col, line = i % columns, i // columns
        x = area.left + col * (width + gap)
        y = area.top + line * (height + gap)
        out.append(_rect(x, y, width, height, "#FFFFFF",
                         " stroke='#D7E0E8' stroke-width='0.8'"))
        out.append(_text(x + 6, y + 14, facet.title, size=10, weight="600"))
        renderer = _RENDERERS.get(facet.kind)
        if renderer is not None:
            out.extend(renderer(facet, _Box(x + 4, y + 18, x + width - 4,
                                            y + height - 4)))
    return out


def _short(value: float) -> str:
    size = abs(value)
    if size >= 1e4:
        return compact(value)
    if size >= 100:
        return f"{value:,.0f}"
    return f"{value:.3g}"


_RENDERERS: dict[str, Callable[[ChartSpec, _Box], list[str]]] = {
    "dot_plot": _dot_plot,
    "exceedance": _exceedance,
    "pareto": _pareto,
    "waterfall": _waterfall,
    "ladder": _ladder,
    "histogram": _histogram,
    "bubble": _bubble,
    "quadrant": _quadrant,
    "convergence": _convergence,
    "curve": _curve,
    "capacity_pareto": _capacity_pareto,
    "scatter": _scatter,
    "fan": _fan,
    "stacked_bars": _stacked_bars,
    "treemap": _treemap,
    "icicle": _icicle,
    "ribbon": _ribbon,
    "timeline": _timeline,
    "delta": _delta,
    "heatmap": _heatmap,
    "sankey": _sankey,
    "sunburst": _sunburst,
    "scorecard": _scorecard,
    "small_multiples": _small_multiples,
    "hops": _hops,
}


#: Page sizes for saved charts: the drawing size in SVG units and the
#: physical size the file declares (None: plain pixels).  Text keeps its
#: size in drawing units, so a bigger page gives the names more room (A3
#: holds what A4 must wrap) and prints at a readable size: 11 units is
#: 8 pt on A4 and A3, 13 pt on a 16:9 slide.
PAGES: dict[str, tuple[int, int, tuple[str, str] | None]] = {
    "screen": (WIDTH, HEIGHT, None),
    "slide": (800, 450, ("338.67mm", "190.5mm")),
    "a4": (1123, 794, ("297mm", "210mm")),
    "a3": (1587, 1123, ("420mm", "297mm")),
}


def render(spec: ChartSpec, *, width: int = WIDTH, height: int = HEIGHT,
           page: str | None = None, background: str = "#ffffff",
           text_colour: str = INK, id_prefix: str = "",
           animated: bool = False) -> str:
    """One ChartSpec as a complete SVG document.

    `animated` groups the data into steps, or behind a clip to sweep, for a
    page whose script plays them (`story_html`); as it stands the drawing is
    the finished chart either way.

    `page` (a `PAGES` name) sets the size, overriding `width` and `height`.
    No label is ever shortened: names wrap onto more lines, and a treemap
    cell too small for its name is numbered and named in a footnote.
    `id_prefix` makes the pattern ids unique when several charts are inlined
    in one HTML page (the report): repeated ids are invalid there."""
    # money in the spec's currency (`provenance["currency"]`, else the
    # caller's), for every tick, bar label and reading
    token = _ANIMATED.set(animated)
    try:
        with currency(spec.provenance.get("currency")):
            return _render(spec, width=width, height=height, page=page,
                           background=background, text_colour=text_colour,
                           id_prefix=id_prefix)
    finally:
        _ANIMATED.reset(token)


def _render(spec: ChartSpec, *, width: int, height: int, page: str | None,
            background: str, text_colour: str, id_prefix: str) -> str:
    physical: tuple[str, str] | None = None
    if page is not None:
        if page not in PAGES:
            raise ValueError(f"unknown page {page!r}; known pages: "
                             f"{', '.join(PAGES)}")
        width, height, physical = PAGES[page]
    size = (f"width='{physical[0]}' height='{physical[1]}'" if physical
            else f"width='{width}' height='{height}'")
    title = _wrap(spec.title, width - 2 * PAD, size=15)
    # a saved picture cannot be clicked
    static = (spec.subtitle or "").replace("; click a cell to locate", "")
    subtitle = _wrap(static, width - 2 * PAD) if static else []
    body: list[str] = [
        f"<svg xmlns='http://www.w3.org/2000/svg' {size} "
        f"viewBox='0 0 {width} {height}' "
        f"role='img' aria-label='{_esc(_aria_label(spec))}'>",
        f"<rect width='{width}' height='{height}' fill='{background}'/>",
        _lines(width / 2, 22, title, size=15, anchor="middle", weight="600",
               colour=text_colour, step=19),
        *_cause_defs(),
    ]
    sub_y = 22 + 19 * (len(title) - 1) + 17
    if subtitle:
        body.append(_lines(width / 2, sub_y, subtitle, anchor="middle", colour=MUTED))
    top = sub_y + LINE_H * (len(subtitle) - 1) + 9.0 if subtitle else sub_y - 8.0
    top = max(top, float(TITLE_H))
    if not spec.series and not spec.annotations and not spec.facets and spec.caption:
        # nothing to draw: say why where the plot would be, not in small
        # print under an empty frame (an empty chart read as a broken one)
        reason = _wrap(spec.caption, min(width - 2 * PAD, 560), size=14)
        middle = (top + height) / 2 - 10 * (len(reason) - 1)
        body.append(_lines(width / 2, middle, reason, size=14, anchor="middle",
                           colour=MUTED, step=20))
        body.append("</svg>")
        return _prefixed("\n".join(body), id_prefix)
    x = float(PAD)
    for label, fill in _key(spec):
        w = 18 + _width(label) + 14
        if x + w > width - PAD and x > PAD:
            x, top = float(PAD), top + KEY_H
        body.append(_swatch(x, top, fill, text_colour))
        body.append(_text(x + 18, top + 13, label, size=11, colour=text_colour))
        x += w
    if _key(spec):
        top += KEY_H
    caption = _wrap(spec.caption, width - 2 * PAD) if spec.caption else []
    bottom = height - CAPTION_H - LINE_H * max(0, len(caption) - 1)
    area = _Box(PAD, top + 4, width - PAD, bottom)
    renderer = _RENDERERS.get(spec.kind)
    drawn = renderer(spec, area) if renderer is not None else []
    if _ANIMATED.get():
        from raptor.api.insight.playback import motion
        drawn = _sweepable(drawn, motion(spec) == "sweep")
    body.extend(drawn)
    if caption:
        body.append(_lines(PAD, height - 9 - LINE_H * (len(caption) - 1), caption,
                           colour=text_colour))
    body.append("</svg>")
    return _prefixed("\n".join(body), id_prefix)


def _prefixed(svg: str, id_prefix: str) -> str:
    """Pattern ids made unique for a page holding several charts."""
    if id_prefix:
        svg = svg.replace("id='pat-", f"id='{id_prefix}pat-").replace(
            "url(#pat-", f"url(#{id_prefix}pat-")
    return svg


def write(spec: ChartSpec, path: str | Any, *, page: str | None = None) -> str:
    """Write the SVG (at a `PAGES` size when `page` is given) and return
    the path as text."""
    text = render(spec, page=page)
    atomic_write_text(path, text)
    return str(path)
