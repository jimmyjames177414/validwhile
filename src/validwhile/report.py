"""Rendering a check run, for humans and for machines.

The human format leads with what is wrong and ends with a count, because the common case is a
CI log somebody skims. Every stale entry ends with a copy-pasteable command, since a report
that tells you there is a problem but not what to type is only half a tool.

No ANSI colour. Output that survives a pipe, a log aggregator and a paste into an issue is
worth more than output that is pretty in one terminal.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .engine import CheckOutcome, CheckRun
from .states import State

REPORT_SCHEMA_VERSION = "0.1"

#: Order sections worst-first.
_SECTIONS: tuple[State, ...] = (State.STALE, State.SUSPECT)
_QUIET: tuple[State, ...] = (
    State.VALID,
    State.VERIFIED,
    State.PROPOSED,
    State.SUPERSEDED,
    State.INVALIDATED,
)

_MAX_LISTED_PATHS = 6


def render_text(run: CheckRun, *, verbose: bool = False, stage: str | None = None) -> str:
    """The human report. ``verbose`` also lists healthy records instead of counting them.

    ``stage`` is the store's path when the store itself is committed: a hook then sees only what
    is staged of it.
    """
    lines: list[str] = []
    counts = run.counts()
    ids = [memory.id for memory in (*(o.memory for o in run.outcomes), *run.retired)]

    for state in _SECTIONS:
        outcomes = run.by_state(state)
        if not outcomes:
            continue
        lines.append("")
        lines.append(_heading(state, len(outcomes)))
        for outcome in outcomes:
            lines.extend(_render_entry(outcome, short_id(outcome.memory.id, ids)))

    if verbose:
        for state in _QUIET:
            outcomes = run.by_state(state)
            if not outcomes:
                continue
            lines.append("")
            lines.append(_heading(state, len(outcomes)))
            for outcome in outcomes:
                lines.append(f'  "{outcome.memory.claim}"')
                lines.append(f"    why      {outcome.result.reason}")
    else:
        quiet = [(state, counts[state]) for state in _QUIET if counts[state]]
        if quiet:
            lines.append("")
            lines.append("  ".join(f"{state.value.upper()} ({n})" for state, n in quiet))

    lines.append("")
    lines.append(_summary(run))
    if stage is not None and run.needs_attention:
        lines.append(f"The store is committed too: `git add {stage}` after an action, or the")
        lines.append("commit hook still sees the old one.")
    return "\n".join(lines).strip("\n") + "\n"


def short_id(memory_id: str, ids: Iterable[str]) -> str:
    """The shortest prefix, 8 characters or more, that names this record and no other.

    A ULID starts with the time, so records added within the same second share their first
    characters, and `scan-rules --apply` adds a whole file's worth at once.
    """
    others = [other for other in ids if other != memory_id]
    length = 8
    while length < len(memory_id) and any(o.startswith(memory_id[:length]) for o in others):
        length += 1
    return memory_id[:length]


def _heading(state: State, count: int) -> str:
    # Width 8: the longest state name is SUSPECT at 7, so every heading keeps at least one
    # space before the count and the section labels line up down the report.
    return f"{state.value.upper():<8}({count})"


def _summary(run: CheckRun) -> str:
    if run.total == 0:
        return "No memories in this store yet. Add one with `validwhile add`."
    noun = "memory" if run.total == 1 else "memories"
    if run.needs_attention == 0:
        return f"{run.total} {noun} checked, none need attention."
    verb = "needs" if run.needs_attention == 1 else "need"
    return f"{run.needs_attention} of {run.total} {noun} {verb} attention."


def _render_entry(outcome: CheckOutcome, short: str) -> list[str]:
    memory = outcome.memory
    detail = outcome.result.detail
    lines = [f'  "{memory.claim}"', f"    why      {outcome.result.reason}"]

    changed = detail.get("changed")
    if isinstance(changed, list) and changed:
        shown = ", ".join(str(item) for item in changed[:_MAX_LISTED_PATHS])
        total = int(detail.get("changed_count", len(changed)))
        if total > _MAX_LISTED_PATHS:
            shown += f" (+{total - _MAX_LISTED_PATHS} more)"
        lines.append(f"    changed  {shown}")

    since_short = detail.get("since_short")
    head_short = detail.get("head_short")
    if since_short and head_short:
        since_date = detail.get("since_date")
        stamp = f" ({since_date})" if since_date else ""
        compared = detail.get("compared_to", "HEAD")
        lines.append(f"    since    {since_short}{stamp} -> {compared} {head_short}")

    missing = detail.get("missing")
    if isinstance(missing, list) and missing:
        lines.append(f"    missing  {', '.join(str(item) for item in missing)}")

    if memory.source.ref:
        lines.append(f"    source   {memory.source.ref}")

    lines.append(f"    id       {memory.id}")
    lines.extend(render_action(outcome, short))
    return lines


def render_action(outcome: CheckOutcome, short: str) -> list[str]:
    """What to type next. Never a command that cannot help."""
    gone = outcome.result.detail.get("matches_nothing")
    if isinstance(gone, list) and gone:
        return [
            f"    action   {', '.join(map(str, gone))} matches no file git tracks now, so",
            "             `revalidate` cannot help. Retire this one:",
            f'             validwhile invalidate {short} --reason "evidence is gone"',
            "             Still true? `validwhile add` it again with the path of its evidence now.",
        ]
    if outcome.state is State.STALE:
        return [f"    action   validwhile revalidate {short}   # after re-reading it"]
    return ["    action   could not verify; treat as unverified until it can be"]


def render_json(run: CheckRun, *, exit_code: int) -> dict[str, Any]:
    """The machine report. Matches ``schemas/check-report.schema.json``."""
    from . import __version__

    counts = run.counts()
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "tool": {"name": "validwhile", "version": __version__},
        "root": str(run.root),
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "counts": {state.value: counts[state] for state in State},
        "total": run.total,
        "needs_attention": run.needs_attention,
        "exit_code": exit_code,
        "results": [outcome.to_json() for outcome in run.outcomes],
    }


def render_list(memories: list[Any]) -> str:
    """One line per memory for ``validwhile list``."""
    if not memories:
        return "(no memories)\n"
    width = max(len(memory.state.value) for memory in memories)
    lines = [
        f"{memory.id}  {memory.state.value:<{width}}  {memory.valid_while.type:<22}  {memory.claim}"
        for memory in memories
    ]
    return "\n".join(lines) + "\n"
