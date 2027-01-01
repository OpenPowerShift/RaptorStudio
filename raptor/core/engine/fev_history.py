"""Going back in Failure Effects View, and the flow to compare with.

A session has no random draw and no clock, so the actions taken since the
last *Reset All* give its state exactly. To go back is to start again and
repeat all but the last. That costs a few milliseconds and needs no copy of
the engine's objects.
"""
from __future__ import annotations

from typing import Any

from raptor.core.engine.fev import FevSession

#: (the name of a `FevSession` action, its arguments)
Action = tuple[str, tuple[int, ...]]


class FevHistory:
    def __init__(self, session: FevSession) -> None:
        self._session = session
        self.actions: tuple[Action, ...] = ()
        self._usual: dict[int, dict[int, int]] = {}

    def do(self, name: str, *args: int) -> bool:
        """Take an action. False if it changed nothing."""
        before = self._session.snapshot()
        getattr(self._session, name)(*args)
        if self._session.snapshot() == before:
            return False
        self.actions = () if name == "refresh_all" else (
            *self.actions, (name, args))
        return True

    def restore(self, actions: tuple[Action, ...]) -> None:
        """The state that `actions` lead to."""
        self._session.refresh_all()
        for name, args in actions:
            getattr(self._session, name)(*args)
        self.actions = actions

    def usual_flow(self) -> dict[int, int]:
        """{node id: its flow} in this phase with everything working."""
        session = self._session
        phase = session.phase_number
        if phase not in self._usual:
            actions = self.actions
            session.refresh_all()
            if phase > 1:
                session.goto_phase(phase)
            flow: dict[str, Any] = session.capacity() or {"nodes": ()}
            self._usual[phase] = {n["id"]: n["flow"] for n in flow["nodes"]}
            self.restore(actions)
        return self._usual[phase]
