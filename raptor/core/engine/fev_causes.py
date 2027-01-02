"""Why an element is down or degraded in Failure Effects View.

Not in Raptor 7, which lists the failures and the effects and leaves the
link between them to the reader. This walks back from an affected element to
the failures that reach it:

* A node that is down is explained by its incoming links that are not up. One
  that is degraded is explained by every incoming link, because a part that
  lost one of several paths still sends its own.
* A failed, cut or maintained element is a cause. One whose state a
  dependency set is explained by the element it depends on.

It only reads the session, so a click's outcome does not change.
"""
from __future__ import annotations

from collections import deque

from raptor.core.engine.dependency import resolve_dependency_node_id
from raptor.core.engine.load import SimulationModel
from raptor.core.model import (
    ActiveStatus, BlockStatus, EventStatus, Link, LinkStatus, NodeStatus,
    RBDBasic, RBDBlock,
)

#: ("block" | "event" | "node", id)
Key = tuple[str, int]

_KIND = {"RBDBlock": "block", "RBDEvent": "event", "RBDNode": "node"}
_WORKING = (NodeStatus.ALL_UP, NodeStatus.STANDBY)


class FevCauses:
    """Answers for the model of one session, in the state it is in when asked."""

    def __init__(self, model: SimulationModel) -> None:
        self._model = model
        #: element -> the (link, source) pairs that lead into it
        self._into: dict[Key, list[tuple[Link, Key]]] = {}
        for link in model.links_by_id.values():
            source = _KIND.get(link.resolved_from_kind)
            target = _KIND.get(link.resolved_to_kind)
            if source and target:
                self._into.setdefault((target, link.resolved_to_id), []).append(
                    (link, (source, link.resolved_from_id)))
        self._end = next((node.id for node in model.nodes_by_id.values()
                          if node.type_node == 3), None)
        #: A hierarchy's state is that of its Out node.
        self._out = {node.parent_id: node.id
                     for node in model.nodes_by_id.values()
                     if node.type_node == 5}
        #: link id -> the elements whose state it carries. That is not always
        #: the one it is drawn from: the state of a block goes to the far end
        #: of its path, past the nodes and hierarchies that only pass it on.
        self._sends: dict[int, list[Key]] = {}
        for kind, elements in (("block", model.blocks_by_id),
                               ("event", model.events_by_id)):
            for oid, element in elements.items():
                self._sends.setdefault(
                    element.downstream_link_id, []).append((kind, oid))
        for node in model.nodes_by_id.values():
            for number in node.propagates_to_link_ids:
                self._sends.setdefault(number, []).append(("node", node.id))

    def of(self, kind: str, oid: int) -> list[Key]:
        """The failures that `kind` `oid` is down or degraded because of,
        nearest first. Empty when it works, and when no failure explains it
        (a phase can ask for more paths than a node has, and two elements can
        each wait for the other)."""
        if kind == "hier":
            if oid not in self._out:
                return []
            kind, oid = "node", self._out[oid]
        start = (kind, oid)
        if kind == "node" \
                and self._model.nodes_by_id[oid].status in _WORKING:
            return []
        found: list[Key] = []
        # A dependency can be a loop, and a place can be reached both as a
        # part that is degraded and as one that is down.
        walked = {(start, False)}
        queue = deque(walked)
        while queue:
            key, degraded = queue.popleft()
            if key != start and key not in found and self._own(key):
                found.append(key)
            for step in self._behind(key, degraded):
                if step not in walked:
                    walked.add(step)
                    queue.append(step)
        return found

    def of_link(self, number: int) -> list[Key]:
        """The failures that link `number` is not up because of, nearest
        first. Empty when it is up, or when no failure explains it."""
        link = self._model.links_by_id[number]
        if link.status == LinkStatus.UP:
            return []
        found: list[Key] = []
        for part in (number, *link.siblings_group):
            for key in self._sends.get(part, ()):
                for cause in self._own(key) or self.of(*key):
                    if cause not in found:
                        found.append(cause)
        return found

    def _own(self, key: Key) -> tuple[Key, ...]:
        """`key` itself, when it is a failure and not the result of one."""
        kind, oid = key
        if kind == "block":
            block = self._model.blocks_by_id[oid]
            if block.active_status == ActiveStatus.CUT:
                return (key,)
            if block.active_status == ActiveStatus.LINKED \
                    or block.run_state.fev_induced_by_dependency:
                return ()
            return (key,) if block.op_status in (
                BlockStatus.REPAIRING, BlockStatus.PM) else ()
        if kind == "event":
            event = self._model.events_by_id[oid]
            if event.active_status == ActiveStatus.LINKED:
                return ()
            return (key,) if event.active_status == ActiveStatus.CUT \
                or event.op_status == EventStatus.FAILURE else ()
        return ()

    def _behind(self, key: Key, degraded: bool) -> list[tuple[Key, bool]]:
        """Where to look next. `degraded` says that the way here came through
        something degraded, for which one lost path of several counts."""
        kind, oid = key
        links = self._into.get(key, [])
        depends: list[Key] = []
        if kind == "node":
            node = self._model.nodes_by_id[oid]
            if node.status not in _WORKING:
                degraded = node.status == NodeStatus.DEGRADED
                depends = self._depends_on(node)
        elif self._own(key):
            # Behind a failure, only what would keep it down by itself.
            degraded = False
        elif kind == "block":
            block = self._model.blocks_by_id[oid]
            if block.active_status != ActiveStatus.LINKED \
                    and block.op_status != BlockStatus.RUNNING:
                depends = self._depends_on(block)
        if not degraded:
            links = [(link, source) for link, source in links
                     if link.status not in (LinkStatus.UP, LinkStatus.STANDBY)]
        return [(source, degraded) for source in
                (*(source for _link, source in links), *depends)]

    def _depends_on(self, element: RBDBasic) -> list[Key]:
        kind = _KIND.get(element.dep_type)
        number = element.dependency_num
        if number > 0 and kind in ("block", "event"):
            return [(kind, number)]
        own = None
        if isinstance(element, RBDBlock):
            link = self._model.links_by_id.get(element.downstream_link_id)
            own = link.landing_node_id if link is not None else None
        target = resolve_dependency_node_id(element, self._end, own)
        return [("node", target)] if target is not None \
            and target in self._model.nodes_by_id else []
