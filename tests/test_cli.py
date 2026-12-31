"""The CLI, driven end to end against real stores and real repositories.

Exit codes get the most attention here, because that is the contract CI depends on: 1 when
something is stale, 0 when it is not, 2 when the command itself was wrong. Everything else is
cosmetic by comparison.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from helpers import commit_all, write
from validwhile import cli
from validwhile.states import State
from validwhile.store import Store


def run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = cli.main(args)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture
def project(repo: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    """A git repo with an initialised store and one auth file."""
    write(repo, "src/auth/middleware.ts", "v1\n")
    commit_all(repo, "add auth")
    assert cli.main(["init", "--root", str(repo)]) == 0
    capsys.readouterr()
    return repo


def add_claim(project: Path, capsys: pytest.CaptureFixture[str]) -> str:
    code, out, _ = run(
        [
            "add",
            "Authentication uses JWT bearer tokens",
            "--evidence",
            "src/auth/**",
            "--source",
            "CLAUDE.md:8",
            "--root",
            str(project),
        ],
        capsys,
    )
    assert code == 0
    return out.split()[0]


# -- exit codes ---------------------------------------------------------------------------


def test_check_exits_zero_when_clean(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_claim(project, capsys)
    code, out, _ = run(["check", "--root", str(project)], capsys)
    assert code == 0
    assert "none need attention" in out


def test_check_exits_one_when_stale(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The whole adoption story: this is what makes it a gate rather than a report."""
    add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")

    code, out, _ = run(["check", "--root", str(project)], capsys)
    assert code == 1
    assert "STALE" in out
    assert "validwhile revalidate" in out


def test_suspect_alone_does_not_fail_the_build(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A flaky network must not turn a pipeline red by default."""
    run(
        [
            "add",
            "The pricing page lists three tiers",
            "--while",
            "url_etag",
            "--param",
            "url=http://127.0.0.1:1/pricing",
            "--param",
            'etag="v1"',
            "--root",
            str(project),
        ],
        capsys,
    )
    code, out, _ = run(["check", "--root", str(project)], capsys)
    assert code == 0
    assert "SUSPECT" in out


def test_strict_makes_suspect_fail(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(
        [
            "add",
            "The pricing page lists three tiers",
            "--while",
            "url_etag",
            "--param",
            "url=http://127.0.0.1:1/pricing",
            "--param",
            'etag="v1"',
            "--root",
            str(project),
        ],
        capsys,
    )
    assert cli.main(["check", "--root", str(project), "--strict"]) == 1


def test_check_without_a_store_is_exit_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(["check", "--root", str(tmp_path)], capsys)
    assert code == 2
    assert "validwhile init" in err


def test_unknown_state_filter_is_exit_two(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(["list", "--state", "excellent", "--root", str(project)], capsys)
    assert code == 2
    assert "unknown state" in err


def test_unknown_predicate_is_rejected_by_the_parser(project: Path) -> None:
    with pytest.raises(SystemExit):
        cli.main(["add", "x", "--while", "telepathy", "--root", str(project)])


# -- json output ----------------------------------------------------------------------------


def test_check_json_shape(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    memory_id = add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")

    code, out, _ = run(["check", "--json", "--root", str(project)], capsys)
    payload = json.loads(out)

    assert code == 1
    assert payload["exit_code"] == 1
    assert payload["schema_version"] == "0.1"
    assert payload["tool"]["name"] == "validwhile"
    assert payload["counts"]["stale"] == 1
    assert payload["needs_attention"] == 1
    (result,) = payload["results"]
    assert result["id"] == memory_id
    assert result["verdict"] == "fail"
    assert result["previous_state"] == "verified"
    assert result["state"] == "stale"
    assert "src/auth/middleware.ts" in result["detail"]["changed"]


def test_list_json_is_the_record_shape(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_claim(project, capsys)
    _, out, _ = run(["list", "--json", "--root", str(project)], capsys)
    (record,) = json.loads(out)
    assert record["schema_version"] == "0.1"
    assert record["valid_while"]["type"] == "git_paths_unchanged"


# -- the lifecycle -----------------------------------------------------------------------------


def test_add_anchors_against_head(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    memory_id = add_claim(project, capsys)
    with Store.open(project) as store:
        memory = store.get(memory_id)
    assert memory is not None
    assert memory.state is State.VERIFIED
    assert memory.valid_while.get("since_commit")


def test_add_records_confidence_verbatim(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Author-asserted. We store the number typed and never adjust it."""
    code, out, _ = run(
        [
            "add",
            "A claim someone is 30% sure about",
            "--evidence",
            "src/auth/**",
            "--confidence",
            "0.3",
            "--root",
            str(project),
        ],
        capsys,
    )
    assert code == 0
    with Store.open(project) as store:
        memory = store.get(out.split()[0])
    assert memory is not None
    assert memory.confidence == 0.3


def test_revalidate_clears_a_stale_record(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    memory_id = add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")
    assert cli.main(["check", "--root", str(project)]) == 1

    code, out, _ = run(["revalidate", memory_id, "--root", str(project)], capsys)
    assert code == 0
    assert "stale -> verified" in out
    assert cli.main(["check", "--root", str(project)]) == 0


def test_revalidate_all_stale(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")
    cli.main(["check", "--root", str(project)])

    code, out, _ = run(["revalidate", "--all-stale", "--root", str(project)], capsys)
    assert code == 0
    assert "-> verified" in out


def test_revalidate_with_no_target_is_exit_two(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(["revalidate", "--root", str(project)], capsys)
    assert code == 2
    assert "--all-stale" in err


def test_invalidate_is_terminal(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    memory_id = add_claim(project, capsys)
    code, out, _ = run(
        ["invalidate", memory_id, "--reason", "we removed the feature", "--root", str(project)],
        capsys,
    )
    assert code == 0
    assert "invalidated" in out

    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")
    # A retired record is never re-checked, so it cannot drag the build red.
    assert cli.main(["check", "--root", str(project)]) == 0


def test_supersede_links_two_records(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old_id = add_claim(project, capsys)
    _, out, _ = run(
        [
            "add",
            "Authentication uses opaque session cookies",
            "--evidence",
            "src/auth/**",
            "--root",
            str(project),
        ],
        capsys,
    )
    new_id_value = out.split()[0]

    code, out, _ = run(["supersede", old_id, "--by", new_id_value, "--root", str(project)], capsys)
    assert code == 0
    with Store.open(project) as store:
        old = store.get(old_id)
    assert old is not None
    assert old.state is State.SUPERSEDED


def test_show_prints_the_history_and_the_confidence_caveat(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    memory_id = add_claim(project, capsys)
    code, out, _ = run(["show", memory_id[:8], "--root", str(project)], capsys)
    assert code == 0
    assert "author-asserted" in out
    assert "proposed -> verified" in out


def test_list_filters_by_state(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")
    cli.main(["check", "--root", str(project)])
    capsys.readouterr()

    _, out, _ = run(["list", "--state", "stale", "--root", str(project)], capsys)
    assert "Authentication uses JWT" in out

    _, out, _ = run(["list", "--state", "valid", "--root", str(project)], capsys)
    assert out.strip() == "(no memories)"


# -- scan-rules ------------------------------------------------------------------------------


def test_scan_rules_proposes_without_writing(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project, "CLAUDE.md", "Auth is verified in `src/auth/middleware.ts` on every call.\n")
    code, out, _ = run(["scan-rules", str(project / "CLAUDE.md"), "--root", str(project)], capsys)
    assert code == 0
    assert "PROPOSES" in out
    with Store.open(project) as store:
        assert store.count() == 0


def test_scan_rules_apply_writes_anchored_records(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project, "CLAUDE.md", "Auth is verified in `src/auth/middleware.ts` on every call.\n")
    commit_all(project, "add claude.md")

    code, _, _ = run(
        ["scan-rules", str(project / "CLAUDE.md"), "--apply", "--root", str(project)], capsys
    )
    assert code == 0
    with Store.open(project) as store:
        (memory,) = store.all()
    assert memory.source.kind == "scan"
    assert memory.source.ref == "CLAUDE.md:1"
    assert memory.state is State.VERIFIED


def test_scan_rules_on_a_missing_file_is_exit_two(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(["scan-rules", str(project / "nope.md"), "--root", str(project)], capsys)
    assert code == 2
    assert "does not exist" in err


# -- export / import ----------------------------------------------------------------------------


def test_export_import_round_trip(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_claim(project, capsys)
    payload = tmp_path / "export.jsonl"
    assert cli.main(["export", "-o", str(payload), "--root", str(project)]) == 0

    other = tmp_path / "other"
    other.mkdir()
    cli.main(["init", "--root", str(other)])
    capsys.readouterr()

    code, out, _ = run(["import", str(payload), "--root", str(other)], capsys)
    assert code == 0
    assert "imported 1 new" in out
    with Store.open(other) as store:
        (memory,) = store.all()
    assert memory.origin == "imported"


def test_import_skips_conflicts_by_default(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_claim(project, capsys)
    payload = tmp_path / "export.jsonl"
    cli.main(["export", "-o", str(payload), "--root", str(project)])
    capsys.readouterr()

    code, out, _ = run(["import", str(payload), "--root", str(project)], capsys)
    assert code == 0
    assert "skipped 1" in out


def test_import_replace_overwrites(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_claim(project, capsys)
    payload = tmp_path / "export.jsonl"
    cli.main(["export", "-o", str(payload), "--root", str(project)])
    capsys.readouterr()

    code, out, _ = run(
        ["import", str(payload), "--on-conflict", "replace", "--root", str(project)], capsys
    )
    assert code == 0
    assert "replaced 1" in out


def test_export_cxs_emits_interventions_with_a_control_arm(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")
    cli.main(["check", "--root", str(project)])
    capsys.readouterr()

    _, out, _ = run(["export", "--format", "cxs", "--root", str(project)], capsys)
    payload = json.loads(out)

    assert payload["cxs_version"] == "0.1"
    kinds = [item["kind"] for item in payload["interventions"]]
    assert "noop" in kinds, "a control arm is mandatory"
    assert "remove" in kinds


def test_import_of_a_missing_file_is_exit_two(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(["import", str(project / "nope.jsonl"), "--root", str(project)], capsys)
    assert code == 2
    assert "does not exist" in err


# -- misc ---------------------------------------------------------------------------------------


def test_init_twice_is_harmless(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["init", "--root", str(tmp_path)]) == 0
    code, out, _ = run(["init", "--root", str(tmp_path)], capsys)
    assert code == 0
    assert "already present" in out


def test_predicates_lists_every_type(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(["predicates"], capsys)
    assert code == 0
    assert "git_paths_unchanged" in out
    assert "DISABLED unless --allow-commands" in out


def test_param_json_parses_structured_values(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = run(
        [
            "add",
            "Both auth files still exist",
            "--while",
            "file_exists",
            "--param-json",
            'paths=["src/auth/middleware.ts"]',
            "--root",
            str(project),
        ],
        capsys,
    )
    assert code == 0
    assert "verified" in out


def test_bad_param_syntax_is_exit_two(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(
        ["add", "x", "--while", "file_exists", "--param", "nonsense", "--root", str(project)],
        capsys,
    )
    assert code == 2
    assert "KEY=VALUE" in err


def test_bad_param_json_is_exit_two(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(
        [
            "add",
            "x",
            "--while",
            "file_exists",
            "--param-json",
            "paths=[not json",
            "--root",
            str(project),
        ],
        capsys,
    )
    assert code == 2
    assert "not valid JSON" in err


def test_add_without_while_or_evidence_is_exit_two(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(["add", "a bare claim", "--root", str(project)], capsys)
    assert code == 2
    assert "--while is required" in err


def test_include_uncommitted_catches_the_change_being_committed(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """What the pre-commit hook relies on."""
    add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "about to be committed\n")

    assert cli.main(["check", "--root", str(project)]) == 0
    assert cli.main(["check", "--include-uncommitted", "--root", str(project)]) == 1


def test_dry_run_writes_nothing(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")

    code, out, _ = run(["check", "--dry-run", "--root", str(project)], capsys)
    assert code == 0
    assert "model calls: 0" in out
    with Store.open(project) as store:
        (memory,) = store.all()
    assert memory.state is State.VERIFIED


def test_no_write_reports_without_recording(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """What the pre-commit hook relies on.

    Without this, `check` writes .validwhile/store.db, pre-commit sees a modified tracked
    file and fails the hook even when the check itself passed. A gate reports; it does not
    mutate. Regression-tested because it was found by running the real hook, not by reading
    the code.
    """
    memory_id = add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")

    code, out, _ = run(["check", "--no-write", "--root", str(project)], capsys)
    assert code == 1, "the report must still be right, and the exit code must still gate"
    assert "STALE" in out

    with Store.open(project) as store:
        memory = store.get(memory_id)
    assert memory is not None
    assert memory.state is State.VERIFIED, "--no-write must not record the new state"
    assert not any(entry.to_state is State.STALE for entry in memory.history)
    assert "changed after this was verified" not in (memory.last_reason or "")

    # And a plain check does record it, so the flag is doing the work, not the absence of it.
    assert cli.main(["check", "--root", str(project)]) == 1
    with Store.open(project) as store:
        memory = store.get(memory_id)
    assert memory is not None
    assert memory.state is State.STALE


def test_init_ignores_the_sqlite_sidecars(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """WAL sidecars are transient and would otherwise clutter `git status` forever."""
    assert cli.main(["init", "--root", str(tmp_path)]) == 0
    ignored = (tmp_path / ".validwhile" / ".gitignore").read_text(encoding="utf-8")
    assert "store.db-wal" in ignored
    assert "store.db-shm" in ignored


def test_check_persists_the_new_state(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    memory_id = add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")
    cli.main(["check", "--root", str(project)])

    with Store.open(project) as store:
        memory = store.get(memory_id)
    assert memory is not None
    assert memory.state is State.STALE
    assert memory.history[-1].to_state is State.STALE


def test_repeated_checks_do_not_grow_the_history(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    memory_id = add_claim(project, capsys)
    for _ in range(4):
        cli.main(["check", "--root", str(project)])
    with Store.open(project) as store:
        memory = store.get(memory_id)
    assert memory is not None
    assert len(memory.history) == 2  # proposed -> verified, then verified -> valid


def test_root_is_discovered_from_a_subdirectory(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_claim(project, capsys)
    monkeypatch.chdir(project / "src" / "auth")
    assert cli.main(["check"]) == 0


def test_verbose_lists_healthy_records(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_claim(project, capsys)
    _, out, _ = run(["check", "--verbose", "--root", str(project)], capsys)
    assert "Authentication uses JWT" in out


# -- what the report tells you to type ----------------------------------------------------


def test_the_printed_command_names_one_record_even_when_ids_look_alike(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Records added within a second share the first characters of their id, and a command that
    answers "ambiguous" is not a command."""
    for _ in range(3):
        add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")

    _, out, _ = run(["check", "--root", str(project)], capsys)
    commands = [line.split("#")[0].split()[2:] for line in out.splitlines() if "action" in line]
    assert len(commands) == 3
    for command in commands:
        code, said, err = run([*command, "--root", str(project)], capsys)
        assert code == 0, err
        assert "stale -> verified" in said


def test_a_lone_record_keeps_its_short_id(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    full = add_claim(project, capsys)
    write(project, "src/auth/middleware.ts", "v2\n")
    commit_all(project, "rework auth")
    _, out, _ = run(["check", "--root", str(project)], capsys)
    assert f"validwhile revalidate {full[:8]}   #" in out


def test_a_stale_record_whose_evidence_came_back_explains_itself(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """STALE with "unchanged since ..." as the reason reads like a mistake."""
    add_claim(project, capsys)
    for text in ("v2\n", "v1\n"):
        write(project, "src/auth/middleware.ts", text)
        commit_all(project, f"auth is {text}")
        code, out, _ = run(["check", "--root", str(project)], capsys)
        assert code == 1
    (why,) = [line for line in out.splitlines() if line.strip().startswith("why")]
    assert "went stale before" in why
    assert "revalidate" in why


@pytest.mark.parametrize(
    ("at", "warned"),
    [
        ("2099-01-01T09:00:00", True),
        ("2099-01-01T09:00:00Z", False),
        ("2099-01-01T09:00-06:00", False),
    ],
)
def test_a_deadline_without_a_time_zone_says_how_it_was_read(
    project: Path, capsys: pytest.CaptureFixture[str], at: str, warned: bool
) -> None:
    argv = ["add", "The parking is paid", "--while", "expires_at", "--param", f"at={at}"]
    _, out, _ = run([*argv, "--root", str(project)], capsys)
    assert "verified" in out
    assert ("read as UTC" in out) is warned
