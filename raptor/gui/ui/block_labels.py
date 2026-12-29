"""What the canvas writes under a block's name.

Raptor 7 draws nothing there; the two `F=…` / `R=…` lines were this
product's own addition, and they printed the distribution's FIRST PARAMETER
rather than a mean -- right by accident for an exponential law, wrong for a
lognormal, Weibull, normal or triangular one.

The numbers here come from the engine's own mean (`distro_mean`) and its new
companion `distro_sigma`, so a label can never disagree with the run.

A phased block has a different law per phase: its per-phase entry is a
stress multiplier that the engine divides the failure time by
("PMTimeLeft < FailTimeLeft/stress"), and a phase can
also cut the block or link it. `phase` selects which one the canvas shows;
`-1` is the model's own (unphased) law.
"""
from __future__ import annotations

import html
import math
from collections.abc import Callable
from functools import lru_cache

#: Label modes, in menu order. `off` is the clean canvas.
MODES: tuple[tuple[str, str], ...] = (
    ("mean", "Mean"),
    ("spread", "Mean ± σ"),
    ("rate", "Failure rate"),
    ("off", "Off"),
)

DEFAULT_MODE = "mean"

#: The phase entry meaning "the block is cut in this phase" (`C`) and
#: "linked" (`L`); see `set_element_phasing`.
_CUT, _LINK = "C", "L"


def mode_label(mode: str) -> str:
    """The menu label for a mode key ('mean' -> 'Mean')."""
    return dict(MODES).get(mode, dict(MODES)[DEFAULT_MODE])


def engineering(value: float) -> str:
    """A number a reader can scan: 1,200 / 0.0123 / 8.33e-4.

    Not fixed decimals -- a repair mean of 0.0123 h under a failure mean of
    1,200 h has to fit the same two lines.
    """
    if value is None or not math.isfinite(value):
        return "—"
    # The size is judged as it is shown: 9999.6 has four figures as 10,000.
    a = abs(float(f"{value:.4g}"))
    if a != 0.0 and (a < 1e-3 or a >= 1e6):
        return f"{value:.3g}"
    if a >= 1e4:           # `.4g` turns to "2.6e+05" here
        return f"{float(f'{value:.4g}'):,.0f}"
    return f"{value:,.4g}"


def node_badge(node, incoming: int, phase: int = -1,
               word: Callable[[str], str] = str) -> str:
    """The text inside a connect node: "2/3" when two of three incoming
    paths must be good, "" for one path or a k that makes no sense yet.

    A phased node's own k is not what any phase uses (#793), so the badge
    gives the k of the `phase` the canvas shows, or says "k by phase".
    `word` is the canvas's translation; the SVG, which needs no Qt, is in
    English."""
    k = node.good_paths
    phases = list(node.phase or []) if node.uses_phasing else []
    if phases and incoming > 1:
        if 0 <= phase < len(phases):
            k = phases[phase]
            if k < 1:
                # two words take two lines in the circle
                return word("cut" if k < 0 else "linked").replace(" ", "\n", 1)
        elif len(set(phases)) == 1 and phases[0] >= 1:
            k = phases[0]
        else:
            return word("k by\nphase")
    return f"{k}/{incoming}" if incoming > 1 and 1 <= k <= incoming else ""


def node_phase_tip(node, word: Callable[[str], str] = str) -> str:
    """The hover line that gives a phased node's need in every phase."""
    if not node.uses_phasing or not node.phase:
        return ""
    shown = ", ".join(
        f"P{i + 1} " + (word("cut") if k < 0 else word("linked") if k == 0
                        else f"k={k}")
        for i, k in enumerate(node.phase))
    return word("Per-phase: {phases}").format(phases=shown)


def _params_key(params: list[float]) -> tuple[float, ...]:
    """A hashable copy of a distribution's parameter list."""
    return tuple(float(p) for p in params)


@lru_cache(maxsize=8192)
def _mean_cached(code: int, params: tuple[float, ...]) -> float | None:
    from raptor.core.engine.dependency import distro_mean

    try:
        value = float(distro_mean(code, list(params)))
    except Exception:                                  # noqa: BLE001
        return None
    # 12345.678x are the engine's "Murphy" sentinels for a shape that has no
    # mean (see `distro_mean`); printing them would be nonsense.
    if not math.isfinite(value) or 12345.0 < value < 12346.0:
        return None
    return value


def _mean_of(code: int, params: list[float]) -> float | None:
    """The distribution's mean, cached across blocks with the same law.

    A large drawing repeats a handful of distributions many times; the
    canvas asked `distro_mean` once per block per build.
    """
    return _mean_cached(int(code), _params_key(params))


@lru_cache(maxsize=8192)
def _sigma_cached(code: int, params: tuple[float, ...]) -> float | None:
    from raptor.core.distro_rules import distro_sigma

    try:
        value = distro_sigma(code, list(params))
    except Exception:                                  # noqa: BLE001
        return None
    return value if value is not None and math.isfinite(value) else None


def _sigma_of(code: int, params: list[float]) -> float | None:
    return _sigma_cached(int(code), _params_key(params))


def _phase_entry(block, phase: int) -> tuple[str, float] | None:
    """`(type, stress)` of a phased block's entry for `phase`, or None."""
    if not getattr(block, "uses_phasing", False) or phase < 0:
        return None
    types = list(getattr(block, "phase_type", []) or [])
    values = list(getattr(block, "phase_value", []) or [])
    if phase >= len(types):
        return None
    stress = values[phase] if phase < len(values) else 1.0
    return str(types[phase] or "A"), float(stress)


def _stats(block, phase: int):
    """The five values a label and its tooltip both need.

    One pass, so `describe()` cannot disagree with `sublabel()` /
    `tooltip()` by drifting from a second copy of this arithmetic.
    """
    return (_phase_entry(block, phase),
            _mean_of(block.fail_distro, block.fail_values),
            _mean_of(block.repair_distro, block.repair_values),
            _sigma_of(block.fail_distro, block.fail_values),
            _sigma_of(block.repair_distro, block.repair_values))


def _label_lines(block, mode: str, phase: int, units: str,
                 stats: tuple) -> list[str]:
    if mode not in dict(MODES) or mode == "off":
        return []
    entry, fail_mean, repair_mean, fail_sigma, repair_sigma = stats
    unit = f" {units}" if units else ""
    if entry is not None and entry[0] == _CUT:
        return ["cut in this phase"]
    if entry is not None and entry[0] == _LINK:
        # bypassed, so its failures do not count: no MTTF here. (It still
        # ages at the cell's stress, as in Raptor 7.)
        return ["linked in this phase"]
    shown_fail_mean = fail_mean
    shown_fail_sigma = fail_sigma
    if entry is not None and entry[1] > 0.0:
        # Higher stress shortens the life: the engine divides by it.
        if shown_fail_mean is not None:
            shown_fail_mean = shown_fail_mean / entry[1]
        if shown_fail_sigma is not None:
            shown_fail_sigma = shown_fail_sigma / entry[1]

    if mode == "mean":
        return _mean_lines(shown_fail_mean, repair_mean, unit)
    if mode == "spread":
        return _spread_lines(shown_fail_mean, shown_fail_sigma,
                             repair_mean, repair_sigma, unit)
    if mode == "rate":
        return _rate_lines(shown_fail_mean, repair_mean, _per(units))
    return []


def _tooltip_text(block, phase: int, units: str, stats: tuple) -> str:
    _entry, fail_mean, repair_mean, fail_sigma, repair_sigma = stats
    unit = f" {units}" if units else ""
    out = [f"Failure mean {engineering(fail_mean)}{unit}"
           + (f" ± {engineering(fail_sigma)}{unit}"
              if fail_sigma is not None else ""),
           f"Repair mean {engineering(repair_mean)}{unit}"
           + (f" ± {engineering(repair_sigma)}{unit}"
              if repair_sigma is not None else "")]
    if fail_mean:
        out.append(f"Failure rate {engineering(1.0 / fail_mean)}{_per(units)}")
    if repair_mean:
        out.append(f"Repair rate {engineering(1.0 / repair_mean)}{_per(units)}")
    if getattr(block, "uses_phasing", False):
        types = list(getattr(block, "phase_type", []) or [])
        values = list(getattr(block, "phase_value", []) or [])
        if types:
            shown = ", ".join(
                f"P{i + 1} {t}"
                + (" (cut)" if t == _CUT else " (linked)" if t == _LINK
                   else f" stress {engineering(v)}")
                for i, (t, v) in enumerate(zip(types, values)))
            out.append(f"Per-phase: {shown}")
            if phase >= 0 and phase < len(types):
                out.append(f"Canvas is showing phase {phase + 1}")
    return "\n".join(out)


def sublabel(block, *, mode: str = DEFAULT_MODE, phase: int = -1,
             units: str = "") -> list[str]:
    """The lines to draw under *block*'s name (empty for mode 'off').

    At most two short lines, because the block is small: the failure side
    first, the repair side second, in the order the `F`/`R` pair used.
    """
    return _label_lines(block, mode, phase, units, _stats(block, phase))


def _mean_lines(fail_mean, repair_mean, unit: str) -> list[str]:
    lines: list[str] = []
    if fail_mean is not None:
        lines.append(f"MTTF {engineering(fail_mean)}{unit}")
    if repair_mean is not None:
        lines.append(f"MTTR {engineering(repair_mean)}{unit}")
    return lines


def _spread_lines(fail_mean, fail_sigma, repair_mean, repair_sigma,
                  unit: str) -> list[str]:
    lines: list[str] = []
    if fail_mean is not None:
        lines.append(
            f"{engineering(fail_mean)} ± {engineering(fail_sigma)}{unit}"
            if fail_sigma is not None else
            f"{engineering(fail_mean)}{unit}")
    if repair_mean is not None:
        lines.append(
            f"{engineering(repair_mean)} ± {engineering(repair_sigma)}{unit}"
            if repair_sigma is not None else
            f"{engineering(repair_mean)}{unit}")
    return lines


#: Units with a short form a reader knows; any other is written out.
_SHORT_UNITS = {"hour": "h", "day": "d", "minute": "min", "second": "s",
                "year": "yr"}


def _per(units: str) -> str:
    """What a rate is per, in the model's own unit: "/h", "/cycles". A run
    is not always measured in time, so "/h" cannot be assumed."""
    text = units.strip()
    if not text:
        return ""
    return "/" + _SHORT_UNITS.get(text.lower().removesuffix("s"), text)


def _rate_lines(fail_mean, repair_mean, per: str) -> list[str]:
    lines: list[str] = []
    if fail_mean is not None and fail_mean > 0.0:
        lines.append(f"λ {engineering(1.0 / fail_mean)}{per}")
    if repair_mean is not None and repair_mean > 0.0:
        lines.append(f"μ {engineering(1.0 / repair_mean)}{per}")
    return lines


def tooltip(block, *, mode: str = DEFAULT_MODE, phase: int = -1,
            units: str = "") -> str:
    """The full story for the block's own hover text.

    Independent of `mode`, so choosing Off loses nothing: the numbers a
    label would show, the spread behind them, the rates, and any per-phase
    entry.
    """
    return _tooltip_text(block, phase, units, _stats(block, phase))


def describe(block, *, mode: str = DEFAULT_MODE, phase: int = -1,
             units: str = "") -> tuple[list[str], str]:
    """Both the canvas sub-label lines and the hover text, computed once.

    `sublabel()` and `tooltip()` each call the distribution mean/sigma
    functions. The canvas used to call both for every block on every level
    build, doubling that work; this is the one-pass entry point.
    """
    stats = _stats(block, phase)
    return (_label_lines(block, mode, phase, units, stats),
            _tooltip_text(block, phase, units, stats))


@lru_cache(maxsize=4096)
def _sublabel_html_cached(lines: tuple[str, ...]) -> str:
    if not lines:
        return ""
    body = "<br>".join(html.escape(line) for line in lines)
    return f"<div style='font-size:7pt'>{body}</div>"


def sublabel_html(lines: list[str]) -> str:
    """The two lines as the HTML fragment the item renders."""
    return _sublabel_html_cached(tuple(lines))
