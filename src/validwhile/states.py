"""The state machine, as pure functions over enums. No I/O, no mutation.

Prior art, cited honestly: this is a stripped-down truth-maintenance system. Doyle's JTMS
(1979) and de Kleer's ATMS (1986) already give you justification-plus-automatic-retraction;
AGM (1985) gives you the retraction semantics. Nothing here is a new idea. What is packaged
here is the *safety rule* below, which is the part that makes the tool usable rather than
dangerous.

SAFETY RULE (non-negotiable, tested in ``tests/test_predicate_unknown.py``)
--------------------------------------------------------------------------
A predicate that cannot be evaluated -- network down, ``git`` missing, file unreadable,
lockfile malformed, command execution disabled -- returns ``UNKNOWN``, and ``UNKNOWN`` never
improves a record's standing:

* ``UNKNOWN`` never produces ``valid``. Treating an unreachable check as "still true" is the
  failure mode that would make this tool actively harmful.
* ``UNKNOWN`` never manufactures ``stale`` either. "I could not look" is not evidence that
  the world changed, and a false alarm trains people to ignore the tool.
* ``UNKNOWN`` on a record that is *already* ``stale`` leaves it ``stale``. Downgrading a known
  problem to a mere suspicion because the network blipped would be a silent regression.

So: ``UNKNOWN`` -> ``suspect`` from every non-terminal state except ``stale``, which holds.
"""

from __future__ import annotations

import enum


class State(str, enum.Enum):
    """Lifecycle of a stored claim."""

    #: Claim recorded, evidence binding not yet confirmed by a check.
    PROPOSED = "proposed"
    #: Contract anchored against the current world (e.g. ``since_commit`` pinned to HEAD).
    VERIFIED = "verified"
    #: Last check passed. Safe to inject into an agent's context.
    VALID = "valid"
    #: Last check could not be evaluated. Trust nothing until re-checked.
    SUSPECT = "suspect"
    #: Last check failed: the evidence changed. Re-verify before using the claim.
    STALE = "stale"
    #: Explicitly retired by a human or agent. Terminal.
    INVALIDATED = "invalidated"
    #: Replaced by another memory. Terminal.
    SUPERSEDED = "superseded"


class Verdict(str, enum.Enum):
    """The three-valued result of evaluating a predicate."""

    PASS = "pass"  # noqa: S105 -- a verdict, not a credential
    FAIL = "fail"
    UNKNOWN = "unknown"


#: States from which nothing further happens.
TERMINAL: frozenset[State] = frozenset({State.INVALIDATED, State.SUPERSEDED})

#: States that mean "do not put this in a prompt without looking at it first".
NEEDS_ATTENTION: frozenset[State] = frozenset({State.STALE, State.SUSPECT})

_RETIRE: frozenset[State] = frozenset({State.INVALIDATED, State.SUPERSEDED})

#: Every legal transition. Anything absent here raises ``IllegalTransition``.
TRANSITIONS: dict[State, frozenset[State]] = {
    State.PROPOSED: frozenset({State.VERIFIED, State.SUSPECT, State.STALE}) | _RETIRE,
    State.VERIFIED: frozenset({State.VERIFIED, State.VALID, State.SUSPECT, State.STALE}) | _RETIRE,
    State.VALID: frozenset({State.VERIFIED, State.VALID, State.SUSPECT, State.STALE}) | _RETIRE,
    State.SUSPECT: frozenset({State.VERIFIED, State.VALID, State.SUSPECT, State.STALE}) | _RETIRE,
    # A stale record is cleared only by an explicit `revalidate`, which re-anchors the
    # contract (-> VERIFIED). It is deliberately impossible to go stale -> suspect: an
    # unevaluable check must not downgrade a confirmed problem.
    State.STALE: frozenset({State.VERIFIED, State.STALE}) | _RETIRE,
    State.INVALIDATED: frozenset(),
    State.SUPERSEDED: frozenset(),
}


def is_legal(source: State, target: State) -> bool:
    """Return True if ``source -> target`` is a permitted transition."""
    return target in TRANSITIONS[source]


def next_state(current: State, verdict: Verdict, *, revalidate: bool = False) -> State:
    """Map (current state, predicate verdict) onto the next state.

    ``revalidate=True`` means the user explicitly asked to re-anchor the contract against
    the world as it is now; that is the only way out of ``stale``.

    Read the SAFETY RULE in this module's docstring before changing anything here.
    """
    if current in TERMINAL:
        return current

    if verdict is Verdict.UNKNOWN:
        return State.STALE if current is State.STALE else State.SUSPECT

    if verdict is Verdict.FAIL:
        return State.STALE

    # Verdict.PASS
    if revalidate or current is State.PROPOSED:
        return State.VERIFIED
    if current is State.STALE:
        # A passing check does not silently un-stale a record. "Stale" means a human should
        # re-read the claim before an agent is told it again; a predicate that happens to
        # pass on a later run (a reverted file, a restored ETag) has not re-read anything.
        # Clearing it requires `validwhile revalidate <id>`.
        return State.STALE
    return State.VALID
