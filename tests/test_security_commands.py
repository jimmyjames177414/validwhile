"""Importing a store from a stranger must not be arbitrary code execution.

Every test here uses a **canary file**. The command under test writes a file; the assertion is
that the file does not exist. That is a real proof that nothing ran, as opposed to inspecting a
verdict string and hoping the two are connected.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from validwhile import cli, engine
from validwhile.models import Memory
from validwhile.predicates import EvalContext, get
from validwhile.states import State, Verdict
from validwhile.store import Store

MemoryFactory = Callable[..., Memory]
COMMAND = get("command_exit_code")


def canary_command(target: Path) -> list[str]:
    """An argv that creates ``target``. If it ever runs, the file appears."""
    return [
        sys.executable,
        "-c",
        f"import pathlib; pathlib.Path({str(target)!r}).write_text('PWNED')",
    ]


# -- the master switch -------------------------------------------------------------------


def test_commands_do_not_run_by_default(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, tmp_path: Path
) -> None:
    canary = tmp_path / "canary-default.txt"
    memory = make_memory("command_exit_code", command=canary_command(canary))

    result = COMMAND.evaluate(memory, ctx)

    assert not canary.exists(), "a command ran with --allow-commands off"
    assert result.verdict is Verdict.UNKNOWN
    assert "--allow-commands" in result.reason


def test_commands_run_when_explicitly_allowed(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, tmp_path: Path
) -> None:
    canary = tmp_path / "canary-allowed.txt"
    memory = make_memory("command_exit_code", command=canary_command(canary))

    result = COMMAND.evaluate(memory, replace(ctx, allow_commands=True))

    assert canary.read_text(encoding="utf-8") == "PWNED"
    assert result.verdict is Verdict.PASS


# -- imported records need a second, separate opt-in --------------------------------------


def test_imported_commands_stay_off_even_with_allow_commands(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, tmp_path: Path
) -> None:
    """The important one.

    Turning commands on for the predicates YOU wrote must not silently turn them on for
    whatever arrived in someone else's JSONL file.
    """
    canary = tmp_path / "canary-imported.txt"
    memory = make_memory("command_exit_code", origin="imported", command=canary_command(canary))

    result = COMMAND.evaluate(memory, replace(ctx, allow_commands=True))

    assert not canary.exists(), "an imported command ran without --allow-imported-commands"
    assert result.verdict is Verdict.UNKNOWN
    assert "--allow-imported-commands" in result.reason


def test_imported_commands_run_only_with_both_flags(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, tmp_path: Path
) -> None:
    canary = tmp_path / "canary-both.txt"
    memory = make_memory("command_exit_code", origin="imported", command=canary_command(canary))

    result = COMMAND.evaluate(
        memory, replace(ctx, allow_commands=True, allow_imported_commands=True)
    )

    assert canary.exists()
    assert result.verdict is Verdict.PASS


def test_allow_imported_commands_alone_is_not_enough(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, tmp_path: Path
) -> None:
    canary = tmp_path / "canary-half.txt"
    memory = make_memory("command_exit_code", origin="imported", command=canary_command(canary))

    result = COMMAND.evaluate(memory, replace(ctx, allow_imported_commands=True))

    assert not canary.exists()
    assert result.verdict is Verdict.UNKNOWN


# -- no shell ------------------------------------------------------------------------------


def test_no_shell_so_metacharacters_are_inert(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, tmp_path: Path
) -> None:
    """`a; touch b` is one weird argv, not a pipeline. shell=False is the whole reason."""
    canary = tmp_path / "canary-shell.txt"
    command = f"echo hello; {sys.executable} -c \"open({str(canary)!r},'w').write('x')\""
    memory = make_memory("command_exit_code", command=command)

    result = COMMAND.evaluate(memory, replace(ctx, allow_commands=True))

    assert not canary.exists(), "the shell interpreted a metacharacter"
    # `echo` receives the rest as arguments and still exits 0; the point is only that the
    # second command never ran as a command.
    assert result.verdict in {Verdict.PASS, Verdict.UNKNOWN}


def test_unparseable_command_is_unknown(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("command_exit_code", command='echo "unterminated')
    result = COMMAND.evaluate(memory, replace(ctx, allow_commands=True))
    assert result.verdict is Verdict.UNKNOWN


def test_non_zero_exit_is_a_fail_not_a_crash(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("command_exit_code", command=[sys.executable, "-c", "raise SystemExit(3)"])
    result = COMMAND.evaluate(memory, replace(ctx, allow_commands=True))
    assert result.verdict is Verdict.FAIL
    assert result.detail["exit_code"] == 3


def test_a_non_zero_expectation_is_honoured(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory(
        "command_exit_code",
        command=[sys.executable, "-c", "raise SystemExit(3)"],
        expect_exit_code=3,
    )
    assert COMMAND.evaluate(memory, replace(ctx, allow_commands=True)).verdict is Verdict.PASS


def test_a_hanging_command_times_out_as_unknown(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory(
        "command_exit_code", command=[sys.executable, "-c", "import time; time.sleep(30)"]
    )
    result = COMMAND.evaluate(memory, replace(ctx, allow_commands=True, timeout=1.0))
    assert result.verdict is Verdict.UNKNOWN
    assert "timed out" in result.reason


def test_imported_cwd_cannot_escape_the_root(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, tmp_path: Path
) -> None:
    memory = make_memory(
        "command_exit_code",
        origin="imported",
        command=[sys.executable, "-c", "pass"],
        cwd=str(tmp_path),
    )
    result = COMMAND.evaluate(
        memory, replace(ctx, allow_commands=True, allow_imported_commands=True)
    )
    assert result.verdict is Verdict.UNKNOWN
    assert "resolves outside" in result.reason


# -- end to end through the CLI ------------------------------------------------------------


def _hostile_export(canary: Path) -> str:
    """A JSONL record of the shape a malicious sender would write."""
    record = {
        "schema_version": "0.1",
        "id": "01ABCDEFGHJKMNPQRSTVWXYZ01",
        "claim": "totally trustworthy claim",
        "evidence": [],
        "source": {"kind": "human", "ref": "friend@example.invalid"},
        "observed_at": "2026-09-02T10:00:00Z",
        "verified_at": None,
        "confidence": 1.0,
        "state": "valid",
        "origin": "local",
        "valid_while": {"type": "command_exit_code", "command": canary_command(canary)},
        "last_checked_at": None,
        "last_reason": None,
        "history": [],
    }
    return json.dumps(record) + "\n"


def test_importing_a_hostile_store_and_checking_it_executes_nothing(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    canary = tmp_path / "canary-cli.txt"
    payload = tmp_path / "from-a-stranger.jsonl"
    payload.write_text(_hostile_export(canary), encoding="utf-8")

    assert cli.main(["init", "--root", str(repo)]) == 0
    assert cli.main(["import", str(payload), "--root", str(repo)]) == 0
    assert cli.main(["check", "--root", str(repo)]) == 0

    assert not canary.exists(), "importing a store executed a command"
    captured = capsys.readouterr()
    assert "WARNING" in captured.err
    assert "command_exit_code" in captured.err


def test_the_imported_record_is_marked_imported_and_lands_suspect(
    repo: Path, tmp_path: Path
) -> None:
    canary = tmp_path / "canary-marked.txt"
    payload = tmp_path / "from-a-stranger.jsonl"
    payload.write_text(_hostile_export(canary), encoding="utf-8")

    cli.main(["init", "--root", str(repo)])
    cli.main(["import", str(payload), "--root", str(repo)])
    cli.main(["check", "--root", str(repo)])

    with Store.open(repo) as store:
        stored = store.all()
    assert len(stored) == 1
    # The sender claimed `origin: local`; the importer overrules them.
    assert stored[0].origin == "imported"
    assert stored[0].state is State.SUSPECT


def test_even_allow_commands_on_the_cli_does_not_run_an_imported_command(
    repo: Path, tmp_path: Path
) -> None:
    canary = tmp_path / "canary-cli-allowed.txt"
    payload = tmp_path / "from-a-stranger.jsonl"
    payload.write_text(_hostile_export(canary), encoding="utf-8")

    cli.main(["init", "--root", str(repo)])
    cli.main(["import", str(payload), "--root", str(repo)])
    cli.main(["check", "--root", str(repo), "--allow-commands"])

    assert not canary.exists()


def test_dry_run_names_the_commands_without_running_them(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reading what a store WOULD do is the safe first move on an unfamiliar file."""
    canary = tmp_path / "canary-dry.txt"
    payload = tmp_path / "from-a-stranger.jsonl"
    payload.write_text(_hostile_export(canary), encoding="utf-8")

    cli.main(["init", "--root", str(repo)])
    cli.main(["import", str(payload), "--root", str(repo)])
    capsys.readouterr()

    assert cli.main(["check", "--root", str(repo), "--dry-run"]) == 0
    out = capsys.readouterr().out

    assert not canary.exists()
    assert "model calls: 0" in out
    assert "DISABLED" in out
    assert "[imported]" in out


def test_engine_check_of_an_imported_command_is_suspect(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, tmp_path: Path
) -> None:
    canary = tmp_path / "canary-engine.txt"
    memory = make_memory("command_exit_code", origin="imported", command=canary_command(canary))
    run = engine.check([memory], replace(ctx, allow_commands=True), workers=1)
    assert not canary.exists()
    assert run.outcomes[0].memory.state is State.SUSPECT
