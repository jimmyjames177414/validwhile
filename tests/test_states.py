"""Every legal and illegal transition, and the verdict -> state mapping.

The interesting assertions are the negative ones. A state machine that accepts everything is a
dictionary with extra steps.
"""

from __future__ import annotations

import itertools

import pytest

from validwhile.errors import IllegalTransition
from validwhile.models import Memory, ValidityContract, apply_transition, new_id
from validwhile.states import (
    NEEDS_ATTENTION,
    TERMINAL,
    TRANSITIONS,
    State,
    Verdict,
    is_legal,
    next_state,
)

ALL_STATES = list(State)
NON_TERMINAL = [state for state in ALL_STATES if state not in TERMINAL]

LEGAL_PAIRS = [(source, target) for source, targets in TRANSITIONS.items() for target in targets]
# Self-pairs are excluded: `apply_transition(m, m.state, ...)` is a re-stamp rather than a
# transition, and is always permitted. It is covered separately below.
ILLEGAL_PAIRS = [
    (source, target)
    for source, target in itertools.product(ALL_STATES, ALL_STATES)
    if source is not target and (source, target) not in set(LEGAL_PAIRS)
]


def a_memory(state: State) -> Memory:
    return Memory(
        id=new_id(),
        claim="a claim",
        valid_while=ValidityContract(type="file_exists", params={"paths": ["README.md"]}),
        state=state,
    )


def test_every_state_has_a_transition_entry() -> None:
    assert set(TRANSITIONS) == set(ALL_STATES)


def test_terminal_states_go_nowhere() -> None:
    for state in TERMINAL:
        assert TRANSITIONS[state] == frozenset()


@pytest.mark.parametrize(("source", "target"), LEGAL_PAIRS)
def test_legal_transitions_are_accepted(source: State, target: State) -> None:
    assert is_legal(source, target)
    memory = a_memory(source)
    moved = apply_transition(memory, target, "because a test said so")
    assert memory.state is target
    assert moved == (source is not target)


@pytest.mark.parametrize(("source", "target"), ILLEGAL_PAIRS)
def test_illegal_transitions_raise(source: State, target: State) -> None:
    assert not is_legal(source, target)
    memory = a_memory(source)
    with pytest.raises(IllegalTransition):
        apply_transition(memory, target, "should not be allowed")
    assert memory.state is source


def test_stale_cannot_become_suspect() -> None:
    # An unevaluable check must never downgrade a confirmed problem to a mere suspicion.
    assert not is_legal(State.STALE, State.SUSPECT)


def test_proposed_cannot_jump_straight_to_valid() -> None:
    # `valid` means "a check passed against a recorded anchor"; `proposed` has no anchor yet.
    assert not is_legal(State.PROPOSED, State.VALID)


# -- verdict mapping -------------------------------------------------------------------


@pytest.mark.parametrize("state", NON_TERMINAL)
def test_unknown_never_yields_valid(state: State) -> None:
    """THE safety property. An unevaluable predicate can never make a record look believable."""
    assert next_state(state, Verdict.UNKNOWN) is not State.VALID
    assert next_state(state, Verdict.UNKNOWN, revalidate=True) is not State.VALID


@pytest.mark.parametrize("state", [s for s in NON_TERMINAL if s is not State.STALE])
def test_unknown_yields_suspect(state: State) -> None:
    assert next_state(state, Verdict.UNKNOWN) is State.SUSPECT


def test_unknown_does_not_manufacture_stale() -> None:
    for state in NON_TERMINAL:
        if state is State.STALE:
            continue
        assert next_state(state, Verdict.UNKNOWN) is not State.STALE


def test_unknown_leaves_an_already_stale_record_stale() -> None:
    assert next_state(State.STALE, Verdict.UNKNOWN) is State.STALE


@pytest.mark.parametrize("state", NON_TERMINAL)
def test_fail_always_yields_stale(state: State) -> None:
    assert next_state(state, Verdict.FAIL) is State.STALE


def test_pass_from_proposed_yields_verified() -> None:
    assert next_state(State.PROPOSED, Verdict.PASS) is State.VERIFIED


@pytest.mark.parametrize("state", [State.VERIFIED, State.VALID, State.SUSPECT])
def test_pass_yields_valid(state: State) -> None:
    assert next_state(state, Verdict.PASS) is State.VALID


def test_pass_does_not_silently_clear_stale() -> None:
    assert next_state(State.STALE, Verdict.PASS) is State.STALE


def test_revalidate_is_the_only_route_out_of_stale() -> None:
    assert next_state(State.STALE, Verdict.PASS, revalidate=True) is State.VERIFIED


@pytest.mark.parametrize("state", sorted(TERMINAL, key=lambda s: s.value))
@pytest.mark.parametrize("verdict", list(Verdict))
def test_terminal_states_are_immovable(state: State, verdict: Verdict) -> None:
    assert next_state(state, verdict) is state
    assert next_state(state, verdict, revalidate=True) is state


def test_needs_attention_is_exactly_stale_and_suspect() -> None:
    assert frozenset({State.STALE, State.SUSPECT}) == NEEDS_ATTENTION


# -- history bookkeeping ---------------------------------------------------------------


def test_transition_appends_history_once_and_stamps_the_check() -> None:
    memory = a_memory(State.VALID)
    assert apply_transition(memory, State.STALE, "evidence changed") is True
    assert len(memory.history) == 1
    entry = memory.history[0]
    assert (entry.from_state, entry.to_state) == (State.VALID, State.STALE)
    assert entry.reason == "evidence changed"
    assert memory.last_reason == "evidence changed"
    assert memory.last_checked_at == entry.at


@pytest.mark.parametrize("state", ALL_STATES)
def test_restamping_the_current_state_is_permitted_and_is_not_a_transition(state: State) -> None:
    memory = a_memory(state)
    assert apply_transition(memory, state, "re-checked, no change") is False
    assert memory.state is state
    assert memory.history == []
    assert memory.last_reason == "re-checked, no change"


def test_no_op_transition_does_not_grow_history() -> None:
    # A nightly `check` on a healthy store must not append a line per run forever.
    memory = a_memory(State.VALID)
    for _ in range(5):
        assert apply_transition(memory, State.VALID, "still fine") is False
    assert memory.history == []
    assert memory.verified_at is not None


def test_passing_states_stamp_verified_at() -> None:
    memory = a_memory(State.PROPOSED)
    apply_transition(memory, State.VERIFIED, "anchored")
    assert memory.verified_at is not None

    stale = a_memory(State.VALID)
    apply_transition(stale, State.STALE, "changed")
    assert stale.verified_at is None
