"""What `raptor.api.insight.attribution` needs beyond an event-log line to
say what holds the system down (#699): which down elements are enough to stop
the system, and what a block waits for after its pre-repair delay."""
from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from typing import Any

log = logging.getLogger(__name__)

Key = tuple[str, int]
_KIND = {"RBDBlock": "block", "RBDEvent": "event", "RBDNode": "node"}


class SystemPaths:
    """The diagram's k-of-n logic, asked one question: which element, in the
    order they went down, stopped the last path that was needed?

    The model is loaded at the first question, so a run that never goes down
    past its initiator costs nothing. A phased model has no answer (its links
    and k values change with the phase), nor has one that does not load.
    """

    def __init__(self, rbd: Any) -> None:
        self._rbd = rbd
        self._built = False
        self._end: Key | None = None
        self._out: dict[Key, list[Key]] = {}
        #: node -> how many of its inputs may be lost before it is down
        self._spare: dict[Key, int] = {}

    def _build(self) -> None:
        self._built = True
        rbd, self._rbd = self._rbd, None
        try:
            from raptor.core.engine.load import load_model
            model = load_model(rbd)
        except Exception:      # noqa: BLE001 - attribution has a rule without it
            log.info("no diagram for the outage holder", exc_info=True)
            return
        if model.phases:
            return
        inputs: dict[Key, int] = {}
        for link in model.links_by_id.values():
            source = _KIND.get(link.resolved_from_kind or link.connect_f_ref)
            target = _KIND.get(link.resolved_to_kind or link.connect_t_ref)
            if source is None or target is None:
                return
            start = (source, link.resolved_from_id if link.resolved_from_kind
                     else link.connect_from_id)
            to = (target, link.resolved_to_id if link.resolved_to_kind
                  else link.connect_to_id)
            self._out.setdefault(start, []).append(to)
            inputs[to] = inputs.get(to, 0) + 1
        for node in model.nodes_by_id.values():
            key = ("node", node.id)
            self._spare[key] = inputs.get(key, 0) - node.good_paths
        ends = [n.id for n in model.nodes_by_id.values() if n.type_node == 3]
        if len(ends) == 1:
            self._end = ("node", ends[0])

    def completing(self, down: Iterable[Key]) -> int | None:
        """The position in `down` (in the order they went down) of the
        element that, with those before it, stops the system; None when all
        of them together do not, or the diagram cannot say."""
        if not self._built:
            self._build()
        if self._end is None:
            return None
        lost: dict[Key, int] = {}
        gone: set[Key] = set()
        for position, element in enumerate(down):
            stack = [element]
            while stack:
                key = stack.pop()
                if key in gone:
                    continue
                gone.add(key)
                for to in self._out.get(key, ()):
                    if to[0] == "node":
                        lost[to] = lost.get(to, 0) + 1
                        if lost[to] <= self._spare.get(to, 0):
                            continue
                    stack.append(to)
            if self._end in gone:
                return position
        return None


_DELAY_OVER = ("End_Pre-LDT", "End_Partial_pre-LDT")


def _wait_over(comment: str) -> str | None:
    """The wait that a block's Sparing line ends, or None."""
    if comment == "Spare_Arrived":
        return "wait_spare"
    if comment.startswith("Obtained_"):
        return "wait_resource"
    return None


def waits_after_delay(lines: Sequence[Any]) -> dict[int, str]:
    """`{position in lines: state}` for the waits the log does not name.

    A block that has waited out a pre-repair delay is already in RepHold, so
    the engine, like Raptor 7, logs no Waiting_for_Spare or
    Waiting_for_resource line. The Sparing line that ends such a wait does
    say which it was. For a wait cut short (the end of the run), a block that
    found no spare in stock and has not had one since is waiting for that,
    and any other for its people or equipment: nothing else is left to wait
    for before the repair.
    """
    waits: dict[int, str] = {}
    open_at: dict[Key, tuple[int, bool]] = {}     # position, after a delay
    no_stock: set[Key] = set()
    for i, line in enumerate(lines):
        if getattr(line, "type", None) != "Block" or line.element is None:
            continue
        key, action, comment = line.element, line.action, str(line.comment)
        ended = _wait_over(comment) if action == "Sparing" else None
        if action == "Sparing" and ended is None:
            if comment.startswith("No_spare_in_stock"):
                no_stock.add(key)
            continue
        begun = open_at.pop(key, None)
        if begun is not None:
            position, delayed = begun
            waited = float(line.time) > float(lines[position].time)
            if waited and (ended is not None or delayed):
                waits[position] = ended or (
                    "wait_spare" if key in no_stock else "wait_resource")
        if action in _DELAY_OVER:
            open_at[key] = (i, True)
        elif ended == "wait_spare":
            no_stock.discard(key)
            open_at[key] = (i, False)
        elif action in ("Failed", "Repairing", "Good"):
            no_stock.discard(key)
    return waits
