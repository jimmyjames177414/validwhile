"""Record types. A memory is a claim plus the condition that would make it false.

The on-disk JSON shape is stable and documented in ``schemas/memory.schema.json``; it is the
same shape the JSONL export writes, so a record can be read by anything that can read JSON.
That portability is the point: the predicate travels *with* the fact.
"""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Literal, cast

from .errors import IllegalTransition, RecordError
from .states import State, is_legal

#: Bumped when the record shape changes incompatibly. Readers must reject what they do not
#: understand rather than guess -- see CONTEXT-SPEC-v0.1 on mandatory version fields.
SCHEMA_VERSION = "0.1"

Origin = Literal["local", "imported"]
SourceKind = Literal["human", "agent", "scan"]

_ORIGINS: frozenset[str] = frozenset({"local", "imported"})
_SOURCE_KINDS: frozenset[str] = frozenset({"human", "agent", "scan"})

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")


def utcnow() -> datetime:
    """Current UTC time, second resolution (nobody needs microseconds in an audit trail)."""
    return datetime.now(timezone.utc).replace(microsecond=0)


def to_iso(moment: datetime) -> str:
    """Render a datetime as RFC 3339 with a ``Z`` suffix."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str) -> datetime:
    """Parse an RFC 3339 timestamp, tolerating a trailing ``Z``.

    Raises ``ValueError`` on anything else -- callers turn that into ``UNKNOWN``, never into
    a guess.
    """
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _b32(value: int, length: int) -> str:
    out: list[str] = []
    for _ in range(length):
        out.append(_CROCKFORD[value & 0x1F])
        value >>= 5
    return "".join(reversed(out))


def new_id(now_ms: int | None = None) -> str:
    """A ULID: 48-bit millisecond timestamp + 80 random bits, Crockford base32.

    Lexicographically sortable by creation time, which makes ``list`` output stable without
    a separate index. Implemented here rather than pulled in as a dependency because it is
    twelve lines.
    """
    stamp = int(time.time() * 1000) if now_ms is None else now_ms
    return _b32(stamp, 10) + _b32(secrets.randbits(80), 16)


def looks_like_id(value: str) -> bool:
    """True if ``value`` is a well-formed ULID (used to accept id prefixes safely)."""
    return bool(_ID_RE.match(value))


@dataclass(frozen=True)
class Source:
    """Where the claim came from. ``ref`` is free text, e.g. ``CLAUDE.md:42``."""

    kind: SourceKind = "human"
    ref: str | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind}
        if self.ref is not None:
            out["ref"] = self.ref
        return out

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Source:
        kind = data.get("kind", "human")
        if kind not in _SOURCE_KINDS:
            raise RecordError(f"source.kind must be one of {sorted(_SOURCE_KINDS)}, got {kind!r}")
        ref = data.get("ref")
        if ref is not None and not isinstance(ref, str):
            raise RecordError("source.ref must be a string when present")
        return cls(kind=cast(SourceKind, kind), ref=ref)


@dataclass(frozen=True)
class ValidityContract:
    """The ``valid_while`` field: a predicate type plus its parameters.

    Serialised flat -- ``{"type": "git_paths_unchanged", "paths": [...], "since_commit": ...}``
    -- so a human reading the JSON sees one obvious object rather than a nested ``params``
    bag.
    """

    type: str
    params: Mapping[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {"type": self.type, **dict(self.params)}

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> ValidityContract:
        raw_type = data.get("type")
        if not isinstance(raw_type, str) or not raw_type:
            raise RecordError("valid_while.type must be a non-empty string")
        return cls(type=raw_type, params={k: v for k, v in data.items() if k != "type"})

    def with_params(self, **updates: Any) -> ValidityContract:
        """Return a copy with ``updates`` merged in (used when re-anchoring)."""
        merged = dict(self.params)
        merged.update(updates)
        return replace(self, params=merged)

    def get(self, key: str, default: Any = None) -> Any:
        return self.params.get(key, default)


@dataclass(frozen=True)
class HistoryEntry:
    """One state transition, appended and never rewritten."""

    at: str
    from_state: State
    to_state: State
    reason: str

    def to_json(self) -> dict[str, Any]:
        return {
            "at": self.at,
            "from": self.from_state.value,
            "to": self.to_state.value,
            "reason": self.reason,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> HistoryEntry:
        try:
            return cls(
                at=str(data["at"]),
                from_state=State(data["from"]),
                to_state=State(data["to"]),
                reason=str(data.get("reason", "")),
            )
        except (KeyError, ValueError) as exc:
            raise RecordError(f"malformed history entry: {data!r}") from exc


@dataclass
class Memory:
    """A stored claim, its evidence, and the condition under which it stays believable."""

    id: str
    claim: str
    valid_while: ValidityContract
    evidence: list[str] = field(default_factory=list)
    source: Source = field(default_factory=Source)
    observed_at: str = field(default_factory=lambda: to_iso(utcnow()))
    verified_at: str | None = None
    #: Author-asserted. validwhile NEVER computes this. See docs/records.md.
    confidence: float | None = None
    state: State = State.PROPOSED
    history: list[HistoryEntry] = field(default_factory=list)
    #: ``imported`` records are treated as untrusted input; see SECURITY.md.
    origin: Origin = "local"
    last_checked_at: str | None = None
    last_reason: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "id": self.id,
            "claim": self.claim,
            "evidence": list(self.evidence),
            "source": self.source.to_json(),
            "observed_at": self.observed_at,
            "verified_at": self.verified_at,
            "confidence": self.confidence,
            "state": self.state.value,
            "origin": self.origin,
            "valid_while": self.valid_while.to_json(),
            "last_checked_at": self.last_checked_at,
            "last_reason": self.last_reason,
            "history": [entry.to_json() for entry in self.history],
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Memory:
        version = data.get("schema_version", SCHEMA_VERSION)
        if version != SCHEMA_VERSION:
            raise RecordError(
                f"record schema_version {version!r} is not supported by this build "
                f"(expected {SCHEMA_VERSION!r})"
            )
        for required in ("id", "claim", "valid_while"):
            if required not in data:
                raise RecordError(f"record is missing required field {required!r}")

        raw_state = data.get("state", State.PROPOSED.value)
        try:
            state = State(raw_state)
        except ValueError as exc:
            raise RecordError(f"unknown state {raw_state!r}") from exc

        origin = data.get("origin", "local")
        if origin not in _ORIGINS:
            raise RecordError(f"origin must be one of {sorted(_ORIGINS)}, got {origin!r}")

        confidence = data.get("confidence")
        if confidence is not None and not isinstance(confidence, (int, float)):
            raise RecordError("confidence must be a number or null")

        evidence = data.get("evidence", [])
        if not isinstance(evidence, list) or any(not isinstance(item, str) for item in evidence):
            raise RecordError("evidence must be a list of strings")

        source_raw = data.get("source", {})
        if not isinstance(source_raw, Mapping):
            raise RecordError("source must be an object")

        valid_while_raw = data["valid_while"]
        if not isinstance(valid_while_raw, Mapping):
            raise RecordError("valid_while must be an object")

        history_raw = data.get("history", [])
        if not isinstance(history_raw, list):
            raise RecordError("history must be a list")

        return cls(
            id=str(data["id"]),
            claim=str(data["claim"]),
            valid_while=ValidityContract.from_json(valid_while_raw),
            evidence=list(cast(Iterable[str], evidence)),
            source=Source.from_json(source_raw),
            observed_at=str(data.get("observed_at") or to_iso(utcnow())),
            verified_at=_opt_str(data.get("verified_at")),
            confidence=float(confidence) if confidence is not None else None,
            state=state,
            history=[HistoryEntry.from_json(entry) for entry in history_raw],
            origin=cast(Origin, origin),
            last_checked_at=_opt_str(data.get("last_checked_at")),
            last_reason=_opt_str(data.get("last_reason")),
        )


def _opt_str(value: Any) -> str | None:
    return None if value is None else str(value)


def apply_transition(
    memory: Memory,
    target: State,
    reason: str,
    *,
    at: datetime | None = None,
) -> bool:
    """Move ``memory`` to ``target``, appending to its history. Returns True if it moved.

    ``target == memory.state`` is a **re-stamp, not a transition**: it records
    ``last_checked_at``/``last_reason`` and returns False without touching history, so a
    nightly ``check`` on a healthy store does not grow every record forever. It is always
    permitted, including from a terminal state, because staying put is not a state change.

    Any actual move that the table forbids raises. A state machine that quietly accepts
    anything is a dictionary with extra steps.
    """
    moment = to_iso(at or utcnow())
    memory.last_checked_at = moment
    memory.last_reason = reason

    if target is memory.state:
        if target is State.VALID or target is State.VERIFIED:
            memory.verified_at = moment
        return False

    if not is_legal(memory.state, target):
        raise IllegalTransition(f"{memory.state.value} -> {target.value} is not a legal transition")

    memory.history.append(
        HistoryEntry(at=moment, from_state=memory.state, to_state=target, reason=reason)
    )
    memory.state = target
    if target is State.VALID or target is State.VERIFIED:
        memory.verified_at = moment
    return True
