"""validwhile -- re-check stored facts against the world.

A stored fact carries the condition that would make it false, as code you can re-run.
No LLM is involved in any check; every predicate is deterministic.
"""

from __future__ import annotations

from .errors import (
    IllegalTransition,
    PredicateConfigError,
    RecordError,
    StoreError,
    UnknownPredicateError,
    UsageError,
    ValidwhileError,
)
from .models import Memory, Source, ValidityContract
from .states import State, Verdict

__version__ = "0.1.0"

__all__ = [
    "IllegalTransition",
    "Memory",
    "PredicateConfigError",
    "RecordError",
    "Source",
    "State",
    "StoreError",
    "UnknownPredicateError",
    "UsageError",
    "ValidityContract",
    "ValidwhileError",
    "Verdict",
    "__version__",
]
