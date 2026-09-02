"""Predicate interface, evaluation context, and the registry.

Every predicate answers one question -- "does the condition that made this claim believable
still hold?" -- with one of three answers. The third answer is the important one.

PASS / FAIL / UNKNOWN
---------------------
``UNKNOWN`` is not an error channel; it is a first-class verdict meaning *I could not look*.
A predicate MUST return ``UNKNOWN`` rather than guess when:

* the tool it needs is missing (no ``git`` on PATH),
* the network is down or a host is unreachable,
* a file exists but cannot be read,
* a lockfile exists but does not parse,
* command execution is disabled by policy.

A predicate must NOT return ``UNKNOWN`` when it has a real answer. A file that has been
deleted is a definite change (``FAIL``), not an inability to look.

Predicates never raise for these cases. The engine still wraps every call in a catch-all that
converts an unexpected exception into ``UNKNOWN``, because a bug in one predicate must not
turn a whole ``check`` run into "everything is fine".
"""

from __future__ import annotations

import abc
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

from ..errors import PredicateConfigError, UnknownPredicateError
from ..models import Memory, ValidityContract
from ..states import State, Verdict


@dataclass(frozen=True)
class EvalContext:
    """Everything a predicate is allowed to know about the run it is part of."""

    repo_root: Path
    now: datetime
    #: Master switch for ``command_exit_code``. OFF by default. See SECURITY.md.
    allow_commands: bool = False
    #: Additionally required before a command predicate that arrived via ``import`` will run.
    allow_imported_commands: bool = False
    #: Suppress all network access; network predicates return UNKNOWN immediately.
    offline: bool = False
    #: Per-predicate wall-clock budget, seconds.
    timeout: float = 10.0
    #: Compare git evidence against the working tree rather than HEAD.
    include_uncommitted: bool = False
    #: Resolve another memory by id, for ``superseded_by``. None when no store is attached.
    lookup: Callable[[str], Memory | None] | None = None


@dataclass(frozen=True)
class PredicateResult:
    """A verdict, a one-line reason a human can act on, and structured detail."""

    verdict: Verdict
    reason: str
    detail: Mapping[str, Any] = field(default_factory=dict)
    #: Set only by ``superseded_by``, which lands in a state the verdict alone cannot express.
    state_override: State | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "verdict": self.verdict.value,
            "reason": self.reason,
            "detail": dict(self.detail),
        }
        if self.state_override is not None:
            out["state_override"] = self.state_override.value
        return out


def passed(reason: str, **detail: Any) -> PredicateResult:
    return PredicateResult(Verdict.PASS, reason, detail)


def failed(reason: str, **detail: Any) -> PredicateResult:
    return PredicateResult(Verdict.FAIL, reason, detail)


def unknown(reason: str, **detail: Any) -> PredicateResult:
    """Build an UNKNOWN result. Read this module's docstring before using it."""
    return PredicateResult(Verdict.UNKNOWN, reason, detail)


class Predicate(abc.ABC):
    """Base class for every validity predicate."""

    #: The value that appears in ``valid_while.type``.
    type: ClassVar[str]
    #: One line shown by ``validwhile predicates``.
    summary: ClassVar[str]
    #: Parameters that must be present for the contract to be well formed.
    required: ClassVar[tuple[str, ...]] = ()
    #: True if the predicate talks to the network (so ``--offline`` can short-circuit it).
    network: ClassVar[bool] = False

    def validate(self, contract: ValidityContract) -> None:
        """Raise ``PredicateConfigError`` if the contract is missing required parameters.

        Called at ``add`` and ``import`` time -- never at check time, where a malformed
        contract is reported as UNKNOWN like any other thing we cannot evaluate.
        """
        missing = [name for name in self.required if contract.get(name) in (None, "", [])]
        if missing:
            raise PredicateConfigError(
                f"{self.type} requires parameter(s): {', '.join(sorted(missing))}"
            )

    @abc.abstractmethod
    def evaluate(self, memory: Memory, ctx: EvalContext) -> PredicateResult:
        """Answer the question. Must not raise for foreseeable failures; return UNKNOWN."""

    def anchor(self, memory: Memory, ctx: EvalContext) -> ValidityContract | None:
        """Re-pin the contract to the world as it is now, for ``add`` and ``revalidate``.

        Returns None when the contract cannot be anchored right now (git missing, URL
        unreachable). Callers keep the old contract and leave the record ``proposed``.
        The default is "nothing to anchor", which is correct for ``expires_at``.
        """
        return memory.valid_while


_REGISTRY: dict[str, Predicate] = {}


def register(predicate: Predicate) -> Predicate:
    """Add a predicate to the registry. Duplicate types are a programming error."""
    if predicate.type in _REGISTRY:  # pragma: no cover -- import-time invariant
        raise RuntimeError(f"duplicate predicate type: {predicate.type}")
    _REGISTRY[predicate.type] = predicate
    return predicate


def get(predicate_type: str) -> Predicate:
    """Look up a predicate, or raise ``UnknownPredicateError`` naming what is available."""
    try:
        return _REGISTRY[predicate_type]
    except KeyError as exc:
        raise UnknownPredicateError(
            f"unknown predicate type {predicate_type!r}; available: {', '.join(available())}"
        ) from exc


def available() -> list[str]:
    """Every registered predicate type, sorted."""
    return sorted(_REGISTRY)


def describe() -> list[tuple[str, str, tuple[str, ...]]]:
    """``(type, summary, required params)`` for every predicate, for ``validwhile predicates``."""
    return [(name, _REGISTRY[name].summary, _REGISTRY[name].required) for name in available()]
