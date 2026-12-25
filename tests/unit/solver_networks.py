"""Random diagrams for the solver-against-simulator comparison.

`network(seed, repaired=...)` returns a friendly spec for `build_from_spec`.
The same seed always gives the same diagram. Between them the diagrams mix
what the repository's own models rarely combine: series, parallel, k-of-n,
bridges and other shared paths, events, nested hierarchies, every life
distribution both sides support, duty cycles, start ages and logistic delays.
"""
from __future__ import annotations

import random
from typing import Any

from raptor.core.rng import Distribution as D

Law = tuple[int, tuple[float, float, float]]


def _law(rng: random.Random, mean: float) -> Law:
    """A random distribution whose mean is about ``mean``."""
    code, params = rng.choice([
        (D.EXPONENTIAL, (mean, 0.0, 0.0)),
        (D.WEIBULL, (rng.choice([0.8, 1.5, 3.0]), mean, 0.0)),
        (D.NORMAL, (mean, 0.2 * mean, 0.0)),
        # Wide enough that one draw in seven is negative: the engine turns
        # those into (almost) zero, and the solver has to agree.
        (D.NORMAL, (mean, 0.9 * mean, 0.0)),
        (D.LOGNORMAL, (mean, 0.5 * mean, 0.0)),
        (D.GAMMA, (2.5, mean / 2.5, 0.0)),
        (D.ERLANG, (3.0, mean / 3.0, 0.0)),
        (D.CHI_SQUARE, (float(max(1, round(mean))), 0.0, 0.0)),
        (D.UNIFORM_REAL, (0.0, 2.0 * mean, 0.0)),
        (D.TRIANGULAR, (0.4 * mean, mean, 1.6 * mean)),
        (D.PEARSON5, (4.0, 3.0 * mean, 0.0)),
        (D.PEARSON6, (3.0, 4.0, mean)),
        (D.EXTREME_VALUE, (0.2 * mean, 0.9 * mean, 0.0)),
        (D.LAPLACE, (0.2 * mean, mean, 0.0)),
    ])
    return int(code), params


class _Diagram:
    def __init__(self, seed: int, repaired: bool, direct: bool) -> None:
        self.rng = random.Random(seed)
        self.repaired = repaired
        self.direct = direct
        self.next_id = 0
        self.blocks: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.nodes: list[dict[str, Any]] = []
        self.hiers: list[dict[str, Any]] = []
        self.links: list[dict[str, Any]] = []

    def _id(self) -> int:
        self.next_id += 1
        return self.next_id

    def link(self, a: str, b: str) -> None:
        self.links.append({"from": a, "to": b})

    def node(self, kind: int, parent: int, k: int = 1) -> tuple[int, str]:
        ident = self._id()
        name = f"N{ident}"
        self.nodes.append({"id": ident, "name": name, "type": kind,
                           "k": k, **({"parent": parent} if parent else {})})
        return ident, name

    def element(self, parent: int) -> str:
        """One block, or now and then an event."""
        rng, ident = self.rng, self._id()
        home = {"parent": parent} if parent else {}
        if not self.repaired and rng.random() < 0.1:
            name = f"E{ident}"
            self.events.append({"id": ident, "name": name,
                                "prob": rng.uniform(0.6, 0.95), **home})
            return name
        name = f"B{ident}"
        mean = rng.uniform(60.0, 200.0)
        code, params = _law(rng, mean)
        block: dict[str, Any] = {
            "id": ident, "name": name, "fdist": code, "fparams": params,
            "rdist": int(D.NONE), "rparams": (0.0, 0.0, 0.0), **home}
        if rng.random() < 0.25:
            block["duty_cycle"] = rng.choice([0.4, 0.7])
        if self.repaired:
            code, params = _law(rng, mean * rng.uniform(0.1, 0.4))
            block.update(rdist=code, rparams=params)
            if rng.random() < 0.3:
                delay = rng.uniform(2.0, 10.0)
                block.update(pre_dist=int(D.EXPONENTIAL),
                             pre_params=(delay, 0.0, 0.0),
                             post_dist=int(D.FIXED),
                             post_params=(delay / 2.0, 0.0, 0.0))
        elif rng.random() < 0.25:
            block["start_age"] = 0.3 * mean
        self.blocks.append(block)
        return name

    def branch(self, a: str, b: str, parent: int, depth: int) -> None:
        """One path from ``a`` to ``b``: one or two elements, and sometimes
        a hierarchy after them, behind a node of its own unless ``direct``.
        Either way every other part keeps its id and its numbers."""
        here = a
        for _ in range(self.rng.choice([1, 1, 2])):
            element = self.element(parent)
            self.link(here, element)
            here = element
        if depth < 2 and self.rng.random() < 0.15:
            _, before = self.node(2, parent)
            if self.direct:
                self.nodes.pop()
            else:
                self.link(here, before)
                here = before
            hier = self._id()
            enter, _ = self.node(4, hier)
            leave, _ = self.node(5, hier)
            name = f"H{hier}"
            self.hiers.append({
                "id": hier, "name": name, "in_id": enter, "out_id": leave,
                "level": depth + 1, **({"parent": parent} if parent else {})})
            self.link(here, name)
            self.stage(f"N{enter}", f"N{leave}", hier, depth + 1, inner=1)
            here = name
        self.link(here, b)

    def stage(self, a: str, b: str, parent: int, depth: int,
              inner: int) -> None:
        """Nodes from ``a`` to ``b``, each fed by one to three branches from
        any earlier node, which is what makes bridges and shared paths."""
        rng = self.rng
        _, split = self.node(2, parent)
        self.link(a, split)
        earlier, unused = [split], {split}
        for step in range(inner):
            count = rng.randint(1, 3)
            _, name = self.node(2, parent, k=1)
            row = self.nodes[-1]
            sources = [rng.choice(earlier) for _ in range(count)]
            if step == inner - 1:   # the last node collects every loose end
                sources += sorted(unused - set(sources))
            for source in sources:
                self.branch(source, name, parent, depth)
                unused.discard(source)
            row["k"] = rng.randint(1, len(sources))
            earlier.append(name)
            unused.add(name)
        self.link(earlier[-1], b)


def network(seed: int, *, repaired: bool,
            direct: bool = False) -> dict[str, Any]:
    """A random diagram as a `build_from_spec` spec. ``direct`` links an
    element straight into each hierarchy, with no node between them."""
    diagram = _Diagram(seed, repaired, direct)
    _, start = diagram.node(1, 0)
    _, end = diagram.node(3, 0)
    diagram.stage(start, end, 0, 0, inner=diagram.rng.randint(2, 4))
    return {"blocks": diagram.blocks, "events": diagram.events,
            "nodes": diagram.nodes, "hierarchies": diagram.hiers,
            "links": diagram.links,
            "system": {"run_length": 1000.0, "num_runs": 1}}
