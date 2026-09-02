"""Git-backed predicates: the ones that make this tool worth installing.

``git_paths_unchanged`` is the wedge. "This sentence in CLAUDE.md was true when ``src/auth/**``
was at commit ``abc123``" is a claim a machine can re-check for free, forever, offline.
"""

from __future__ import annotations

from typing import Any

from .. import gitutil
from ..globmatch import matching
from ..models import Memory, ValidityContract
from .base import EvalContext, Predicate, PredicateResult, failed, passed, register, unknown

#: How many changed paths to name in the report before saying "and N more".
MAX_REPORTED_PATHS = 20


def as_patterns(value: Any) -> list[str]:
    """Accept a single pattern or a list of them; ignore anything that is not a string."""
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str) and item]
    return []


class GitPathsUnchanged(Predicate):
    """Valid while none of ``paths`` changed in git since ``since_commit``."""

    type = "git_paths_unchanged"
    summary = "Evidence paths have not changed in git since a pinned commit"
    required = ("paths", "since_commit")

    def evaluate(self, memory: Memory, ctx: EvalContext) -> PredicateResult:
        contract = memory.valid_while
        patterns = as_patterns(contract.get("paths")) or list(memory.evidence)
        if not patterns:
            return unknown("contract names no paths to check")

        since = contract.get("since_commit")
        if not isinstance(since, str) or not since:
            return unknown("contract has no since_commit anchor; run `validwhile revalidate`")

        if gitutil.git_path() is None:
            return unknown("git executable not found on PATH, so nothing could be compared")
        if not gitutil.is_repo(ctx.repo_root, ctx.timeout):
            return unknown(f"{ctx.repo_root} is not a git work tree")

        since_sha = gitutil.resolve_commit(ctx.repo_root, since, ctx.timeout)
        if since_sha is None:
            return unknown(
                f"commit {gitutil.short(since)} is not present in this repository "
                "(shallow clone, or history was rewritten)"
            )
        head_sha = gitutil.head_commit(ctx.repo_root, ctx.timeout)
        if head_sha is None:
            return unknown("repository has no commits (unborn HEAD)")

        until = None if ctx.include_uncommitted else "HEAD"
        ok, changed, error = gitutil.changed_paths(ctx.repo_root, since_sha, until, ctx.timeout)
        if not ok:
            return unknown(f"git diff failed: {error}")

        hits = matching(patterns, changed)
        detail: dict[str, Any] = {
            "paths": patterns,
            "since": since_sha,
            "since_short": gitutil.short(since_sha),
            "since_date": gitutil.commit_date(ctx.repo_root, since_sha, ctx.timeout),
            "head": head_sha,
            "head_short": gitutil.short(head_sha),
            "compared_to": "working tree" if ctx.include_uncommitted else "HEAD",
            "changed": hits[:MAX_REPORTED_PATHS],
            "changed_count": len(hits),
        }
        if hits:
            return failed(f"{', '.join(patterns)} changed after this was verified", **detail)
        return passed(f"{', '.join(patterns)} unchanged since {gitutil.short(since_sha)}", **detail)

    def anchor(self, memory: Memory, ctx: EvalContext) -> ValidityContract | None:
        head = gitutil.head_commit(ctx.repo_root, ctx.timeout)
        if head is None:
            return None
        patterns = as_patterns(memory.valid_while.get("paths")) or list(memory.evidence)
        return memory.valid_while.with_params(paths=patterns, since_commit=head)


class GitCommitReachable(Predicate):
    """Valid while ``commit`` is still an ancestor of ``ref`` (default HEAD).

    Catches the case a path diff cannot: a force-push or a rebase that dropped the commit the
    claim was anchored to. The evidence did not change -- it stopped existing.
    """

    type = "git_commit_reachable"
    summary = "A pinned commit is still reachable from a ref (survives rebase/force-push)"
    required = ("commit",)

    def evaluate(self, memory: Memory, ctx: EvalContext) -> PredicateResult:
        contract = memory.valid_while
        commit = contract.get("commit")
        if not isinstance(commit, str) or not commit:
            return unknown("contract has no commit to check")
        ref = contract.get("ref") or "HEAD"
        if not isinstance(ref, str):
            return unknown("contract ref must be a string")

        if gitutil.git_path() is None:
            return unknown("git executable not found on PATH, so nothing could be compared")
        if not gitutil.is_repo(ctx.repo_root, ctx.timeout):
            return unknown(f"{ctx.repo_root} is not a git work tree")

        ref_sha = gitutil.resolve_commit(ctx.repo_root, ref, ctx.timeout)
        if ref_sha is None:
            return unknown(f"ref {ref!r} does not resolve to a commit here")

        detail: dict[str, Any] = {"commit": commit, "ref": ref, "ref_sha": ref_sha}
        commit_sha = gitutil.resolve_commit(ctx.repo_root, commit, ctx.timeout)
        if commit_sha is None:
            # A missing object means either "rewritten away" or "never fetched". Only the
            # first is a real failure, and only a full clone can tell the two apart.
            if gitutil.is_shallow(ctx.repo_root, ctx.timeout):
                return unknown(
                    f"commit {gitutil.short(commit)} is absent, but this is a shallow clone "
                    "so its absence proves nothing",
                    **detail,
                )
            return failed(
                f"commit {gitutil.short(commit)} is no longer in this repository", **detail
            )

        detail["commit_sha"] = commit_sha
        reachable = gitutil.is_ancestor(ctx.repo_root, commit_sha, ref_sha, ctx.timeout)
        if reachable is None:
            return unknown(
                f"git could not determine whether {gitutil.short(commit)} is an ancestor",
                **detail,
            )
        if reachable:
            return passed(f"{gitutil.short(commit_sha)} is still an ancestor of {ref}", **detail)
        return failed(
            f"{gitutil.short(commit_sha)} is no longer an ancestor of {ref} "
            "(history was rewritten)",
            **detail,
        )

    def anchor(self, memory: Memory, ctx: EvalContext) -> ValidityContract | None:
        ref = memory.valid_while.get("ref") or "HEAD"
        sha = gitutil.resolve_commit(ctx.repo_root, str(ref), ctx.timeout)
        if sha is None:
            return None
        return memory.valid_while.with_params(commit=sha, ref=ref)


register(GitPathsUnchanged())
register(GitCommitReachable())
