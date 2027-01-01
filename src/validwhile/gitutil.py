"""Thin wrapper over the ``git`` CLI.

Deliberately the CLI over ``subprocess`` and not GitPython: one fewer dependency, and the
commands we run are the ones a user can paste into a terminal to check our work themselves.

Every call is non-interactive. ``GIT_TERMINAL_PROMPT=0`` matters: without it a repo with an
authenticated remote can block forever on a credential prompt, and a check that hangs is
worse than a check that says UNKNOWN.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

DEFAULT_TIMEOUT = 20.0


@dataclass(frozen=True)
class GitResult:
    """Outcome of one git invocation. ``ran=False`` means git never started."""

    ran: bool
    code: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.ran and self.code == 0


def git_path() -> str | None:
    """Absolute path to the ``git`` executable, or None if it is not installed."""
    return shutil.which("git")


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_PAGER": "cat",
            "GIT_OPTIONAL_LOCKS": "0",
            "LC_ALL": "C",
        }
    )
    # Credential helpers can prompt or hit the network; neither belongs in a staleness check.
    env.pop("GIT_ASKPASS", None)
    env.pop("SSH_ASKPASS", None)
    return env


def run_git(
    root: Path, args: list[str], timeout: float = DEFAULT_TIMEOUT, stdin: str = ""
) -> GitResult:
    """Run ``git -C <root> <args>``. Never raises for a non-zero exit; see ``GitResult``.

    Git prints file names as bytes, in UTF-8 on every platform unless the name itself is not.
    The locale has no say in it, and a name that is not UTF-8 survives the round trip.
    """
    exe = git_path()
    if exe is None:
        return GitResult(ran=False, code=-1, stdout="", stderr="git executable not found on PATH")
    try:
        completed = subprocess.run(  # noqa: S603 -- argv list, no shell, executable resolved
            [exe, "-C", str(root), *args],
            capture_output=True,
            input=stdin.encode("utf-8", "surrogateescape"),
            timeout=timeout,
            env=_env(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return GitResult(ran=False, code=-1, stdout="", stderr=f"git timed out after {timeout}s")
    except OSError as exc:  # pragma: no cover -- exercised only on a broken git install
        return GitResult(ran=False, code=-1, stdout="", stderr=f"could not run git: {exc}")
    return GitResult(
        ran=True,
        code=completed.returncode,
        stdout=completed.stdout.decode("utf-8", "surrogateescape"),
        stderr=completed.stderr.decode("utf-8", "surrogateescape"),
    )


def is_repo(root: Path, timeout: float = DEFAULT_TIMEOUT) -> bool:
    """True if ``root`` is inside a git work tree."""
    return run_git(root, ["rev-parse", "--is-inside-work-tree"], timeout).ok


def resolve_commit(root: Path, rev: str, timeout: float = DEFAULT_TIMEOUT) -> str | None:
    """Resolve a revision to a full commit sha, or None if it is not a commit here."""
    result = run_git(root, ["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"], timeout)
    if not result.ok:
        return None
    sha = result.stdout.strip()
    return sha or None


def head_commit(root: Path, timeout: float = DEFAULT_TIMEOUT) -> str | None:
    """Full sha of HEAD, or None (unborn branch, not a repo, git missing)."""
    return resolve_commit(root, "HEAD", timeout)


def commit_date(root: Path, sha: str, timeout: float = DEFAULT_TIMEOUT) -> str | None:
    """Author date of ``sha`` as ``YYYY-MM-DD``, or None if it cannot be read."""
    result = run_git(root, ["show", "-s", "--format=%ad", "--date=short", sha], timeout)
    if not result.ok:
        return None
    return result.stdout.strip() or None


def short(sha: str, length: int = 7) -> str:
    """Abbreviate a sha for display without shelling out again."""
    return sha[:length]


def changed_paths(
    root: Path,
    since: str,
    until: str | None,
    timeout: float = DEFAULT_TIMEOUT,
) -> tuple[bool, list[str], str]:
    """Paths that differ between ``since`` and ``until``.

    ``until=None`` compares against the working tree, which subsumes committed, staged and
    unstaged changes -- that is what ``--include-uncommitted`` (and the pre-commit hook) uses.

    Rename detection is on, and BOTH sides of a rename are reported: a claim bound to the old
    path must go stale even though the content moved rather than changed.

    Returns ``(ok, paths, error)``. ``ok=False`` means the diff could not be computed at all,
    which the caller must turn into UNKNOWN rather than into "unchanged".
    """
    args = ["diff", "--name-status", "-M", "-z", since]
    if until is not None:
        args.append(until)
    result = run_git(root, args, timeout)
    if not result.ok:
        return False, [], (result.stderr or result.stdout).strip() or "git diff failed"
    return True, _parse_name_status_z(result.stdout), ""


def _parse_name_status_z(raw: str) -> list[str]:
    """Parse ``git diff --name-status -z`` output.

    The NUL-separated format is: ``STATUS\\0PATH\\0`` for ordinary entries, and
    ``R100\\0OLD\\0NEW\\0`` (likewise ``C`` for copies) for renames. Splitting on NUL and
    walking a cursor is the only safe way to read it -- paths may contain anything except NUL.
    """
    fields = [field for field in raw.split("\0") if field != ""]
    paths: list[str] = []
    index = 0
    while index < len(fields):
        status = fields[index]
        index += 1
        takes_two = status[:1] in {"R", "C"}
        if index >= len(fields):
            break
        paths.append(fields[index])
        index += 1
        if takes_two:
            if index >= len(fields):
                break
            paths.append(fields[index])
            index += 1
    return paths


def tree(root: Path, rev: str, timeout: float = DEFAULT_TIMEOUT) -> dict[str, str] | None:
    """Every file in ``rev`` with its blob sha, or None if git could not list it."""
    result = run_git(root, ["ls-tree", "-r", "-z", "--full-tree", rev], timeout)
    if not result.ok:
        return None
    files: dict[str, str] = {}
    for entry in result.stdout.split("\0"):
        meta, tab, path = entry.partition("\t")
        if tab:
            files[path] = meta.split()[-1]
    return files


def working_blobs(
    root: Path, paths: list[str], timeout: float = DEFAULT_TIMEOUT
) -> dict[str, str | None]:
    """The blob sha git would give each path as it is on disk now; None for a deleted one.

    ``hash-object`` without ``-w`` writes nothing, and it applies the same line-ending filters
    a commit would, so the result compares equal to the sha in the later commit. A path whose
    content cannot be read (a symlink, a submodule) is left out.
    """
    top = run_git(root, ["rev-parse", "--show-toplevel"], timeout)
    if not top.ok:
        return {}
    base = Path(top.stdout.rstrip("\n"))
    blobs: dict[str, str | None] = {}
    for path in paths:
        target = base / path
        # An imported record can name any path; git itself never names one outside the tree.
        if target.is_symlink() or Path(path).is_absolute() or ".." in Path(path).parts:
            continue
        if not target.exists():
            blobs[path] = None
            continue
        result = run_git(base, ["hash-object", "--", path], timeout)
        if result.ok:
            blobs[path] = result.stdout.strip()
    return blobs


def is_shallow(root: Path, timeout: float = DEFAULT_TIMEOUT) -> bool:
    """True if this is a shallow clone, where a missing object proves nothing."""
    result = run_git(root, ["rev-parse", "--is-shallow-repository"], timeout)
    return result.ok and result.stdout.strip() == "true"


def is_ancestor(root: Path, commit: str, of: str, timeout: float = DEFAULT_TIMEOUT) -> bool | None:
    """True/False if ``commit`` is an ancestor of ``of``; None if git could not tell us.

    ``git merge-base --is-ancestor`` exits 0 for yes and 1 for no. Any other exit code is a
    real failure (bad object, corrupt repo) and must not be read as "no".
    """
    result = run_git(root, ["merge-base", "--is-ancestor", commit, of], timeout)
    if not result.ran:
        return None
    if result.code == 0:
        return True
    if result.code == 1:
        return False
    return None
