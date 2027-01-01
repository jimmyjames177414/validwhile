"""Git predicates against REAL throwaway repositories. Nothing here is mocked.

The realness is the point. A mocked ``git diff`` would prove that our string handling is
self-consistent and prove nothing at all about whether the tool notices that your auth module
changed. Every test in this file builds a repository, makes real commits, and asks the
predicate what it sees.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from helpers import commit_all, git, write
from validwhile import gitutil
from validwhile.engine import revalidate
from validwhile.models import Memory
from validwhile.predicates import EvalContext, get
from validwhile.states import State, Verdict

UNCHANGED = get("git_paths_unchanged")
REACHABLE = get("git_commit_reachable")

MemoryFactory = Callable[..., Memory]


def anchored(
    factory: MemoryFactory, repo: Path, patterns: list[str], since: str | None = None
) -> Memory:
    head = since or gitutil.head_commit(repo)
    assert head is not None
    return factory("git_paths_unchanged", paths=patterns, since_commit=head)


# -- git_paths_unchanged ----------------------------------------------------------------


def test_unchanged_paths_pass(repo: Path, ctx: EvalContext, make_memory: MemoryFactory) -> None:
    write(repo, "src/auth/middleware.ts", "export const verify = () => true;\n")
    commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth/**"])

    write(repo, "docs/guide.md", "unrelated\n")
    commit_all(repo, "docs only")

    result = UNCHANGED.evaluate(memory, ctx)
    assert result.verdict is Verdict.PASS
    assert result.detail["changed"] == []


def test_changed_path_fails_and_names_the_files(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    write(repo, "src/auth/session.ts", "v1\n")
    commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth/**"])

    write(repo, "src/auth/middleware.ts", "v2\n")
    write(repo, "src/auth/session.ts", "v2\n")
    commit_all(repo, "rework auth")

    result = UNCHANGED.evaluate(memory, ctx)
    assert result.verdict is Verdict.FAIL
    assert sorted(result.detail["changed"]) == ["src/auth/middleware.ts", "src/auth/session.ts"]
    assert "changed after this was verified" in result.reason


def test_deleted_path_fails(repo: Path, ctx: EvalContext, make_memory: MemoryFactory) -> None:
    write(repo, "src/auth/legacy.ts", "old\n")
    commit_all(repo, "add legacy auth")
    memory = anchored(make_memory, repo, ["src/auth/**"])

    (repo / "src" / "auth" / "legacy.ts").unlink()
    commit_all(repo, "delete legacy auth")

    result = UNCHANGED.evaluate(memory, ctx)
    assert result.verdict is Verdict.FAIL
    assert "src/auth/legacy.ts" in result.detail["changed"]


def test_rename_fails_for_both_the_old_and_the_new_path(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """A claim bound to the old path must go stale even though the content merely moved."""
    body = "export const verify = () => true;\n" * 20
    write(repo, "src/auth/middleware.ts", body)
    commit_all(repo, "add auth")
    head = gitutil.head_commit(repo)
    assert head is not None

    (repo / "src" / "security").mkdir(parents=True)
    git(repo, "mv", "src/auth/middleware.ts", "src/security/middleware.ts")
    commit_all(repo, "move auth under security")

    old_binding = make_memory("git_paths_unchanged", paths=["src/auth/**"], since_commit=head)
    new_binding = make_memory("git_paths_unchanged", paths=["src/security/**"], since_commit=head)

    assert UNCHANGED.evaluate(old_binding, ctx).verdict is Verdict.FAIL
    assert UNCHANGED.evaluate(new_binding, ctx).verdict is Verdict.FAIL


def test_added_file_under_the_glob_fails(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth/**"])

    write(repo, "src/auth/refresh.ts", "brand new\n")
    commit_all(repo, "add refresh flow")

    result = UNCHANGED.evaluate(memory, ctx)
    assert result.verdict is Verdict.FAIL
    assert result.detail["changed"] == ["src/auth/refresh.ts"]


def test_bare_directory_evidence_covers_files_beneath_it(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth"])

    write(repo, "src/auth/middleware.ts", "v2\n")
    commit_all(repo, "edit auth")

    assert UNCHANGED.evaluate(memory, ctx).verdict is Verdict.FAIL


def test_uncommitted_changes_are_invisible_by_default(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth/**"])

    write(repo, "src/auth/middleware.ts", "edited but not committed\n")

    assert UNCHANGED.evaluate(memory, ctx).verdict is Verdict.PASS


def test_include_uncommitted_sees_the_working_tree(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """This is what makes the pre-commit hook useful: it sees the change being committed."""
    write(repo, "src/auth/middleware.ts", "v1\n")
    commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth/**"])

    write(repo, "src/auth/middleware.ts", "edited but not committed\n")

    result = UNCHANGED.evaluate(memory, replace(ctx, include_uncommitted=True))
    assert result.verdict is Verdict.FAIL
    assert result.detail["compared_to"] == "working tree"


def test_staged_changes_are_seen_with_include_uncommitted(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth/**"])

    write(repo, "src/auth/middleware.ts", "staged edit\n")
    git(repo, "add", "-A")

    assert (
        UNCHANGED.evaluate(memory, replace(ctx, include_uncommitted=True)).verdict is Verdict.FAIL
    )


def test_paths_with_spaces_survive_the_nul_separated_diff(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/auth/token helper.ts", "v1\n")
    commit_all(repo, "add helper with a space in its name")
    memory = anchored(make_memory, repo, ["src/auth/**"])

    write(repo, "src/auth/token helper.ts", "v2\n")
    commit_all(repo, "edit it")

    result = UNCHANGED.evaluate(memory, ctx)
    assert result.verdict is Verdict.FAIL
    assert result.detail["changed"] == ["src/auth/token helper.ts"]


def test_anchor_pins_to_head(repo: Path, ctx: EvalContext, make_memory: MemoryFactory) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    head = commit_all(repo, "add auth")
    memory = make_memory("git_paths_unchanged", paths=["src/auth/**"])

    anchored_contract = UNCHANGED.anchor(memory, ctx)
    assert anchored_contract is not None
    assert anchored_contract.get("since_commit") == head


def test_revalidating_uncommitted_evidence_lets_the_commit_through(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """The way out that the commit hook prints. The claim was re-read with the edit on disk, so
    that edit is part of what was verified: before the commit, during it, and after it."""
    hook = replace(ctx, include_uncommitted=True)
    write(repo, "src/auth/middleware.ts", "v1\n")
    write(repo, "src/auth/old.ts", "old\n")
    commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth/**"])
    write(repo, "src/auth/middleware.ts", "v2\n")
    write(repo, "src/auth/new.ts", "new\n")
    (repo / "src/auth/old.ts").unlink()
    git(repo, "add", "-A")
    assert UNCHANGED.evaluate(memory, hook).verdict is Verdict.FAIL

    assert revalidate(memory, ctx).state is State.VERIFIED
    assert UNCHANGED.evaluate(memory, hook).verdict is Verdict.PASS
    commit_all(repo, "rework auth")
    assert UNCHANGED.evaluate(memory, hook).verdict is Verdict.PASS
    assert UNCHANGED.evaluate(memory, ctx).verdict is Verdict.PASS

    write(repo, "src/auth/middleware.ts", "v3\n")
    result = UNCHANGED.evaluate(memory, hook)
    assert result.verdict is Verdict.FAIL
    assert result.detail["changed"] == ["src/auth/middleware.ts"]
    commit_all(repo, "again")
    assert UNCHANGED.evaluate(memory, ctx).verdict is Verdict.FAIL


@pytest.mark.parametrize(
    ("then", "hook"),
    [
        ("v3\n", Verdict.FAIL),
        # Undone. The hook cannot tell this from an edit that pre-commit put aside, and a commit
        # that leaves the file alone must pass.
        ("v1\n", Verdict.PASS),
    ],
)
def test_only_the_edit_that_was_seen_is_let_through(
    repo: Path,
    ctx: EvalContext,
    make_memory: MemoryFactory,
    then: str,
    hook: Verdict,
) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth/**"])
    write(repo, "src/auth/middleware.ts", "v2\n")
    revalidate(memory, ctx)

    write(repo, "src/auth/middleware.ts", then)

    # HEAD did not change, but what was read is nowhere, so `check` cannot call it valid.
    assert UNCHANGED.evaluate(memory, ctx).verdict is Verdict.UNKNOWN
    assert UNCHANGED.evaluate(memory, replace(ctx, include_uncommitted=True)).verdict is hook


def test_a_later_revalidate_forgets_the_earlier_edits(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth/**"])
    write(repo, "src/auth/middleware.ts", "v2\n")
    revalidate(memory, ctx)
    assert memory.valid_while.get("uncommitted")
    commit_all(repo, "rework auth")
    revalidate(memory, ctx)
    assert memory.valid_while.get("uncommitted") is None


@pytest.mark.parametrize("bad", ["src/atuh/**", "src/auth/middelware.ts", "notes.db"])
def test_evidence_that_matches_no_tracked_file_is_unknown(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, bad: str
) -> None:
    """A typo never changes, and neither does an ignored file as far as git can tell. One good
    pattern beside it must not cover for it."""
    write(repo, "src/auth/middleware.ts", "v1\n")
    write(repo, ".gitignore", "notes.db\n")
    write(repo, "notes.db", "x\n")
    commit_all(repo, "add auth")

    for patterns in ([bad], ["src/auth/**", bad]):
        memory = anchored(make_memory, repo, patterns)
        for context in (ctx, replace(ctx, include_uncommitted=True)):
            result = UNCHANGED.evaluate(memory, context)
            assert result.verdict is Verdict.UNKNOWN
            assert bad in result.reason
        assert revalidate(memory, ctx).state is State.SUSPECT


def test_evidence_that_is_staged_but_not_committed_counts(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    git(repo, "add", "-A")
    memory = anchored(make_memory, repo, ["src/auth/**"])
    assert revalidate(memory, ctx).state is State.VERIFIED


@pytest.mark.parametrize("commit_first", [True, False])
def test_evidence_that_was_deleted_is_a_change_and_cannot_be_revalidated(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, commit_first: bool
) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth/**"])
    (repo / "src/auth/middleware.ts").unlink()
    hook = replace(ctx, include_uncommitted=True)
    if commit_first:
        commit_all(repo, "drop auth")
    assert UNCHANGED.evaluate(memory, hook).verdict is Verdict.FAIL
    assert revalidate(memory, ctx).state is not State.VERIFIED
    if not commit_first:
        commit_all(repo, "drop auth")
    assert UNCHANGED.evaluate(memory, ctx).verdict is not Verdict.PASS


def test_detail_carries_the_shas_and_date_the_report_prints(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    since = commit_all(repo, "add auth")
    memory = anchored(make_memory, repo, ["src/auth/**"], since=since)
    write(repo, "src/auth/middleware.ts", "v2\n")
    head = commit_all(repo, "edit auth")

    detail = UNCHANGED.evaluate(memory, ctx).detail
    assert detail["since"] == since
    assert detail["head"] == head
    assert detail["since_short"] == since[:7]
    assert len(str(detail["since_date"])) == len("2026-09-02")


# -- git_commit_reachable ---------------------------------------------------------------


def test_reachable_commit_passes(repo: Path, ctx: EvalContext, make_memory: MemoryFactory) -> None:
    first = gitutil.head_commit(repo)
    assert first is not None
    write(repo, "later.txt", "later\n")
    commit_all(repo, "a later commit")

    memory = make_memory("git_commit_reachable", commit=first)
    result = REACHABLE.evaluate(memory, ctx)
    assert result.verdict is Verdict.PASS


def test_commit_on_an_unmerged_branch_is_not_reachable_from_main(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    git(repo, "checkout", "--quiet", "-b", "sidebranch")
    write(repo, "side.txt", "side\n")
    side = commit_all(repo, "work on a side branch")
    git(repo, "checkout", "--quiet", "main")

    memory = make_memory("git_commit_reachable", commit=side, ref="main")
    result = REACHABLE.evaluate(memory, ctx)
    assert result.verdict is Verdict.FAIL
    assert "no longer an ancestor" in result.reason


def test_commit_dropped_by_a_rewrite_fails(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """The case a path diff cannot catch: the evidence commit stopped existing."""
    write(repo, "temp.txt", "will be rewritten away\n")
    doomed = commit_all(repo, "a commit that is about to be dropped")
    memory = make_memory("git_commit_reachable", commit=doomed)

    assert REACHABLE.evaluate(memory, ctx).verdict is Verdict.PASS

    git(repo, "reset", "--quiet", "--hard", "HEAD~1")
    git(repo, "reflog", "expire", "--expire=now", "--all")
    git(repo, "gc", "--prune=now", "--quiet")

    result = REACHABLE.evaluate(memory, ctx)
    assert result.verdict is Verdict.FAIL
    assert "no longer in this repository" in result.reason


def test_reachable_anchor_pins_the_ref(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    head = gitutil.head_commit(repo)
    memory = make_memory("git_commit_reachable", commit="deadbeef")
    contract = REACHABLE.anchor(memory, ctx)
    assert contract is not None
    assert contract.get("commit") == head


# -- gitutil internals worth pinning ----------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("M\0a.txt\0", ["a.txt"]),
        ("A\0a.txt\0D\0b.txt\0", ["a.txt", "b.txt"]),
        ("R100\0old.txt\0new.txt\0", ["old.txt", "new.txt"]),
        ("C75\0src.txt\0copy.txt\0M\0z.txt\0", ["src.txt", "copy.txt", "z.txt"]),
        ("", []),
        ("M\0", []),
    ],
)
def test_name_status_parser(raw: str, expected: list[str]) -> None:
    assert gitutil._parse_name_status_z(raw) == expected
