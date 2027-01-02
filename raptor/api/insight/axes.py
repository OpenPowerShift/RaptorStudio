"""Axis ticks, tick labels and dot stacking shared by the result charts.

Pure functions (no painting), used by the Qt painter
(`raptor.gui.ui.chart_widget`) and the SVG renderer
(`raptor.render.charts_svg`) so both draw the same axes:
`nice_ticks` picks 1-2-5 steps, `tick_text` formats a tick so that
neighbouring ticks never print the same text, and `stack_dots` lays out a
Wilkinson dot plot (each dot at its own value, equal values stacked).
"""
from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any


def nice_ticks(low: float, high: float, count: int = 5) -> list[float]:
    """About `count` round tick values covering [low, high]."""
    if not (math.isfinite(low) and math.isfinite(high)):
        return []
    if high < low:
        low, high = high, low
    if high == low:
        return [low]
    raw = (high - low) / max(1, count)
    power = 10.0 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    first = math.ceil(low / step - 1e-9) * step
    # Rounded to the step's own precision, so 0.2 * 3 is 0.6, not
    # 0.6000000000000001.
    places = max(0, 2 - math.floor(math.log10(step)))
    ticks = []
    value = first
    while value <= high + step * 1e-9:
        ticks.append(0.0 if abs(value) < step * 1e-9 else round(value, places))
        value = first + step * len(ticks)
    return ticks


def nice_range(low: float, high: float, count: int = 5, *,
               share: bool = False) -> tuple[float, float]:
    """[low, high] widened to whole tick steps (so the axis ends on a tick).

    `share`: the values are fractions (availability, a share), so the axis
    never leaves 0..1. Every run at 100 % drew an axis to 101 %, and a
    spread of 6e-8 gave ticks at 8 decimals, so a spread under a thousandth
    of a point is drawn one point wide. A larger spread under one point is
    drawn to fit, with a tenth of it as margin: runs from 99.85 % to
    99.995 % were drawn on a 99 % to 100 % axis, all in its top sixth.
    Callers put the target in `low`..`high`, so it is always on the axis."""
    if share:
        low, high = max(0.0, min(low, 1.0)), max(0.0, min(high, 1.0))
        if 1e-5 <= high - low < 0.01:
            margin = 0.1 * (high - low)
            low, high = nice_range(max(0.0, low - margin), min(1.0, high + margin), count)
            return max(0.0, low), min(1.0, high)
        if high - low < 0.01:
            middle = (low + high) / 2
            low, high = middle - 0.005, middle + 0.005
            if high > 1.0:
                low, high = 0.99, 1.0
            elif low < 0.0:
                low, high = 0.0, 0.01
        low, high = nice_range(low, high, count)
        return max(0.0, low), min(1.0, high)
    if high <= low:
        pad = abs(low) * 0.01 or 1.0
        return low - pad, high + pad
    ticks = nice_ticks(low, high, count)
    if len(ticks) < 2:
        return low, high
    step = ticks[1] - ticks[0]
    places = max(0, 2 - math.floor(math.log10(step)))
    return (round(math.floor(low / step + 1e-9) * step, places),
            round(math.ceil(high / step - 1e-9) * step, places))


def log_ticks(low: float, high: float) -> list[float]:
    """Round ticks (1, 2, 5 x a power of ten; only powers past four
    decades) between `low` and `high`, both above 0."""
    low, high = max(low, 1e-12), max(high, low * 10)
    decades = range(math.floor(math.log10(low)), math.ceil(math.log10(high)) + 1)
    steps = (1, 2, 5) if len(decades) <= 4 else (1,)
    ticks = [m * 10.0 ** k for k in decades for m in steps
             if low <= m * 10.0 ** k <= high]
    return ticks if len(ticks) >= 2 else sorted({low, high})


def _step_decimals(step: float) -> int:
    """Decimals needed to print values `step` apart without repeating."""
    mantissa = round(step / 10 ** math.floor(math.log10(step)), 6)
    return max(0, min(8, -math.floor(math.log10(step))
                      + (1 if mantissa == 2.5 else 0)))


def tick_text(value: float, ticks: Sequence[float], *, percent: bool = False,
              suffix: str = "", fmt: str = "") -> str:
    """A tick label with just enough decimals to tell neighbours apart.

    `fmt` is a chart's value format (see `format_value`); ``"percent"`` is
    the same as ``percent=True``."""
    if fmt == "percent":
        percent = True
    elif fmt == "money":
        return _money(value, step=abs(ticks[1] - ticks[0]) if len(ticks) > 1
                      else abs(value))
    scale = 100.0 if percent else 1.0
    step = (abs(ticks[1] - ticks[0]) if len(ticks) > 1 else abs(value) or 1.0)
    step *= scale
    decimals = _step_decimals(step)
    shown = value * scale
    if abs(shown) >= 10_000 and decimals == 0:
        text = f"{shown:,.0f}"
    else:
        text = f"{shown:.{decimals}f}"
    return text + (" %" if percent else suffix)


#: The currency money is printed in, for the chart or Story being built or
#: drawn (`currency`).  A context variable, not an argument, because money
#: reaches captions, ticks and bar labels through dozens of builders.
_CURRENCY: ContextVar[str] = ContextVar("raptor_currency", default="$")


@contextmanager
def currency(symbol: str | None) -> Iterator[str]:
    """Print money in `symbol` ("$", "€", "AUD") inside the block.

    `None` or "" keeps the current one.  Callers set it around building a
    `ChartSpec` (captions) and around drawing one (ticks, labels), from the
    model's `currency` or the spec's ``provenance["currency"]``."""
    token = _CURRENCY.set(symbol) if symbol else None
    try:
        yield _CURRENCY.get()
    finally:
        if token is not None:
            _CURRENCY.reset(token)


def current_currency() -> str:
    """The currency money is printed in here (default "$")."""
    return _CURRENCY.get()


def with_currency(text: str, symbol: str | None = None) -> str:
    """`text` (an amount) with the currency in front: "$4.56M", "-€12k",
    "AUD 1,234" (a code that ends in a letter gets a space)."""
    sym = _CURRENCY.get() if symbol is None else symbol
    if not sym:
        return text
    gap = " " if sym[-1].isalpha() else ""
    if text.startswith("-"):
        return f"-{sym}{gap}{text[1:]}"
    return f"{sym}{gap}{text}"


def _money(value: float, step: float | None = None) -> str:
    """$1,234 / $12.3k / $4.56M: short enough for a tick or a bar label,
    in the current currency."""
    return with_currency(compact(value, step))


def compact(value: float, step: float | None = None) -> str:
    """1,234 / 12.3k / 4.56M with no unit: for money (see `_money`) and for
    any large quantity, such as a Sankey's flow × time.

    With `step`, the unit must be able to show neighbouring ticks apart:
    three decimals of M are 1,000 apart, so a $30 span around $3,004,700
    prints whole units ("3,004,690" and "3,004,700"), not the same "3M"."""
    size = abs(value)
    for limit, unit in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
        if size < limit:
            continue
        if step is not None and 0 < step < limit / 1000:
            break           # finer than this unit's three decimals
        scaled = value / limit
        places = 0
        if step is not None and step > 0:
            ratio = step / limit
            places = max(0, len(f"{ratio:.3f}".rstrip("0").split(".")[-1]))
            places = min(3, places)
        elif abs(scaled) < 100:
            places = 1 if abs(scaled) >= 10 else 2
        text = f"{scaled:,.{places}f}"
        if step is not None and "." in text:
            text = text.rstrip("0").rstrip(".")
        return f"{text}{unit}"
    if step is not None and step > 0:
        return f"{value:,.{_step_decimals(step)}f}"
    return f"{value:,.0f}" if size >= 10 or value == 0 else f"{value:.3g}"


#: below this many percent a share is printed as "< 0.01 %", never as
#: 4.73e-09 %: a number that small only says "almost none"
SMALLEST_PERCENT = 0.01


def pct(fraction: float, digits: int = 3) -> str:
    """A fraction as a percentage for people: ``0.4381`` -> ``43.8 %``, a
    tiny non-zero share -> ``< 0.01 %``, never scientific notation."""
    value = 100.0 * float(fraction)
    if value != value:  # NaN
        return "— %"
    if 0 < abs(value) < SMALLEST_PERCENT:
        return f"{'−' if value < 0 else ''}< {SMALLEST_PERCENT:g} %"
    return f"{value:.{digits}g} %"


#: Most decimals chart text gives a percentage (C12)
_MOST_DECIMALS = 6


def _sig_decimals(value: float, digits: int) -> int:
    """Decimals that give `value` (in percent) `digits` significant figures."""
    if value == 0:
        return 0
    return max(0, digits - 1 - math.floor(math.log10(abs(value))))


def interval_decimals(half_width: float) -> int:
    """Decimals a percentage gets beside a ± of `half_width` points: its
    first significant digit, so "99.7991 % ± 0.032" prints "99.80 % ±
    0.03" and never claims more than the interval supports."""
    if not half_width or half_width != half_width or half_width <= 0:
        return 1
    return min(_MOST_DECIMALS, max(0, -math.floor(math.log10(half_width))))


def pct_sig(fraction: float, *, half_width: float | None = None,
            among: Sequence[float] = (), digits: int = 3) -> str:
    """A fraction as a percentage for chart text, the one precision rule
    (C12): `digits` significant figures, with trailing zeros kept ("99.0 %",
    not "99 %" beside "100 %"); with `half_width` (the ± in fractions, e.g.
    2 standard errors) the decimals that interval supports instead; and with
    `among` (the values it is printed beside) more digits until it cannot
    read the same as a different one of them ("99.7 %, 99.7 %" for 99.71
    and 99.66). A tiny non-zero share is "< 0.01 %" as `pct` gives it."""
    value = 100.0 * float(fraction)
    if value != value:  # NaN
        return "— %"
    if 0 < abs(value) < SMALLEST_PERCENT:
        return pct(fraction)
    if half_width is not None and half_width > 0:
        places = interval_decimals(100.0 * float(half_width))
        return f"{value:.{places}f} %"
    places = _sig_decimals(value, digits)
    others = [100.0 * float(v) for v in among]
    while places < _MOST_DECIMALS and any(
            abs(other - value) > 1e-12
            and f"{other:.{max(places, _sig_decimals(other, digits))}f}"
            == f"{value:.{places}f}" for other in others):
        places += 1
    return f"{value:.{places}f} %"


def pct_sigs(fractions: Sequence[float], digits: int = 3) -> list[str]:
    """`pct_sig` for values printed together: each told apart from the rest,
    and all to the same decimals ("98.56 %, 98.70 %", not "98.56 %, 98.7 %")."""
    values = [float(v) for v in fractions]
    texts = [pct_sig(v, among=values, digits=digits) for v in values]
    places = max((len(t.split(" ")[0].partition(".")[2]) for t in texts
                  if not t.startswith(("<", "−<", "—"))), default=0)
    return [t if t.startswith(("<", "−<", "—")) else f"{100.0 * v:.{places}f} %"
            for v, t in zip(values, texts, strict=True)]


def format_value(value: float, fmt: str = "", digits: int = 4) -> str:
    """One value as a chart prints it beside a mark.

    ``percent`` for fractions (0.9934 -> ``99.34 %``), ``money`` for costs
    (``$1.8M``, in the current `currency`), ``count`` for whole numbers,
    anything else six significant digits."""
    if fmt == "percent":
        return pct(value, digits)
    if fmt == "money":
        return _money(value)
    if fmt == "count":
        return f"{value:,.0f}" if abs(value - round(value)) < 1e-9 \
            else f"{value:,.3g}"
    return f"{value:,.{max(digits, 4)}g}"


def ribbon_coverage(intervals: Any, n: int, t0: float, t1: float) -> list[float]:
    """Time share of each of `n` pixel columns covered by `intervals`.

    Sub-pixel outages contribute their true fraction instead of being
    widened to a pixel, and overlapping slivers in one column add up (a
    column can never be more than fully covered). The window and the saved
    drawing both colour their ribbons with it."""
    cov = [0.0] * n
    span = t1 - t0
    if span <= 0:
        return cov
    for pair in intervals or []:
        try:
            a, b = float(pair[0]), float(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        a, b = max(a, t0), min(b, t1)
        if b <= a:
            continue
        lo = (a - t0) / span * n
        hi = (b - t0) / span * n
        i0 = max(0, min(n - 1, int(lo)))
        i1 = max(0, min(n - 1, math.ceil(hi) - 1))
        if i0 == i1:
            cov[i0] = min(1.0, cov[i0] + hi - lo)
            continue
        cov[i0] = min(1.0, cov[i0] + (i0 + 1 - lo))
        for j in range(i0 + 1, i1):
            cov[j] = 1.0
        cov[i1] = min(1.0, cov[i1] + (hi - i1))
    return cov


def stack_dots(xs: Sequence[float], diameter: float) -> list[tuple[float, int]]:
    """Wilkinson dot plot: (x, level) for each input x, in input order.

    Dots closer than one diameter share a column (placed at the column's
    first dot) and stack upward, level 0 at the baseline.
    """
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    out: list[tuple[float, int]] = [(0.0, 0)] * len(xs)
    column_x: float | None = None
    level = 0
    for i in order:
        x = float(xs[i])
        if column_x is None or x - column_x >= diameter:
            column_x, level = x, 0
        else:
            level += 1
        out[i] = (column_x, level)
    return out


def fit_dots(xs: Sequence[float], height: float, *, largest: float = 36.0,
             smallest: float = 4.0) -> tuple[float, list[tuple[float, int]]]:
    """The largest dot diameter (at most `largest`) whose stacks fit
    `height`, and the stacking at that size.

    A fixed small dot left a few values as one row along the axis with the
    rest of the plot empty; sizing to the height lets a handful of dots read
    as a shape, and still shrinks when there are many."""
    diameter = max(smallest, min(largest, height))
    while True:
        levels = stack_dots(xs, diameter)
        tallest = max((level for _x, level in levels), default=0) + 1
        if tallest * diameter <= height or diameter <= smallest:
            return diameter, levels
        diameter = max(smallest, diameter * 0.9)


def fit_dots_shared(rows: Sequence[Sequence[float]], height: float, *,
                    largest: float = 36.0, smallest: float = 4.0,
                    ) -> tuple[float, list[list[tuple[float, int]]]]:
    """One dot diameter for several rows: the smallest that every row's own
    fit needs, so a row piled on one value does not draw smaller dots than
    its neighbours. Returns the diameter and each row's stacking at it."""
    if not rows:
        return max(smallest, min(largest, height)), []
    diameter = min(fit_dots(xs, height, largest=largest, smallest=smallest)[0]
                   for xs in rows)
    return diameter, [stack_dots(xs, diameter) for xs in rows]


#: Below this many periods a year-by-year chart draws one box per period:
#: a line through two or three medians reads as a trend that is not there.
FAN_LINE_MIN = 4


def period_axis(n: int) -> tuple[tuple[float, float], list[float]]:
    """The x range and whole-number ticks of a period-by-period chart."""
    if n < FAN_LINE_MIN:
        return (0.5, n + 0.5), [float(i) for i in range(1, n + 1)]
    ticks = [t for t in nice_ticks(1, n, min(n, 8)) if float(t).is_integer()]
    return (1.0, float(n)), ticks or [1.0, float(n)]


def stack(row: dict[str, Any], parts: Sequence[dict[str, Any]]
          ) -> list[tuple[dict[str, Any], float, float]]:
    """(part, low, high) for each part of a stacked bar, away from zero: an
    income (a negative cost) goes below it."""
    out = []
    up = down = 0.0
    for part in parts:
        amount = float(row["parts"].get(part["key"]) or 0.0)
        if amount > 0:
            out.append((part, up, up + amount))
            up += amount
        elif amount < 0:
            out.append((part, down + amount, down))
            down += amount
    return out


def stack_range(rows: Sequence[dict[str, Any]]) -> tuple[float, float]:
    """The value axis of stacked bars: it always has zero on it."""
    ups = [sum(v for v in row["parts"].values() if v > 0) for row in rows]
    downs = [sum(v for v in row["parts"].values() if v < 0) for row in rows]
    return nice_range(min(0.0, *downs), max(0.0, *ups) or 1.0, 5)


#: (left, top, width, height) of a placed label, in drawing units
Rect = tuple[float, float, float, float]


def _overlaps(a: Rect, b: Rect) -> bool:
    return not (a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0]
                or a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1])


def place_labels(points: Sequence[tuple[float, float, float]],
                 sizes: Sequence[tuple[float, float]],
                 bounds: Rect) -> list[tuple[Rect, tuple[float, float] | None]]:
    """Put a label beside each point so that no two labels, and no label and
    another point's dot, overlap.

    ``points`` are (x, y, radius) and ``sizes`` each label's (width, height),
    in drawing units with y growing downward. Each point first tries the eight
    places around its dot; when all are taken it moves further out, and the
    result then carries a leader: the (x, y) on the label's edge to draw a line
    to the dot from. ``None`` means the label sits next to its dot. Points are
    placed in the order given, so pass the most important first. A label that
    fits nowhere is put above its dot regardless (its tooltip still names it).
    """
    left, top, width, height = bounds
    dots = [(x - r, y - r, 2 * r, 2 * r) for x, y, r in points]
    placed: list[Rect] = []
    out: list[tuple[Rect, tuple[float, float] | None]] = []
    for index, ((x, y, r), (w, h)) in enumerate(zip(points, sizes, strict=True)):
        chosen: Rect | None = None
        leader = False
        for ring in range(7):
            gap = r + 2 + ring * h
            # above, below, right, left, then the four corners
            for dx, dy in ((0, -1), (0, 1), (1, 0), (-1, 0),
                           (1, -1), (-1, -1), (1, 1), (-1, 1)):
                cx = x + dx * (gap + w / 2)
                cy = y + dy * (gap + h / 2)
                rect = (cx - w / 2, cy - h / 2, w, h)
                if (rect[0] < left or rect[1] < top or rect[0] + w > left + width
                        or rect[1] + h > top + height):
                    continue
                if any(_overlaps(rect, other) for other in placed):
                    continue
                if any(_overlaps(rect, dot) for j, dot in enumerate(dots) if j != index):
                    continue
                chosen, leader = rect, ring > 0
                break
            if chosen is not None:
                break
        if chosen is None:
            cx = min(max(left + w / 2, x), left + width - w / 2)
            chosen, leader = (cx - w / 2, max(top, y - r - 2 - h), w, h), False
        placed.append(chosen)
        end = None
        if leader:
            end = (min(max(x, chosen[0]), chosen[0] + chosen[2]),
                   min(max(y, chosen[1]), chosen[1] + chosen[3]))
        out.append((chosen, end))
    return out
