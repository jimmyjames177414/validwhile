"""What the commit hook lets through, for every state the evidence can be in.

Two things must hold in every row. A commit that leaves the evidence alone is never refused.
And when a commit is refused, the commands that the refusal prints open the door.

``committing`` does what the pre-commit program does around a hook: it puts edits that are not
staged aside, so that the hook finds the files as they are about to be committed.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from helpers import commit_all, git, write
from validwhile import cli, gitutil
from validwhile.store import Store

HOOK = ["check", "--include-uncommitted", "--offline", "--no-write"]

#: What happened to ``src/auth.ts`` and is not committed yet.
SITUATIONS = [
    "clean",
    "edited",
    "staged",
    "edited after staging",
    "edit undone after staging",
    "renamed",
    "deleted",
    "new",
]


@contextmanager
def committing(repo: Path) -> Iterator[None]:
    patch = repo.parent / "unstaged.patch"
    git(repo, "diff", "--binary", "--no-renames", f"--output={patch}")
    git(repo, "checkout-index", "--all", "--force")
    try:
        yield
    finally:
        if patch.stat().st_size:
            git(repo, "apply", "--whitespace=nowarn", str(patch))


def hook(repo: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, str]:
    capsys.readouterr()
    with committing(repo):
        code = cli.main([*HOOK, *extra, "--root", str(repo)])
    return code, capsys.readouterr().out


def run(repo: Path, *args: str) -> int:
    return cli.main([*args, "--root", str(repo)])


@pytest.fixture
def project(repo: Path) -> Path:
    write(repo, "src/auth.ts", "one\ntwo\nthree\nfour\n")
    write(repo, "src/b.ts", "b\n")
    write(repo, ".git/info/exclude", ".validwhile/\n")
    commit_all(repo, "add auth")
    assert run(repo, "init") == 0
    return repo


def arrange(repo: Path, situation: str) -> None:
    if situation in {"staged", "edited after staging", "edit undone after staging"}:
        write(repo, "src/auth.ts", "one\nTWO\nthree\nfour\n")
        git(repo, "add", "-A")
    if situation in {"edited", "edited after staging"}:
        write(repo, "src/auth.ts", "one\nTWO\nthree\nFOUR\n")
    elif situation == "edit undone after staging":
        write(repo, "src/auth.ts", "one\ntwo\nthree\nfour\n")
    elif situation == "renamed":
        git(repo, "mv", "src/auth.ts", "src/login.ts")
    elif situation == "deleted":
        (repo / "src/auth.ts").unlink()
    elif situation == "new":
        write(repo, "src/new.ts", "new\n")


def stage(repo: Path, situation: str, *, touches: bool) -> None:
    """Stage a commit that holds the evidence as it is, or one that only holds the README."""
    if not touches:
        git(repo, "reset", "--quiet")
    elif situation not in {"edited after staging", "edit undone after staging"}:
        git(repo, "add", "-A")
    write(repo, "README.md", "# another subject\n")
    git(repo, "add", "README.md")


def follow_the_advice(repo: Path, printed: str) -> None:
    """Type every command that the report prints."""
    commands = re.findall(r'validwhile (revalidate|invalidate) (\w+)(?: --reason "(.+)")?', printed)
    assert commands, printed
    for verb, memory_id, reason in commands:
        assert run(repo, verb, memory_id, *(["--reason", reason] if reason else [])) == 0


@pytest.mark.parametrize("touches", [True, False])
@pytest.mark.parametrize("situation", SITUATIONS)
def test_a_fact_from_before_the_edit(
    project: Path, capsys: pytest.CaptureFixture[str], situation: str, touches: bool
) -> None:
    evidence = "src/**" if situation == "new" else "src/auth.ts"
    assert run(project, "add", "Users log in with a password", "--evidence", evidence) == 0
    arrange(project, situation)
    stage(project, situation, touches=touches)

    code, printed = hook(project, capsys)
    assert code == (1 if touches and situation != "clean" else 0), printed
    if code:
        follow_the_advice(project, printed)
        code, printed = hook(project, capsys)
        assert code == 0, printed
    git(project, "commit", "--quiet", "-m", "a commit")
    assert run(project, "check", "--no-write") == 0


@pytest.mark.parametrize("touches", [True, False])
@pytest.mark.parametrize("situation", SITUATIONS)
def test_a_fact_made_with_the_edit_on_disk(
    project: Path, capsys: pytest.CaptureFixture[str], situation: str, touches: bool
) -> None:
    """Nothing changed since the files were read, so no commit of them is refused, not even by
    the strict hook."""
    arrange(project, situation)
    evidence = {"renamed": "src/login.ts", "deleted": "src", "new": "src/new.ts"}.get(
        situation, "src/auth.ts"
    )
    assert run(project, "add", "Users log in with a password", "--evidence", evidence) == 0
    with Store.open(project) as store:
        assert [memory.state.value for memory in store.all()] == ["verified"]
    stage(project, situation, touches=touches)

    code, printed = hook(project, capsys, "--strict")
    assert code == 0, printed
    git(project, "commit", "--quiet", "-m", "a commit")
    assert run(project, "check", "--no-write", "--strict") == 0


def test_revalidate_with_an_unfinished_edit_does_not_block_other_commits(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(project, "add", "Users log in with a password", "--evidence", "src/auth.ts")
    arrange(project, "staged")
    git(project, "commit", "--quiet", "-m", "change the login")
    assert run(project, "check") == 1
    write(project, "src/auth.ts", "unfinished\n")
    assert run(project, "revalidate", "--all-stale") == 0

    stage(project, "edited", touches=False)
    code, printed = hook(project, capsys)
    assert code == 0, printed


def test_a_commit_that_takes_back_what_was_read_is_refused(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The evidence is then as it was in the pinned commit, but this commit does change it."""
    arrange(project, "staged")
    run(project, "add", "Users log in with a passkey", "--evidence", "src/auth.ts")
    git(project, "commit", "--quiet", "-m", "change the login")
    write(project, "src/auth.ts", "one\ntwo\nthree\nfour\n")
    git(project, "add", "-A")

    code, printed = hook(project, capsys)
    assert code == 1
    follow_the_advice(project, printed)
    assert hook(project, capsys)[0] == 0


@pytest.mark.parametrize("committed", [True, False])
@pytest.mark.parametrize("situation", ["renamed", "deleted"])
def test_evidence_that_is_gone_names_a_way_out_that_works(
    project: Path, capsys: pytest.CaptureFixture[str], situation: str, committed: bool
) -> None:
    run(
        project,
        *("add", "Users log in with a password"),
        *("--evidence", "src/auth.ts", "--evidence", "src/b.ts"),
    )
    arrange(project, situation)
    git(project, "add", "-A")
    if committed:
        git(project, "commit", "--quiet", "-m", "no more auth.ts")

    code, printed = hook(project, capsys)
    assert code == 1
    assert "validwhile revalidate" not in printed
    assert "src/auth.ts matches no file git tracks now" in printed

    # Whoever types it all the same is told the same.
    assert run(project, "revalidate", "--all-stale") == 0
    with Store.open(project) as store:
        (memory,) = store.all()
    capsys.readouterr()
    run(project, "revalidate", memory.id)
    assert "validwhile invalidate" in capsys.readouterr().out

    follow_the_advice(project, printed)
    if situation == "renamed":
        run(project, "add", "Users log in with a password", "--evidence", "src/login.ts")
    code, printed = hook(project, capsys, "--strict")
    assert code == 0, printed


def test_a_committed_store_has_to_be_staged_and_the_refusal_says_so(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(project, "add", "Users log in with a password", "--evidence", "src/auth.ts")
    arrange(project, "staged")
    assert "git add" not in hook(project, capsys)[1]

    write(project, ".git/info/exclude", "")
    git(project, "add", ".validwhile")
    code, printed = hook(project, capsys)
    assert code == 1
    advice = re.search(r"git add (\S*\.validwhile)", printed)
    assert advice, printed
    with Store.open(project) as store:
        (memory,) = store.all()
    run(project, "revalidate", memory.id)
    assert hook(project, capsys)[0] == 1, "the hook sees the staged store, the old one"
    git(project, "add", advice[1])
    assert hook(project, capsys)[0] == 0


def test_the_store_is_never_evidence(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """It changes whenever a fact is verified, so a fact about it could never be cleared."""
    git(project, "add", "--force", ".validwhile")
    git(project, "commit", "--quiet", "-m", "commit the store")
    run(project, "add", "All of it", "--evidence", "**")
    git(project, "add", "--force", ".validwhile")
    code, printed = hook(project, capsys)
    assert code == 0, printed


def test_a_submodule_and_a_symlink_can_be_cleared_too(
    project: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "--quiet", ".")
    git(other, "config", "user.email", "test@example.invalid")
    git(other, "config", "user.name", "Test Fixture")
    write(other, "a.txt", "a\n")
    commit_all(other, "one")
    git(project, "-c", "protocol.file.allow=always", "clone", "--quiet", str(other), "vendor/sub")
    git(project / "vendor/sub", "config", "user.email", "test@example.invalid")
    git(project / "vendor/sub", "config", "user.name", "Test Fixture")
    try:
        (project / "vendor/link").symlink_to("../src/auth.ts")
    except OSError:
        pytest.skip("no right to make a symlink here")
    commit_all(project, "vendor")
    run(project, "add", "about the vendored code", "--evidence", "vendor")

    write(project, "vendor/sub/a.txt", "somebody works in it\n")
    assert run(project, *HOOK, "--strict") == 0

    commit_all(project / "vendor/sub", "two")
    (project / "vendor/link").unlink()
    (project / "vendor/link").symlink_to("../src/b.ts")
    for stage_it in (False, True):
        if stage_it:
            git(project, "add", "-A")
        capsys.readouterr()
        code = run(project, *HOOK)
        assert code == 1
        follow_the_advice(project, capsys.readouterr().out)
        assert run(project, *HOOK, "--strict") == 0
        with Store.open(project) as store:
            (memory,) = store.all()
            memory.valid_while.params.pop("uncommitted")
            store.put(memory)


# -- file names ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["あ.txt", 'quo"te.txt', "line\nbreak.txt", "caf\udce9.txt"])
def test_an_odd_file_name_is_evidence_like_any_other(
    project: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    try:
        write(project, f"src/{name}", "v1\n")
        commit_all(project, "an odd name")
    except (OSError, UnicodeError, subprocess.CalledProcessError):
        pytest.skip("this file system, or git on it, does not take the name")
    run(project, "add", "about another file", "--evidence", "src/auth.ts")
    run(project, "add", "about all of them", "--evidence", "src/**")
    assert hook(project, capsys, "--strict")[0] == 0

    write(project, f"src/{name}", "v2\n")
    expected = git(project, "hash-object", "--", f"src/{name}").strip()
    paths = [f"src/{name}", "src/auth.ts"]
    assert gitutil.disk_blobs(project, paths)[f"src/{name}"] == expected
    git(project, "add", "-A")
    code, printed = hook(project, capsys)
    assert code == 1
    assert "STALE   (1)" in printed
    follow_the_advice(project, printed)
    code, printed = hook(project, capsys, "--strict")
    assert code == 0, printed


def test_a_report_with_a_name_the_terminal_cannot_show_is_still_printed(project: Path) -> None:
    """A console or a pipe on Windows is often not UTF-8; the report must not end in a crash."""
    import os
    import sys

    write(project, "src/あ.txt", "v1\n")
    commit_all(project, "a Japanese name")
    run(project, "add", "about all of them", "--evidence", "src/**")
    write(project, "src/あ.txt", "v2\n")
    completed = subprocess.run(
        [sys.executable, "-m", "validwhile", *HOOK, "--root", str(project)],
        capture_output=True,
        env={**os.environ, "PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0"},
        check=False,
    )
    assert completed.returncode == 1, completed.stderr
    assert b"\\u3042.txt" in completed.stdout


def test_a_path_typed_in_another_normal_form_is_the_same_path(project: Path) -> None:
    """macOS completes `é` as two characters, and git reports it as one."""
    write(project, "src/caf\u00e9.ts", "v1\n")
    commit_all(project, "an accent")
    run(project, "add", "about the accent", "--evidence", "src/cafe\u0301.ts")
    assert run(project, "check", "--strict") == 0
