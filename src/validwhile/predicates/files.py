"""Existence predicates.

``lzy02712-spec/agents-md-drift`` already does existence-checking for AGENTS.md, and does it
well; this is the same idea behind the same interface as everything else here, so a store can
mix an existence check with a git check and a dependency check without the user learning three
tools. Nothing about these two predicates is novel.

Wildcards here are resolved by Python's :mod:`glob` (``**`` requires ``recursive=True``, which
we pass). That is a different matcher from :mod:`validwhile.globmatch`, which the git
predicates use against a diff listing -- glob touches the filesystem, globmatch filters
strings. The distinction is documented in ``docs/predicates.md`` because it is exactly the
kind of thing that bites silently.
"""

from __future__ import annotations

import glob as globmod
from pathlib import Path
from typing import Any

from ..models import Memory
from ..pathsafe import resolve_target
from .base import EvalContext, Predicate, PredicateResult, failed, passed, register, unknown
from .git_paths import as_patterns


def _lookup(memory: Memory, ctx: EvalContext) -> tuple[dict[str, list[str]], str | None]:
    """Map each pattern to the paths it matches. Second element is a refusal reason."""
    contract = memory.valid_while
    patterns = as_patterns(contract.get("paths")) or as_patterns(contract.get("path"))
    if not patterns:
        patterns = list(memory.evidence)
    if not patterns:
        return {}, "contract names no paths"

    confine = memory.origin == "imported"
    found: dict[str, list[str]] = {}
    for pattern in patterns:
        base, refusal = resolve_target(ctx.repo_root, pattern, confine=confine)
        if base is None:
            return {}, refusal
        if any(char in pattern for char in "*?["):
            try:
                # glob.glob, not Path.glob: the pattern has already been resolved to an
                # absolute string (that is what makes the containment check meaningful), and
                # Path.glob needs a base directory plus a relative pattern.
                raw_hits = globmod.glob(str(base), recursive=True)  # noqa: PTH207
            except OSError as exc:
                return {}, f"could not expand {pattern!r}: {exc}"
            # CPython's glob returns `<dir>/` for a pattern ending in `/**` even when <dir>
            # does not exist, so an unfiltered result would report a match for a path that is
            # not there -- a false PASS, which is the one direction this tool must never fail
            # in. Regression-tested in tests/test_predicates_files.py.
            found[pattern] = sorted(hit for hit in raw_hits if Path(hit).exists())
        else:
            try:
                found[pattern] = [str(base)] if base.exists() else []
            except OSError as exc:
                return {}, f"could not stat {pattern!r}: {exc}"
    return found, None


class FileExists(Predicate):
    """Valid while every listed path (or glob) still matches at least one thing."""

    type = "file_exists"
    summary = "Every listed path or glob still matches something on disk"
    required = ()

    def evaluate(self, memory: Memory, ctx: EvalContext) -> PredicateResult:
        found, refusal = _lookup(memory, ctx)
        if refusal is not None:
            return unknown(refusal)
        missing = sorted(pattern for pattern, hits in found.items() if not hits)
        detail: dict[str, Any] = {
            "patterns": sorted(found),
            "missing": missing,
            "match_counts": {pattern: len(hits) for pattern, hits in sorted(found.items())},
        }
        if missing:
            return failed(f"no longer present: {', '.join(missing)}", **detail)
        return passed(f"all {len(found)} path(s) still present", **detail)


class FileAbsent(Predicate):
    """Valid while none of the listed paths (or globs) match anything.

    Useful for claims of the form "the legacy module is gone" -- which quietly become false
    the day somebody restores it.
    """

    type = "file_absent"
    summary = "None of the listed paths or globs match anything on disk"
    required = ()

    def evaluate(self, memory: Memory, ctx: EvalContext) -> PredicateResult:
        found, refusal = _lookup(memory, ctx)
        if refusal is not None:
            return unknown(refusal)
        present = sorted(pattern for pattern, hits in found.items() if hits)
        detail: dict[str, Any] = {
            "patterns": sorted(found),
            "present": present,
            "match_counts": {pattern: len(hits) for pattern, hits in sorted(found.items())},
        }
        if present:
            return failed(f"expected absent but found: {', '.join(present)}", **detail)
        return passed(f"all {len(found)} path(s) still absent", **detail)


register(FileExists())
register(FileAbsent())
