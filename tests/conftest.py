"""Shared fixtures.

The git fixtures build **real repositories** with the real ``git`` CLI. Nothing about git is
mocked anywhere in this suite, on purpose: the entire value proposition of validwhile is that
the check is real, so a test suite that mocked the check would be testing nothing.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from helpers import FIXED_NOW, commit_all, git, write
from validwhile.models import Memory, Source, ValidityContract, new_id
from validwhile.predicates import EvalContext
from validwhile.states import State
from validwhile.store import Store


@pytest.fixture(scope="session", autouse=True)
def _require_git() -> None:
    if shutil.which("git") is None:  # pragma: no cover -- CI always has git
        pytest.skip("git is not installed; the git predicates cannot be tested honestly")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A real, initialised git repository with one commit."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "--quiet", "--initial-branch=main", ".")
    git(root, "config", "user.email", "test@example.invalid")
    git(root, "config", "user.name", "Test Fixture")
    git(root, "config", "commit.gpgsign", "false")
    write(root, "README.md", "# fixture\n")
    commit_all(root, "initial commit")
    return root


@pytest.fixture
def ctx(repo: Path) -> EvalContext:
    """A default evaluation context: commands disabled, network allowed, fixed clock."""
    return EvalContext(repo_root=repo, now=FIXED_NOW, timeout=15.0)


@pytest.fixture
def make_memory() -> Callable[..., Memory]:
    """Build a Memory with a given contract type and parameters."""

    def factory(
        contract_type: str,
        state: State = State.VALID,
        claim: str = "a claim about the world",
        evidence: list[str] | None = None,
        origin: str = "local",
        **params: object,
    ) -> Memory:
        memory = Memory(
            id=new_id(),
            claim=claim,
            valid_while=ValidityContract(type=contract_type, params=params),
            evidence=list(evidence or []),
            source=Source(kind="human", ref="CLAUDE.md:1"),
            state=state,
        )
        memory.origin = "imported" if origin == "imported" else "local"
        return memory

    return factory


@pytest.fixture
def plain_root(tmp_path: Path) -> Iterator[Path]:
    """A directory with an initialised store and no git repository."""
    root = tmp_path / "plain"
    root.mkdir()
    with Store.create(root):
        pass
    yield root
