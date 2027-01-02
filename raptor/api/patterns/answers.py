"""What the user tells a pattern. Every number is kept as the text that was
typed, so a saved rate (`@Name`) or a formula stays linked."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from raptor.core.fileio.rbdlib import D_EXPO, D_FIXED, D_LOGNORM
from raptor.core.patterns import COMMON_CAUSE, FAULT_ISOLATION, KINDS

#: The most blocks one pattern may hold.
MAX_MEMBERS = 200


class PatternError(ValueError):
    """The pattern cannot be read or placed; the text says why."""


@dataclass
class Law:
    """A distribution: its code and its parameters as typed."""
    code: int
    params: list[str]
    #: an empirical law's data, which is kept as it is
    points: tuple[float, ...] = ()


def time_law(mean: str, sd: str) -> Law:
    """A time of `mean`, give or take `sd`: lognormal, or fixed for 0."""
    try:
        fixed = float(sd or 0) == 0
    except ValueError:
        fixed = False
    return Law(D_FIXED, [mean]) if fixed else Law(D_LOGNORM, [mean, sd])


@dataclass
class Member:
    """One section or unit. `id` is None for a block still to be made."""
    name: str
    life: Law
    repair: Law
    flow: str = ""
    id: int | None = None
    pm: bool = False
    pm_every: str = ""
    #: how much of the first interval has passed when a run starts
    pm_elapsed: str = "0"
    pm_time: Law = field(default_factory=lambda: Law(D_FIXED, ["0"]))
    #: False when a trigger starts the maintenance: it is kept as it is.
    pm_editable: bool = True
    #: False when the flow is the sum of several links: kept as it is.
    flow_editable: bool = True
    #: what the hand figure does not cover ("limited spares"), if anything
    extras: tuple[str, ...] = ()
    #: why a beta factor cannot be used on it, if it cannot
    exposure: str = ""


@dataclass
class Answers:
    kind: str
    members: list[Member]
    #: the flow that reaches the pattern
    upstream: str = "100"
    #: "flow": member flows are amounts; "share": per cent of `upstream`
    flow_as: str = "flow"
    # -- fault isolation
    isolate: str = "4"
    isolate_sd: str = "1"
    second_feed: bool = False
    #: from the isolation until the second feed is on
    extra: str = "4"
    extra_sd: str = "1"
    # -- common cause
    needed: str = "1"
    cause: str = "event"          # or "beta"
    between: str = "100000"       # mean time between events
    beta: str = "5"               # per cent
    restore: str = "48"
    restore_sd: str = "12"
    # -- both
    #: how much of the pattern's life the quick simulation covers
    span: str = ""
    own_hierarchy: bool = True
    #: names for new blocks, and for the node after each new section: the
    #: number comes after them
    block_prefix: str = ""
    node_prefix: str = "Load"

    def scalars(self) -> dict[str, Any]:
        """The answers the model itself does not hold."""
        out = asdict(self)
        for name in ("kind", "members"):
            out.pop(name)
        return out


_SCALARS = {name: type(value) for name, value in
            Answers(FAULT_ISOLATION, []).scalars().items()}


def with_scalars(answers: Answers, stored: dict[str, Any]) -> Answers:
    """`answers` with the stored ones of the right type; the rest stay."""
    for name, kind in _SCALARS.items():
        if isinstance(stored.get(name), kind):
            setattr(answers, name, stored[name])
    return answers


def shares_of(total: int, count: int) -> list[int]:
    """`total` in `count` whole parts that differ by at most 1."""
    low, extra = divmod(total, count)
    return [low + (i < extra) for i in range(count)]


def new_answers(kind: str, count: int | None = None, *, upstream: int = 100,
                name: str | None = None) -> Answers:
    """Starting answers for a pattern made from new blocks."""
    if kind not in KINDS:
        raise PatternError(f"unknown pattern {kind!r}; use {' or '.join(KINDS)}")
    fault = kind == FAULT_ISOLATION
    count = count if count is not None else (4 if fault else 2)
    if not 2 <= count <= MAX_MEMBERS:
        raise PatternError(
            f"a pattern can hold from 2 to {MAX_MEMBERS} blocks")
    name = name or ("Section" if fault else "Unit")
    flows = shares_of(upstream, count) if fault else [upstream] * count
    return Answers(kind, block_prefix=name, members=[
        Member(f"{name}_{i + 1}",
               Law(D_EXPO, ["50000" if fault else "5000"]),
               time_law("48", "24" if fault else "12"), str(flows[i]))
        for i in range(count)], upstream=str(upstream))


def more_members(answers: Answers, count: int) -> None:
    """Make `answers` hold `count` members: the last one again, or fewer."""
    import copy
    import re
    members = answers.members
    del members[max(2, count):]
    taken = {m.name for m in members}
    while len(members) < count:
        last = members[-1]
        stem, number = re.fullmatch(r"(.*?)_?(\d*)", last.name).groups()  # type: ignore[union-attr]
        stem = answers.block_prefix or stem
        n = int(number or len(members)) + 1
        while f"{stem}_{n}" in taken:
            n += 1
        new = copy.deepcopy(last)
        new.id, new.name = None, f"{stem}_{n}"
        taken.add(new.name)
        members.append(new)


def rename_new(answers: Answers, prefix: str) -> None:
    """Name the blocks still to be made: `prefix` and their place."""
    answers.block_prefix = prefix
    for i, m in enumerate(answers.members, 1):
        if m.id is None:
            m.name = f"{prefix}_{i}"


__all__ = ["COMMON_CAUSE", "FAULT_ISOLATION", "MAX_MEMBERS", "Answers", "Law",
           "Member", "PatternError", "more_members", "new_answers",
           "rename_new", "shares_of", "time_law", "with_scalars"]
