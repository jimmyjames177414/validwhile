"""Resolving a path named by a record, without letting a record from a stranger roam.

A store you authored may legitimately point outside the repo -- a shared config, a vendored
checkout. A store you *imported* may not: an attacker who can put a record in front of you
should not be able to probe ``/home/you/.ssh/`` for existence, one predicate at a time.

So the rule is: local records resolve anywhere; imported records are confined to the repo
root, and an escape attempt is reported as UNKNOWN with a reason that names the record.
"""

from __future__ import annotations

from pathlib import Path


def resolve_target(root: Path, raw: str, *, confine: bool) -> tuple[Path | None, str | None]:
    """Resolve ``raw`` against ``root``.

    Returns ``(path, None)`` on success or ``(None, reason)`` when the path is refused. The
    reason is meant to be shown to a user verbatim.
    """
    if not raw:
        return None, "empty path in contract"
    candidate = Path(raw)
    resolved = (candidate if candidate.is_absolute() else root / candidate).expanduser()
    try:
        # strict=False so a not-yet-existing path still normalises; symlink hops are followed
        # here, which is what makes the containment check meaningful.
        normalised = resolved.resolve()
        base = root.resolve()
    except OSError as exc:
        return None, f"could not resolve path {raw!r}: {exc}"

    if confine and not _is_within(normalised, base):
        return None, (
            f"refusing to read {raw!r}: it resolves outside {base} and this record was "
            "imported (see SECURITY.md)"
        )
    return normalised, None


def _is_within(path: Path, base: Path) -> bool:
    if path == base:
        return True
    try:
        path.relative_to(base)
    except ValueError:
        return False
    return True
