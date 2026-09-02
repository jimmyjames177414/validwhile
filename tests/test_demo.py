"""The README's demo, run for real.

A demo that is only ever run by hand rots. This runs the actual script as a subprocess and
asserts the two things the README claims about it: that it ends with a stale claim and exit
code 1, and that it does all of that with no network access whatsoever.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import commit_all, write
from validwhile import engine
from validwhile.models import Memory, ValidityContract, new_id, utcnow
from validwhile.predicates import EvalContext
from validwhile.states import Verdict

DEMO = Path(__file__).resolve().parents[1] / "examples" / "stale_claude_md" / "demo.py"


def run_demo(env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(DEMO)],
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
        env=env,
    )


def test_the_demo_ends_with_a_stale_claim_and_exit_one() -> None:
    result = run_demo()
    assert result.returncode == 1, result.stderr
    assert "STALE" in result.stdout
    assert "src/auth/** changed after this was verified" in result.stdout
    assert "src/auth/middleware.js" in result.stdout
    # The clean pass happens first, so both exit codes appear in the transcript.
    assert result.stdout.index("VALID") < result.stdout.index("STALE")


def test_the_demo_needs_no_api_key_of_any_kind() -> None:
    """Strip every plausible provider variable and confirm nothing notices."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not any(
            token in key.upper()
            for token in ("API_KEY", "TOKEN", "OPENAI", "ANTHROPIC", "AZURE", "GOOGLE", "AWS")
        )
    }
    env.setdefault("PATH", os.environ.get("PATH", ""))
    result = run_demo(env)
    assert result.returncode == 1, result.stderr
    assert "STALE" in result.stdout


def test_a_git_check_opens_no_socket(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make socket creation an error, then run the code path the demo drives.

    A future predicate that quietly reached for the network on a local check would fail here
    rather than silently costing somebody an air-gapped build.
    """
    write(repo, "src/auth/middleware.ts", "v1\n")
    since = commit_all(repo, "add auth")

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a local check opened a socket")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)

    memory = Memory(
        id=new_id(),
        claim="Authentication uses JWT bearer tokens",
        valid_while=ValidityContract(
            type="git_paths_unchanged",
            params={"paths": ["src/auth/**"], "since_commit": since},
        ),
    )
    run = engine.check([memory], EvalContext(repo_root=repo, now=utcnow()), workers=1)
    assert run.outcomes[0].result.verdict is Verdict.PASS
