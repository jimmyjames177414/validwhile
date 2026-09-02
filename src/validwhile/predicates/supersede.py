"""Supersession: this claim holds until a named replacement exists.

The one predicate whose failure is not staleness. When the replacement shows up, the old
record moves to ``superseded`` rather than ``stale`` -- nothing about the world went wrong, a
newer statement simply took over. That is why ``PredicateResult`` carries a ``state_override``.
"""

from __future__ import annotations

from typing import Any

from ..models import Memory
from ..states import State, Verdict
from .base import EvalContext, Predicate, PredicateResult, passed, register, unknown


class SupersededBy(Predicate):
    """Valid while the memory named by ``memory_id`` does not exist in this store."""

    type = "superseded_by"
    summary = "No replacement memory with the named id exists yet"
    required = ("memory_id",)

    def evaluate(self, memory: Memory, ctx: EvalContext) -> PredicateResult:
        target_id = memory.valid_while.get("memory_id")
        if not isinstance(target_id, str) or not target_id:
            return unknown("contract has no memory_id")
        if target_id == memory.id:
            return unknown("a memory cannot supersede itself")
        if ctx.lookup is None:
            return unknown("no store attached, so the replacement could not be looked up")

        replacement = ctx.lookup(target_id)
        detail: dict[str, Any] = {"memory_id": target_id}
        if replacement is None:
            return passed(f"no replacement {target_id} in this store yet", **detail)
        detail["replacement_claim"] = replacement.claim
        return PredicateResult(
            verdict=Verdict.FAIL,
            reason=f"superseded by {target_id}: {replacement.claim}",
            detail=detail,
            state_override=State.SUPERSEDED,
        )


register(SupersededBy())
