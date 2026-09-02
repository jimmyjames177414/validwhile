"""Predicate registry. Importing this package registers every built-in predicate.

Adding one is deliberately mechanical: subclass :class:`Predicate`, set ``type``/``summary``/
``required``, implement ``evaluate`` (and ``anchor`` if it can be re-pinned), call
``register()``, import the module here. That uniformity is most of what this project is: the
individual checks are all prior art, the interface over them is the contribution.
"""

from __future__ import annotations

# Import for side effects: each module registers its predicates.
from . import (  # noqa: F401  -- import order matters, side effects are the point
    checksum,
    command,
    dependency,
    files,
    git_paths,
    http_cond,
    supersede,
    temporal,
)
from .base import (
    EvalContext,
    Predicate,
    PredicateResult,
    available,
    describe,
    failed,
    get,
    passed,
    register,
    unknown,
)

__all__ = [
    "EvalContext",
    "Predicate",
    "PredicateResult",
    "available",
    "describe",
    "failed",
    "get",
    "passed",
    "register",
    "unknown",
]
