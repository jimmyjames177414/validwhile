"""Explicit expiry.

Included for completeness and honesty, not because it is the point. A TTL is what everybody
already has, and it is the mechanism this project exists to argue against: time is a proxy for
change, and a bad one. Use it when the claim really is about a date -- "this contract runs
until 2027-01-01" -- and not as a substitute for naming the evidence.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ..models import Memory, parse_iso, to_iso
from .base import EvalContext, Predicate, PredicateResult, failed, passed, register, unknown


def _names_a_zone(raw: str) -> bool:
    text = raw.strip()
    return text.endswith(("Z", "z")) or datetime.fromisoformat(text).tzinfo is not None


class ExpiresAt(Predicate):
    """Valid while ``now`` is before ``at``."""

    type = "expires_at"
    summary = "The current time is before a declared expiry instant"
    required = ("at",)

    def evaluate(self, memory: Memory, ctx: EvalContext) -> PredicateResult:
        raw = memory.valid_while.get("at")
        if not isinstance(raw, str) or not raw:
            return unknown("contract has no expiry instant")
        try:
            deadline = parse_iso(raw)
        except ValueError as exc:
            return unknown(f"expiry {raw!r} is not a valid RFC 3339 timestamp: {exc}")

        zone = "" if _names_a_zone(raw) else " (no time zone given, read as UTC)"
        detail: dict[str, Any] = {"at": to_iso(deadline), "now": to_iso(ctx.now)}
        if ctx.now < deadline:
            remaining = deadline - ctx.now
            detail["remaining_seconds"] = int(remaining.total_seconds())
            return passed(f"does not expire until {to_iso(deadline)}{zone}", **detail)
        return failed(f"expired at {to_iso(deadline)}{zone}", **detail)


register(ExpiresAt())
