"""Exception hierarchy for validwhile.

Every error raised deliberately by this package derives from :class:`ValidwhileError`,
so the CLI can distinguish "the user asked for something impossible" (exit 2) from an
unexpected crash (traceback).
"""

from __future__ import annotations


class ValidwhileError(Exception):
    """Base class for every error this package raises on purpose."""


class UsageError(ValidwhileError):
    """The user asked for something that cannot be done. CLI exit code 2."""


class StoreError(ValidwhileError):
    """The on-disk store is missing, unreadable, or written by a newer version."""


class RecordError(ValidwhileError):
    """A memory record is malformed and cannot be deserialised."""


class IllegalTransition(ValidwhileError):
    """A state transition was requested that the state machine forbids."""


class PredicateConfigError(ValidwhileError):
    """A validity contract is missing a required parameter or has the wrong type.

    This is a *configuration* error, raised at ``add``/``import`` time. It is
    deliberately NOT what an unevaluable predicate raises at check time -- see
    ``predicates/base.py`` for why an unevaluable check yields ``UNKNOWN`` instead.
    """


class UnknownPredicateError(ValidwhileError):
    """The contract names a predicate type this build does not implement."""
