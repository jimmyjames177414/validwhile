"""Git-backed predicates: the ones that make this tool worth installing.

``git_paths_unchanged`` is the wedge. "This sentence in CLAUDE.md was true when ``src/auth/**``
was at commit ``abc123``" is a claim a machine can re-check for free, forever, offline.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .. import gitutil
from ..globmatch import matching
from ..models import Memory, ValidityContract
from ..store import STORE_DIRNAME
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


def _evidence(patterns: list[str], paths: Iterable[str]) -> list[str]:
    """The paths a claim rests on. Never validwhile's own store: it changes with every record,
    so a claim that rests on it could never be cleared."""
    return [path for path in matching(patterns, paths) if STORE_DIRNAME not in path.split("/")]


def _versions_read(contract: ValidityContract, patterns: list[str]) -> dict[str, list[Any]]:
    """What ``anchor`` recorded under ``uncommitted``: per path the blobs that were there to
    read, the one on disk first. None stands for a file that was not there."""
    recorded = contract.get("uncommitted")
    if not isinstance(recorded, dict):
        return {}
    return {
        path: versions
        for path, versions in recorded.items()
        if isinstance(versions, list) and versions and _evidence(patterns, [path])
    }


class GitPathsUnchanged(Predicate):
    """Valid while none of ``paths`` changed in git since ``since_commit``.

    A claim remembers the commit it was verified at and, for evidence with changes that were not
    committed then, the versions that were there to read: the one on disk and the staged one.
    ``check`` holds HEAD against those. ``--include-uncommitted`` holds the work tree against
    them as git sees it, which during a commit is the index; evidence that is there as HEAD has
    it is not touched by this commit, and so is no reason to refuse it. When what was read is
    neither committed nor on disk any more, ``check`` says so and passes nothing.
    """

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
        ok, differ, error = gitutil.changed_paths(ctx.repo_root, since_sha, until, ctx.timeout)
        if not ok:
            return unknown(f"git diff failed: {error}")
        pinned = gitutil.tree(ctx.repo_root, since_sha, ctx.timeout)
        head = pinned
        if head_sha != since_sha:
            head = gitutil.tree(ctx.repo_root, head_sha, ctx.timeout)
        if pinned is None or head is None:
            return unknown("git could not list the files of a commit")

        read = _versions_read(contract, patterns)
        moved = _evidence(patterns, differ)
        now: dict[str, str | None] | None = {path: head.get(path) for path in moved}
        if moved and ctx.include_uncommitted:
            now = gitutil.work_tree_blobs(ctx.repo_root, moved, ctx.timeout)
        if now is None:
            return unknown("git could not list the files of the index")
        hits = [path for path in moved if now[path] not in read.get(path, [])]

        # Evidence that is as the pinned commit has it, though something else was read.
        lost: list[str] = []
        waiting = [p for p in read if p not in now and pinned.get(p) not in read[p]]
        if ctx.include_uncommitted:
            hits += [path for path in waiting if head.get(path) != pinned.get(path)]
        elif waiting:
            disk = gitutil.disk_blobs(ctx.repo_root, waiting, ctx.timeout)
            index = gitutil.index_blobs(ctx.repo_root, ctx.timeout) or {}
            lost = [p for p in waiting if {disk.get(p), index.get(p)}.isdisjoint(read[p])]

        # "Unchanged" is only worth something about a file that git can see. A typing mistake
        # or an ignored file would otherwise stay unchanged for ever.
        present = {path for path in pinned if path not in now}
        present.update(path for path, blob in now.items() if blob is not None)
        for path in read.keys() - now.keys():
            if read[path][0] is not None:
                present.add(path)
            elif not ctx.include_uncommitted:
                present.discard(path)  # it was deleted on disk, so nobody read it
        nowhere = [p for p in patterns if not _evidence([p], present)]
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
            "matches_nothing": nowhere,
        }
        if hits:
            return failed(f"{', '.join(patterns)} changed after this was verified", **detail)

        if nowhere:
            return unknown(
                f"{', '.join(nowhere)} matches no file that git tracks; check the path",
                **detail,
            )
        if lost:
            return unknown(
                f"{', '.join(lost)} was read with an edit that is neither committed nor on disk "
                "now; `revalidate` after re-reading it",
                **detail,
            )
        if read:
            return passed(
                f"{', '.join(patterns)} as it was when this was verified "
                f"(edits on top of {gitutil.short(since_sha)})",
                **detail,
            )
        return passed(f"{', '.join(patterns)} unchanged since {gitutil.short(since_sha)}", **detail)

    def anchor(self, memory: Memory, ctx: EvalContext) -> ValidityContract | None:
        head = gitutil.head_commit(ctx.repo_root, ctx.timeout)
        if head is None:
            return None
        patterns = as_patterns(memory.valid_while.get("paths")) or list(memory.evidence)
        params = {k: v for k, v in memory.valid_while.params.items() if k != "uncommitted"}
        params.update(paths=patterns, since_commit=head)
        # Whoever verifies a claim reads the files as they are now, edits included. HEAD alone
        # would not say so, and the commit hook would refuse those very edits again. The staged
        # version counts as well: it is the one that the hook refused.
        differ = gitutil.uncommitted_paths(ctx.repo_root, ctx.timeout)
        index = gitutil.index_blobs(ctx.repo_root, ctx.timeout)
        committed = gitutil.tree(ctx.repo_root, head, ctx.timeout)
        if differ is None or index is None or committed is None:
            return None
        edited = _evidence(patterns, differ)
        disk = gitutil.disk_blobs(ctx.repo_root, edited, ctx.timeout)
        read: dict[str, list[str | None]] = {}
        for path in edited:
            staged = index.get(path)
            read[path] = [disk.get(path, staged)]
            if staged != committed.get(path) and staged not in read[path]:
                read[path].append(staged)
        if read:
            params["uncommitted"] = read
        return ValidityContract(type=memory.valid_while.type, params=params)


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
