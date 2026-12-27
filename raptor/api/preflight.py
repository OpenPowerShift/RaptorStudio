"""Refuse a model with validation errors before anything is simulated.

The one check behind every run and study. The engine does not stop at a
broken link: it reports an availability of 0.0, which reads as a real
answer.
"""
from __future__ import annotations

from typing import Any


class InvalidModelError(ValueError):
    """The model has validation errors, so it was not run. `errors` holds
    them all (`raptor.api.validate.Issue`); the message shows the first ten."""

    def __init__(self, errors: list[Any]) -> None:
        super().__init__(
            "model failed validation; fix these before running:\n"
            + "\n".join(str(e) for e in errors[:10]))
        self.errors = list(errors)


def require_valid(rbd: Any) -> list[str]:
    """Raise `InvalidModelError` when `rbd` has validation errors; return
    its warnings as text, without those the model ignores.

    It loads the model into the engine, which is seconds on a large model:
    a study checks its base model once, not every variant."""
    from raptor.api.validate import issues, split_ignored
    found, _ignored = split_ignored(issues(rbd), rbd)
    errors = [i for i in found if i.severity == "error"]
    if errors:
        raise InvalidModelError(errors)
    return [str(i) for i in found if i.severity == "warning"]


def require_valid_laws(rbd: Any) -> None:
    """Raise `InvalidModelError` when a variant of a valid model has a
    distribution error. A rate can take two parameters out of step (a
    minimum above its maximum), which no single change is refused for."""
    from raptor.api.validate import law_errors
    errors = law_errors(rbd)
    if errors:
        raise InvalidModelError(errors)
