"""Running checks: concurrency, partial failure, and the transition step.

Two rules shape this file.

**One bad predicate must not poison a run.** Every evaluation is wrapped; an unexpected
exception becomes UNKNOWN for that record and nothing else. The alternative -- a traceback that
aborts ``check`` -- would leave a CI job red for a reason unrelated to any claim, and worse,
would tempt someone to add ``|| true``.

**Concurrency must not change the answer.** Predicates run on a thread pool because they are
I/O-bound (git, HTTP, subprocess), but transitions are applied afterwards, single-threaded, in
input order. Two runs over the same store produce byte-identical reports.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import predicates
from .errors import UnknownPredicateError
from .models import Memory, apply_transition, to_iso, utcnow
from .predicates import EvalContext, PredicateResult, unknown
from .states import TERMINAL, State, Verdict, is_legal, next_state

#: Enough parallelism to hide network latency, few enough to be polite to a git server.
DEFAULT_WORKERS = 8


@dataclass(frozen=True)
class CheckOutcome:
    """What one memory's check did."""

    memory: Memory
    result: PredicateResult
    previous_state: State
    #: True when the state actually moved (used to decide what to persist and report).
    moved: bool

    @property
    def state(self) -> State:
        return self.memory.state

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.memory.id,
            "claim": self.memory.claim,
            "source": self.memory.source.to_json(),
            "origin": self.memory.origin,
            "valid_while": self.memory.valid_while.to_json(),
            "previous_state": self.previous_state.value,
            "state": self.memory.state.value,
            "moved": self.moved,
            "verdict": self.result.verdict.value,
            "reason": self.result.reason,
            "detail": dict(self.result.detail),
        }


@dataclass(frozen=True)
class CheckRun:
    """The result of checking a set of memories."""

    outcomes: list[CheckOutcome]
    #: Terminal records (invalidated/superseded) that were deliberately not re-checked.
    retired: list[Memory] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""
    root: Path = Path()

    def by_state(self, state: State) -> list[CheckOutcome]:
        return [outcome for outcome in self.outcomes if outcome.state is state]

    def counts(self) -> dict[State, int]:
        counts: dict[State, int] = dict.fromkeys(State, 0)
        for outcome in self.outcomes:
            counts[outcome.state] += 1
        for memory in self.retired:
            counts[memory.state] += 1
        return counts

    @property
    def total(self) -> int:
        return len(self.outcomes) + len(self.retired)

    @property
    def needs_attention(self) -> int:
        counts = self.counts()
        return counts[State.STALE] + counts[State.SUSPECT]

    @property
    def stale_count(self) -> int:
        return self.counts()[State.STALE]

    @property
    def suspect_count(self) -> int:
        return self.counts()[State.SUSPECT]

    def changed(self) -> list[Memory]:
        """Records whose stored form differs from what was loaded, so ``check`` can persist."""
        return [outcome.memory for outcome in self.outcomes]


def make_lookup(memories: Sequence[Memory]) -> Callable[[str], Memory | None]:
    """An in-memory id resolver for ``superseded_by``.

    Deliberately not a database call: predicates run on worker threads, and a sqlite
    connection is not shareable across them.
    """
    index = {memory.id: memory for memory in memories}
    return index.get


def evaluate(memory: Memory, ctx: EvalContext) -> PredicateResult:
    """Evaluate one memory's contract, converting every failure mode into a verdict."""
    try:
        predicate = predicates.get(memory.valid_while.type)
    except UnknownPredicateError as exc:
        return unknown(str(exc))
    try:
        return predicate.evaluate(memory, ctx)
    except Exception as exc:
        # Deliberately catch everything: see the module docstring. A bug in one predicate
        # must degrade that one record to UNKNOWN, not abort the run and imply all is well.
        return unknown(
            f"predicate {memory.valid_while.type} raised {type(exc).__name__}: {exc}",
            error=type(exc).__name__,
        )


def apply_result(
    memory: Memory,
    result: PredicateResult,
    *,
    revalidate: bool = False,
) -> CheckOutcome:
    """Fold a predicate result into a memory's state. Pure bookkeeping, no I/O."""
    previous = memory.state
    if result.state_override is not None and is_legal(previous, result.state_override):
        target = result.state_override
    else:
        target = next_state(previous, result.verdict, revalidate=revalidate)
    if target is State.STALE and result.verdict is Verdict.PASS:
        # The predicate's own reason ("unchanged since ...") explains a pass, not this state.
        result = replace(
            result,
            reason="went stale before and nobody has re-read it since, though the check passes "
            f"again ({result.reason}); `revalidate` clears it",
        )
    moved = apply_transition(memory, target, result.reason)
    return CheckOutcome(memory=memory, result=result, previous_state=previous, moved=moved)


def check(
    memories: Sequence[Memory],
    ctx: EvalContext,
    *,
    workers: int | None = None,
) -> CheckRun:
    """Check every non-terminal memory and return the run."""
    started = utcnow()
    live = [memory for memory in memories if memory.state not in TERMINAL]
    retired = [memory for memory in memories if memory.state in TERMINAL]

    results: list[PredicateResult]
    if not live:
        results = []
    elif len(live) == 1:
        results = [evaluate(live[0], ctx)]
    else:
        pool_size = max(1, min(workers or DEFAULT_WORKERS, len(live)))
        with ThreadPoolExecutor(max_workers=pool_size, thread_name_prefix="validwhile") as pool:
            # `map` preserves input order, which is what keeps reports reproducible.
            results = list(pool.map(lambda memory: evaluate(memory, ctx), live))

    outcomes = [apply_result(memory, result) for memory, result in zip(live, results, strict=True)]
    return CheckRun(
        outcomes=outcomes,
        retired=retired,
        started_at=to_iso(started),
        finished_at=to_iso(utcnow()),
        root=ctx.repo_root,
    )


def anchor(memory: Memory, ctx: EvalContext) -> bool:
    """Re-pin the contract to the world as it is now. Returns False if it could not be done."""
    try:
        predicate = predicates.get(memory.valid_while.type)
    except UnknownPredicateError:
        return False
    try:
        anchored = predicate.anchor(memory, ctx)
    except Exception:
        # A contract that cannot be anchored is a normal outcome (no git, no network), and
        # the caller has to handle it anyway, so a crash here buys nothing.
        return False
    if anchored is None:
        return False
    memory.valid_while = anchored
    return True


def revalidate(memory: Memory, ctx: EvalContext) -> CheckOutcome:
    """Re-anchor then re-check. The only route out of ``stale``.

    If the contract cannot be re-anchored (git gone, URL down) the record is NOT quietly
    cleared: the result is UNKNOWN, which leaves a stale record stale and a valid record
    suspect.
    """
    if not anchor(memory, ctx):
        return apply_result(
            memory,
            unknown(
                f"could not re-anchor a {memory.valid_while.type} contract against the current "
                "state of the world"
            ),
            revalidate=True,
        )
    result = evaluate(memory, ctx)
    if result.verdict is Verdict.UNKNOWN:
        return apply_result(memory, result, revalidate=False)
    return apply_result(memory, result, revalidate=True)
