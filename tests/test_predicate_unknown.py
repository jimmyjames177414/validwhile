"""THE safety test. An unevaluable predicate must never report a claim as believable.

If this file is failing, the tool is dangerous and must not ship. Every scenario here is a
real thing that happens on a real machine: git is not installed on the CI image, the network
is down, the file is root-owned, the lockfile is half-written, commands are disabled by
policy, the store references a predicate a newer build added.

In every one of them the answer must be UNKNOWN -> ``suspect``. Never ``valid``. And never
``stale`` either: "I could not look" is not evidence that anything changed, and crying wolf
is how a check gets a ``|| true`` bolted onto it.
"""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from helpers import commit_all, write
from validwhile import engine, gitutil
from validwhile.models import Memory
from validwhile.predicates import EvalContext, available, get
from validwhile.states import State, Verdict, next_state

MemoryFactory = Callable[..., Memory]

#: A port nothing listens on. Connecting is refused immediately -- offline and fast.
DEAD_URL = "http://127.0.0.1:1/pricing"


def assert_unknown_means_suspect(memory: Memory, ctx: EvalContext) -> str:
    """Evaluate, assert the verdict is UNKNOWN, and assert the state lands on ``suspect``."""
    result = engine.evaluate(memory, ctx)
    assert result.verdict is Verdict.UNKNOWN, (
        f"expected UNKNOWN, got {result.verdict}: {result.reason}"
    )
    outcome = engine.apply_result(memory, result)
    assert outcome.memory.state is State.SUSPECT
    assert outcome.memory.state is not State.VALID
    return result.reason


# -- git is not installed ---------------------------------------------------------------


def test_missing_git_is_suspect_not_valid(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(repo, "src/auth/middleware.ts", "v1\n")
    head = commit_all(repo, "add auth")
    memory = make_memory("git_paths_unchanged", paths=["src/auth/**"], since_commit=head)

    # Patch at the exact point the code looks for the binary, so this is deterministic on
    # every OS rather than dependent on how `shutil.which` reads an emptied PATH.
    monkeypatch.setattr(gitutil.shutil, "which", lambda *_args, **_kwargs: None)

    reason = assert_unknown_means_suspect(memory, ctx)
    assert "git executable not found" in reason


def test_missing_git_does_not_clear_a_stale_record(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An outage must not make a known-broken claim look merely uncertain."""
    memory = make_memory(
        "git_paths_unchanged", state=State.STALE, paths=["src/auth/**"], since_commit="deadbeef"
    )
    monkeypatch.setattr(gitutil.shutil, "which", lambda *_args, **_kwargs: None)

    outcome = engine.apply_result(memory, engine.evaluate(memory, ctx))
    assert outcome.result.verdict is Verdict.UNKNOWN
    assert outcome.memory.state is State.STALE


def test_not_a_git_repository_is_suspect(plain_root: Path, make_memory: MemoryFactory) -> None:
    from helpers import FIXED_NOW

    ctx = EvalContext(repo_root=plain_root, now=FIXED_NOW)
    memory = make_memory("git_paths_unchanged", paths=["src/**"], since_commit="deadbeef")
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "not a git work tree" in reason


def test_unknown_anchor_commit_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """A shallow clone or a rewritten history means we cannot compare, not that nothing moved."""
    memory = make_memory(
        "git_paths_unchanged",
        paths=["src/auth/**"],
        since_commit="0123456789abcdef0123456789abcdef01234567",
    )
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "not present in this repository" in reason


def test_contract_without_an_anchor_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("git_paths_unchanged", paths=["src/auth/**"])
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "no since_commit anchor" in reason


# -- the network is down ----------------------------------------------------------------


def test_unreachable_url_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("url_etag", url=DEAD_URL, etag='"v1"')
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "unreachable" in reason
    assert "could not verify" in reason


def test_offline_mode_is_suspect_never_valid(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("url_etag", url="https://example.invalid/pricing", etag='"v1"')
    reason = assert_unknown_means_suspect(memory, replace(ctx, offline=True))
    assert "--offline" in reason


def test_non_http_scheme_is_refused(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, tmp_path: Path
) -> None:
    """A file:// URL would turn an imported store into a local file reader."""
    target = tmp_path / "secret.txt"
    target.write_text("secret\n", encoding="utf-8")
    memory = make_memory("url_etag", url=target.as_uri(), etag='"v1"')
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "only http and https" in reason


# -- the file cannot be read ------------------------------------------------------------


def test_unreadable_file_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulated at the read call, so this runs identically on every OS and as any user."""
    target = write(repo, "secrets/config.yml", "key: value\n")
    memory = make_memory("file_checksum", path="secrets/config.yml", sha256="0" * 64)

    def deny(*_args: object, **_kwargs: object) -> object:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "open", deny)
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "could not read" in reason
    assert target.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores file modes")
def test_really_unreadable_file_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """The same thing again with a real chmod, because the simulated one could drift."""
    target = write(repo, "secrets/config.yml", "key: value\n")
    target.chmod(stat.S_IWUSR)
    try:
        memory = make_memory("file_checksum", path="secrets/config.yml", sha256="0" * 64)
        assert_unknown_means_suspect(memory, ctx)
    finally:
        target.chmod(stat.S_IRUSR | stat.S_IWUSR)


def test_a_directory_where_a_file_was_expected_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    (repo / "src" / "auth").mkdir(parents=True)
    memory = make_memory("file_checksum", path="src/auth", sha256="0" * 64)
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "is a directory" in reason


# -- the manifest cannot be parsed ------------------------------------------------------


def test_malformed_lockfile_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "uv.lock", "[[package\nname = broken\n")
    memory = make_memory("dependency_version", package="requests", version="2.32.0")
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "malformed" in reason


def test_absent_lockfile_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("dependency_version", package="requests", version="2.32.0")
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "no supported lockfile" in reason


# -- policy says no ---------------------------------------------------------------------


def test_disabled_commands_are_suspect_not_valid(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """A command we refuse to run has told us nothing, so the claim is unverified."""
    memory = make_memory("command_exit_code", command=["true"])
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "--allow-commands" in reason


def test_missing_command_binary_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("command_exit_code", command=["definitely-not-a-real-binary-9f2c"])
    reason = assert_unknown_means_suspect(memory, replace(ctx, allow_commands=True))
    assert "command not found" in reason


# -- the store references something we do not implement ---------------------------------


def test_unknown_predicate_type_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """A record written by a newer build must not be silently treated as fine."""
    memory = make_memory("quantum_entanglement_intact")
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "unknown predicate type" in reason


def test_a_predicate_that_explodes_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bug in one predicate degrades one record; it does not abort the run or imply health."""
    memory = make_memory("expires_at", at="2099-01-01T00:00:00Z")

    def explode(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("kaboom")

    monkeypatch.setattr(type(get("expires_at")), "evaluate", explode)
    reason = assert_unknown_means_suspect(memory, ctx)
    assert "RuntimeError" in reason


def test_one_bad_predicate_does_not_poison_the_others(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "README.md", "still here\n")
    commit_all(repo, "touch readme")
    good = make_memory("file_exists", claim="the readme exists", paths=["README.md"])
    bad = make_memory("quantum_entanglement_intact", claim="nonsense")

    run = engine.check([good, bad], ctx, workers=2)
    states = {outcome.memory.id: outcome.memory.state for outcome in run.outcomes}
    assert states[good.id] is State.VALID
    assert states[bad.id] is State.SUSPECT


# -- the property, stated over every predicate ------------------------------------------


@pytest.mark.parametrize("predicate_type", available())
def test_every_predicate_with_an_empty_contract_is_suspect(
    predicate_type: str, repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """No predicate may pass on a contract that says nothing. Silence is not confirmation."""
    memory = make_memory(predicate_type)
    result = engine.evaluate(memory, ctx)
    assert result.verdict is not Verdict.PASS, f"{predicate_type} passed on an empty contract"


@pytest.mark.parametrize(
    "state", [s for s in State if s not in {State.INVALIDATED, State.SUPERSEDED}]
)
def test_unknown_from_any_live_state_never_reaches_valid(state: State) -> None:
    assert next_state(state, Verdict.UNKNOWN) is not State.VALID


def test_git_is_actually_installed_here() -> None:
    """Guards the guard: if git were missing, half this suite would pass vacuously."""
    assert shutil.which("git") is not None
