"""A count with its noun in the right number: "1 run", "200 runs".

The GUI used to write "200 run(s)"; one rule replaces every such phrase.
Pure (no Qt), so status-bar wording can be tested without a window.
"""
from __future__ import annotations


def plural(n: int, one: str, many: str | None = None) -> str:
    """*n* followed by *one* when *n* is 1, otherwise *many* (default
    *one* + "s"). Thousands are separated: "1,000 runs"."""
    return f"{n:,} {one if n == 1 else (many or one + 's')}"
