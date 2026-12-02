"""When may a caption name one item as "the largest"?

Every "X causes the largest share" / "X fails most often" caption, and the
sensitivity tornado's ``distinguishable`` flag, uses the one rule here, so
the product never calls a difference real in one place and noise in another.

The rule (two standard errors, as the Charts' "± 2 standard errors" bands):

* With a standard error for both values, the leader is clear of the runner-up
  only when ``lead >= LEAD_SE * sqrt(se1**2 + se2**2)`` (the gap is at least
  two combined standard errors; about 95 % for independent estimates).
* Whatever the standard errors, two values that print the same at the
  caption's precision are a tie: "20 %" and "20 %" have no largest.

Without standard errors only the printed-precision test applies, so a gap
the estimate cannot support may still be named; that is said plainly here
rather than guessed.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence

#: Standard errors a difference must clear to be called real.
LEAD_SE = 2.0

#: The rule in words, for payloads that carry a yes/no flag.
LEAD_RULE = ("a difference counts only when it is at least 2 combined "
             "standard errors (sqrt(se1² + se2²)) and the two values differ "
             "at the printed precision")


def clear_of_noise(gap: float, se: float | None) -> bool:
    """True when `gap` is at least `LEAD_SE` times `se` (None: no error
    known, so no statistical objection)."""
    if se is None or not math.isfinite(se):
        return True
    return abs(gap) >= LEAD_SE * se


def combined_se(se1: float | None, se2: float | None) -> float | None:
    """sqrt(se1² + se2²), or None unless both are known."""
    if se1 is None or se2 is None:
        return None
    return math.sqrt(float(se1) ** 2 + float(se2) ** 2)


def tied_with_top(items: Sequence[tuple[float, float | None]],
                  printed: Callable[[float], str]) -> list[int]:
    """Indices of the items (value, sem; largest first) a caption cannot
    tell apart from the first one, the first included.

    A single index means the first item may be named as the leader.  An item
    ties the first when the two print the same through `printed`, or when
    both have a standard error and the gap is under `LEAD_SE` combined
    standard errors."""
    if not items:
        return []
    top, top_se = items[0]
    shown = printed(top)
    out = [0]
    for index, (value, se) in enumerate(items[1:], start=1):
        if printed(value) == shown or not clear_of_noise(
                top - value, combined_se(top_se, se)):
            out.append(index)
    return out


def join_names(names: Sequence[str]) -> str:
    """"A", "A and B", "A, B and C"."""
    names = [str(name) for name in names]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]
