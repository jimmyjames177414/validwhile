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
from validwhile import cli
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


# -- file names ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["あ.txt", 'quo"te.txt', "line\nbreak.txt", "caf\udce9.txt"])
def test_an_odd_file_name_is_evidence_like_any_other(
    project: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    try:
        write(project, f"src/{name}", "v1\n")
    except (OSError, UnicodeError):
        pytest.skip("this file system does not take the name")
    commit_all(project, "an odd name")
    run(project, "add", "about another file", "--evidence", "src/auth.ts")
    run(project, "add", "about all of them", "--evidence", "src/**")
    assert hook(project, capsys, "--strict")[0] == 0

    write(project, f"src/{name}", "v2\n")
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
