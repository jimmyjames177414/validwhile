"""Real output validated against the vendored schemas.

Conformance is a claim about files, so it is asserted against files this run actually
produced -- not against a hand-written example that could drift from what the code emits.

On CXS specifically: validwhile makes no model calls, so most of the spec (Trial, Outcome,
ModelDescriptor, RunManifest) does not apply to it and is deliberately not claimed. What is
claimed, and checked here, is that ``export --format cxs`` emits valid v0.1 Interventions.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from helpers import commit_all, write
from validwhile import cli

SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas"


def load(name: str) -> dict[str, object]:
    return json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def memory_schema() -> dict[str, object]:
    return load("memory.schema.json")


@pytest.fixture(scope="module")
def report_schema() -> dict[str, object]:
    return load("check-report.schema.json")


@pytest.fixture(scope="module")
def intervention_schema() -> dict[str, object]:
    return load("cxs-0.1/intervention.schema.json")


@pytest.fixture
def populated(repo: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    """A store with one valid record, one stale record and one suspect record."""
    write(repo, "src/auth/middleware.ts", "v1\n")
    write(repo, "docs/guide.md", "stable\n")
    commit_all(repo, "seed")

    cli.main(["init", "--root", str(repo)])
    cli.main(
        [
            "add",
            "Authentication uses JWT bearer tokens",
            "--evidence",
            "src/auth/**",
            "--source",
            "CLAUDE.md:8",
            "--confidence",
            "0.95",
            "--root",
            str(repo),
        ]
    )
    cli.main(["add", "The guide still exists", "--evidence", "docs/guide.md", "--root", str(repo)])
    cli.main(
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
            str(repo),
        ]
    )
    write(repo, "src/auth/middleware.ts", "v2\n")
    commit_all(repo, "rework auth")
    cli.main(["check", "--root", str(repo)])
    capsys.readouterr()
    return repo


def test_every_schema_is_itself_valid() -> None:
    for name in (
        "memory.schema.json",
        "check-report.schema.json",
        "cxs-0.1/intervention.schema.json",
    ):
        Draft202012Validator.check_schema(load(name))


def test_exported_records_validate(
    populated: Path, memory_schema: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["export", "--root", str(populated)])
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) == 3

    validator = Draft202012Validator(memory_schema)
    for line in lines:
        errors = sorted(validator.iter_errors(json.loads(line)), key=lambda e: e.path)
        assert not errors, [error.message for error in errors]


def test_check_report_validates(
    populated: Path, report_schema: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["check", "--json", "--root", str(populated)])
    payload = json.loads(capsys.readouterr().out)

    assert code == 1
    errors = sorted(Draft202012Validator(report_schema).iter_errors(payload), key=lambda e: e.path)
    assert not errors, [error.message for error in errors]
    assert payload["counts"]["stale"] == 1
    assert payload["counts"]["suspect"] == 1
    assert payload["counts"]["valid"] == 1


def test_cxs_interventions_validate(
    populated: Path, intervention_schema: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["export", "--format", "cxs", "--root", str(populated)])
    payload = json.loads(capsys.readouterr().out)

    assert payload["cxs_version"] == "0.1"
    validator = Draft202012Validator(intervention_schema)
    for intervention in payload["interventions"]:
        errors = sorted(validator.iter_errors(intervention), key=lambda e: e.path)
        assert not errors, [error.message for error in errors]

    # One control arm plus the stale and suspect records.
    assert sum(1 for item in payload["interventions"] if item["kind"] == "noop") == 1
    assert sum(1 for item in payload["interventions"] if item["kind"] == "remove") == 2


def test_the_memory_schema_rejects_a_record_we_would_reject(
    memory_schema: dict[str, object],
) -> None:
    """Guards the guard: a schema that accepts everything proves nothing."""
    validator = Draft202012Validator(memory_schema)
    assert list(validator.iter_errors({"schema_version": "0.1"}))
    assert list(validator.iter_errors({"schema_version": "9.9", "id": "x"}))
    assert list(
        validator.iter_errors(
            {
                "schema_version": "0.1",
                "id": "not-a-ulid",
                "claim": "x",
                "state": "valid",
                "valid_while": {"type": "file_exists"},
            }
        )
    )
