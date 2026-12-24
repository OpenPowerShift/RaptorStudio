"""Give blocks their own random-number streams (#292).

By default every block draws from one shared stream, System stream C
(203), as Raptor 7 does. That is statistically sound within a run. An
*independent* stream (1..110, one per entry of Raptor's seed table) gives a
block draws of its own, so editing one block does not shift every other
block's draws: paired comparisons are then less noisy.

There are only 110 independent streams, and the model's System streams
(A..K) already use some of the same seed-table entries. A block needs two
(failure and repair: one stream for both would reuse each uniform draw),
so a model has room for 49 blocks with streams of their own. The blocks
after that draw from System stream C, taking turns, as every block does by
default.

A pair is never given to two blocks. Raptor 7 (`IRunsim.mod`) gives each
block a generator of its own, seeded from its stream number, and so does
this engine (`driver.make_rng`): two blocks on one independent stream do
not take turns, they draw the *same* numbers, so equal blocks fail at the
same moments. Only a System stream is one generator that blocks share.
This module never hands out a negative (antithetic) stream either, which
is the mirror of its positive twin and so not independent of it.
"""
from __future__ import annotations

import copy
from collections.abc import Iterable
from typing import Any

from raptor.core.rng import FETCH_RAPTOR_SEED

#: Raptor 7's System streams A..K, used when a model does not say.
DEFAULT_SYS_STREAMS = (7, 8, 9, 10, 70, 71, 72, 73, 74, 75, 101)

#: The highest independent stream number (the seed table's size).
MAX_INDEPENDENT = len(FETCH_RAPTOR_SEED) - 1

#: Shared System streams are numbered from here (201 = A).
SYSTEM_BASE = 200

#: System stream C, which every block draws from by default: where a block
#: goes when no pair is left.
SHARED_STREAM = 203


def parse_sys_streams(text: str | None) -> tuple[int, ...]:
    """A SYSTEM_DATA `SysStreamsArray` cell, or Raptor 7's default."""
    parts = str(text or "").split()
    try:
        values = tuple(int(p) for p in parts)
    except ValueError:
        return DEFAULT_SYS_STREAMS
    return values or DEFAULT_SYS_STREAMS


def seed_entry(stream: int, sys_streams: Iterable[int]) -> int | None:
    """The seed-table entry a stream number draws from, or None.

    A System stream (201..) uses the entry its slot names; an independent
    stream uses its own number; the sign (antithetic) is ignored, because
    a stream and its mirror are not independent of each other.
    """
    stream = int(stream)
    if stream > SYSTEM_BASE:
        slots = list(sys_streams)
        index = stream - SYSTEM_BASE - 1
        return abs(slots[index]) if 0 <= index < len(slots) else None
    return abs(stream) or None


def free_streams(used: Iterable[int], sys_streams: Iterable[int]) -> list[int]:
    """Independent streams no System stream, block or event draws from."""
    sys_list = list(sys_streams)
    taken = {abs(s) for s in sys_list}
    for stream in used:
        entry = seed_entry(stream, sys_list)
        if entry is not None:
            taken.add(entry)
    return [n for n in range(1, MAX_INDEPENDENT + 1) if n not in taken]


def has_own_streams(fail: int, repair: int) -> bool:
    """True when a block already draws from two independent streams."""
    return 0 < int(fail) <= MAX_INDEPENDENT and \
        0 < int(repair) <= MAX_INDEPENDENT and int(fail) != int(repair)


def stream_pairs(sys_streams: Iterable[int]) -> list[tuple[int, int]]:
    """Every (failure, repair) pair of independent streams no System
    stream uses, in order: (1, 2), (3, 4), ... skipping the System ones."""
    free = free_streams((), sys_streams)
    return [(free[i], free[i + 1]) for i in range(0, len(free) - 1, 2)]


def capacity(sys_streams: Iterable[int]) -> int:
    """How many blocks can have streams no other block uses."""
    return len(stream_pairs(sys_streams))


def assign(count: int, in_use: Iterable[int],
           sys_streams: Iterable[int]) -> tuple[list[tuple[int, int]], int]:
    """`count` (failure, repair) pairs that nothing else draws from.

    `in_use` is every stream the model's blocks and events already draw
    from, on every hierarchy level. Once no unused pair is left the rest
    get the shared System stream. Returns (the pairs, how many of them are
    the shared stream).
    """
    sys_list = list(sys_streams)
    taken = {seed_entry(stream, sys_list) for stream in in_use}
    free = [pair for pair in stream_pairs(sys_list)
            if not taken.intersection(pair)]
    own = free[:max(count, 0)]
    shared = max(count, 0) - len(own)
    return own + [(SHARED_STREAM, SHARED_STREAM)] * shared, shared


def plan_all(blocks: list[tuple[int, int, int]], event_streams: Iterable[int],
             sys_streams: Iterable[int]) -> tuple[dict[int, tuple[int, int]], int]:
    """Streams that give every block its own pair.

    `blocks` is (block id, failure stream, repair stream). A block that
    already draws from two independent streams nobody else uses keeps
    them; every other block is given an unused pair, or the shared stream
    once they run out (`assign`). `event_streams` is every stream in use
    outside `blocks`. Returns ({block id: (failure, repair)}, how many of
    those are on the shared stream).
    """
    sys_list = list(sys_streams)
    counts: dict[int, int] = {}
    for _bid, f, r in blocks:
        for s in (f, r):
            e = seed_entry(s, sys_list)
            if e is not None:
                counts[e] = counts.get(e, 0) + 1
    for s in event_streams:
        e = seed_entry(s, sys_list)
        if e is not None:
            counts[e] = counts.get(e, 0) + 1
    sys_entries = {abs(s) for s in sys_list}
    keep: list[tuple[int, int, int]] = []
    change: list[tuple[int, int, int]] = []
    for bid, f, r in blocks:
        unique = (has_own_streams(f, r) and counts.get(abs(f)) == 1
                  and counts.get(abs(r)) == 1
                  and abs(f) not in sys_entries and abs(r) not in sys_entries)
        (keep if unique else change).append((bid, f, r))
    used = [s for _bid, f, r in keep for s in (f, r)] + list(event_streams)
    pairs, shared = assign(len(change), used, sys_list)
    plan = {bid: pair for (bid, _f, _r), pair in zip(change, pairs, strict=True)}
    return plan, shared


def _int(value: Any) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return 0


def streams_in_file(rbd: Any) -> list[int]:
    """Every stream the model's block and event rows name, on every level."""
    sections = getattr(rbd, "sections", None) or {}
    out: list[int] = []
    for section, columns in (("BLOCK_DATA", ("FStream", "RStream")),
                             ("EVENT_DATA", ("failStream",))):
        sec = sections.get(section)
        for row in (sec.rows if sec is not None else []):
            if _int(row.get("ID")) != 0:
                out += [_int(row.get(column)) for column in columns]
    return out


def separated_for_run(rbd: Any) -> Any:
    """The model a run simulates when its experiment says
    ``streams: separate`` (Run panel ▸ More options ▸ Streams, ``raptor run
    --block-streams separate``, MCP ``block_streams``).

    `rbd` itself when the experiment keeps the model's streams or every
    block already has its own; else a copy whose blocks have the streams
    `plan_all` gives them. Only the block rows are copied, and the model
    the user edits is never changed, so switching back gives the model's
    own (Raptor 7-matching) numbers again. Applying it twice changes
    nothing the second time.
    """
    from raptor.core import run_experiment
    experiment = getattr(rbd, "experiment", None)
    if not isinstance(experiment, dict) or \
            run_experiment.normalise(experiment)["streams"] != "separate":
        return rbd
    sections = getattr(rbd, "sections", {})
    block_sec = sections.get("BLOCK_DATA")
    if block_sec is None:
        return rbd
    sys_sec = sections.get("SYSTEM_DATA")
    sys_row = sys_sec.rows[0] if sys_sec is not None and sys_sec.rows else {}
    sys_streams = parse_sys_streams(sys_row.get("SysStreamsArray"))
    blocks = [(_int(r.get("ID")), _int(r.get("FStream")),
               _int(r.get("RStream")))
              for r in block_sec.rows if _int(r.get("ID")) != 0]
    event_sec = sections.get("EVENT_DATA")
    events = [_int(r.get("failStream"))
              for r in (event_sec.rows if event_sec is not None else [])]
    plan, _shared = plan_all(blocks, events, sys_streams)
    if not plan:
        return rbd
    out = copy.copy(rbd)
    out.sections = dict(sections)
    new_sec = copy.copy(block_sec)
    rows = []
    for row in block_sec.rows:
        pair = plan.get(_int(row.get("ID")))
        if pair is not None and _int(row.get("ID")) != 0:
            row = {**row, "FStream": str(pair[0]), "RStream": str(pair[1])}
        rows.append(row)
    new_sec.rows = rows
    out.sections["BLOCK_DATA"] = new_sec
    return out
