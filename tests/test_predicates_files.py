"""Checksum, existence, expiry and supersession.

The interesting distinction here is *deleted* versus *unreadable*. A file that is gone is a
definite change (FAIL). A file that is there but cannot be read is an inability to look
(UNKNOWN). Collapsing the two in either direction would be wrong: one way you get false alarms,
the other way you get silent false confidence.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from helpers import write
from validwhile.models import Memory
from validwhile.predicates import EvalContext, get
from validwhile.states import State, Verdict

MemoryFactory = Callable[..., Memory]

CHECKSUM = get("file_checksum")
EXISTS = get("file_exists")
ABSENT = get("file_absent")
EXPIRES = get("expires_at")
SUPERSEDED = get("superseded_by")


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# -- file_checksum ----------------------------------------------------------------------


def test_unchanged_file_passes(repo: Path, ctx: EvalContext, make_memory: MemoryFactory) -> None:
    body = "key: value\n"
    write(repo, "config.yml", body)
    memory = make_memory("file_checksum", path="config.yml", sha256=sha256(body))
    assert CHECKSUM.evaluate(memory, ctx).verdict is Verdict.PASS


def test_edited_file_fails(repo: Path, ctx: EvalContext, make_memory: MemoryFactory) -> None:
    write(repo, "config.yml", "key: value\n")
    memory = make_memory("file_checksum", path="config.yml", sha256=sha256("old\n"))
    result = CHECKSUM.evaluate(memory, ctx)
    assert result.verdict is Verdict.FAIL
    assert result.detail["actual_sha256"] == sha256("key: value\n")


def test_deleted_file_is_a_definite_change_not_an_unknown(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("file_checksum", path="never-existed.yml", sha256="0" * 64)
    result = CHECKSUM.evaluate(memory, ctx)
    assert result.verdict is Verdict.FAIL
    assert "no longer exists" in result.reason


def test_checksum_notices_an_uncommitted_edit(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """The reason to have this alongside the git predicate: it needs no commit."""
    write(repo, "config.yml", "v1\n")
    memory = make_memory("file_checksum", path="config.yml", sha256=sha256("v1\n"))
    assert CHECKSUM.evaluate(memory, ctx).verdict is Verdict.PASS
    write(repo, "config.yml", "v2\n")
    assert CHECKSUM.evaluate(memory, ctx).verdict is Verdict.FAIL


def test_checksum_anchor_records_the_current_digest(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "config.yml", "v1\n")
    memory = make_memory("file_checksum", path="config.yml", sha256="0" * 64)
    contract = CHECKSUM.anchor(memory, ctx)
    assert contract is not None
    assert contract.get("sha256") == sha256("v1\n")


# -- file_exists / file_absent -----------------------------------------------------------


def test_existing_paths_pass(repo: Path, ctx: EvalContext, make_memory: MemoryFactory) -> None:
    write(repo, "src/a.ts", "a\n")
    write(repo, "src/b.ts", "b\n")
    memory = make_memory("file_exists", paths=["src/a.ts", "src/b.ts"])
    assert EXISTS.evaluate(memory, ctx).verdict is Verdict.PASS


def test_missing_path_fails_and_names_it(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/a.ts", "a\n")
    memory = make_memory("file_exists", paths=["src/a.ts", "src/gone.ts"])
    result = EXISTS.evaluate(memory, ctx)
    assert result.verdict is Verdict.FAIL
    assert result.detail["missing"] == ["src/gone.ts"]


def test_glob_that_matches_something_passes(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/deep/nested/thing.ts", "x\n")
    memory = make_memory("file_exists", paths=["src/**/*.ts"])
    assert EXISTS.evaluate(memory, ctx).verdict is Verdict.PASS


def test_glob_that_matches_nothing_fails(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("file_exists", paths=["src/**/*.rs"])
    assert EXISTS.evaluate(memory, ctx).verdict is Verdict.FAIL


def test_evidence_is_used_when_the_contract_omits_paths(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    write(repo, "src/a.ts", "a\n")
    memory = make_memory("file_exists", evidence=["src/a.ts"])
    assert EXISTS.evaluate(memory, ctx).verdict is Verdict.PASS


def test_file_absent_passes_while_nothing_is_there(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("file_absent", paths=["src/legacy/**"])
    assert ABSENT.evaluate(memory, ctx).verdict is Verdict.PASS


def test_glob_over_a_missing_directory_matches_nothing(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """Regression: CPython's glob returns `<dir>/` for `<dir>/**` even when <dir> is absent.

    Unfiltered, that made `file_exists` PASS on a directory that does not exist -- a false
    "still valid", which is the exact failure mode this project refuses to have.
    """
    memory = make_memory("file_exists", paths=["src/definitely-not-here/**"])
    result = EXISTS.evaluate(memory, ctx)
    assert result.verdict is Verdict.FAIL
    assert result.detail["match_counts"] == {"src/definitely-not-here/**": 0}


def test_file_absent_fails_when_it_comes_back(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """ "The legacy module is gone" quietly becomes false the day somebody restores it."""
    memory = make_memory("file_absent", paths=["src/legacy/**"])
    write(repo, "src/legacy/old.ts", "it is back\n")
    result = ABSENT.evaluate(memory, ctx)
    assert result.verdict is Verdict.FAIL
    assert result.detail["present"] == ["src/legacy/**"]


# -- expires_at ---------------------------------------------------------------------------


def test_future_expiry_passes(repo: Path, ctx: EvalContext, make_memory: MemoryFactory) -> None:
    future = (ctx.now + timedelta(days=30)).isoformat().replace("+00:00", "Z")
    memory = make_memory("expires_at", at=future)
    result = EXPIRES.evaluate(memory, ctx)
    assert result.verdict is Verdict.PASS
    assert result.detail["remaining_seconds"] > 0


def test_past_expiry_fails(repo: Path, ctx: EvalContext, make_memory: MemoryFactory) -> None:
    past = (ctx.now - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
    memory = make_memory("expires_at", at=past)
    assert EXPIRES.evaluate(memory, ctx).verdict is Verdict.FAIL


def test_unparseable_expiry_is_unknown(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("expires_at", at="next Tuesday-ish")
    result = EXPIRES.evaluate(memory, ctx)
    assert result.verdict is Verdict.UNKNOWN
    assert "not a valid RFC 3339 timestamp" in result.reason


# -- superseded_by -------------------------------------------------------------------------


def test_no_replacement_yet_passes(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("superseded_by", memory_id="01ABCDEFGHJKMNPQRSTVWXYZ00")
    assert (
        SUPERSEDED.evaluate(memory, replace(ctx, lookup=lambda _id: None)).verdict is Verdict.PASS
    )


def test_replacement_present_supersedes_rather_than_stales(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """Supersession is not staleness: nothing went wrong, a newer statement took over."""
    replacement = make_memory("file_exists", claim="the new statement", paths=["README.md"])
    memory = make_memory("superseded_by", memory_id=replacement.id)
    index = {replacement.id: replacement}

    result = SUPERSEDED.evaluate(memory, replace(ctx, lookup=index.get))
    assert result.verdict is Verdict.FAIL
    assert result.state_override is State.SUPERSEDED
    assert "the new statement" in result.reason


def test_self_supersession_is_refused(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("superseded_by")
    memory.valid_while = memory.valid_while.with_params(memory_id=memory.id)
    result = SUPERSEDED.evaluate(memory, replace(ctx, lookup=lambda _id: None))
    assert result.verdict is Verdict.UNKNOWN
    assert "cannot supersede itself" in result.reason


def test_no_store_attached_is_unknown(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("superseded_by", memory_id="01ABCDEFGHJKMNPQRSTVWXYZ00")
    assert SUPERSEDED.evaluate(memory, ctx).verdict is Verdict.UNKNOWN


# -- imported records are confined to the project root -------------------------------------


def test_imported_record_cannot_read_outside_the_root(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, tmp_path: Path
) -> None:
    """An imported store must not be able to probe your home directory for file existence."""
    outside = tmp_path / "outside.txt"
    outside.write_text("private\n", encoding="utf-8")

    imported = make_memory("file_exists", origin="imported", paths=[str(outside)])
    result = EXISTS.evaluate(imported, ctx)
    assert result.verdict is Verdict.UNKNOWN
    assert "resolves outside" in result.reason


def test_local_record_may_reference_a_path_outside_the_root(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, tmp_path: Path
) -> None:
    """You authored it, so you get to point wherever you like."""
    outside = tmp_path / "outside.txt"
    outside.write_text("mine\n", encoding="utf-8")
    memory = make_memory("file_exists", paths=[str(outside)])
    assert EXISTS.evaluate(memory, ctx).verdict is Verdict.PASS


@pytest.mark.parametrize("traversal", ["../escape.txt", "../../etc/hostname"])
def test_imported_traversal_is_refused(
    repo: Path, ctx: EvalContext, make_memory: MemoryFactory, traversal: str
) -> None:
    imported = make_memory("file_exists", origin="imported", paths=[traversal])
    assert EXISTS.evaluate(imported, ctx).verdict is Verdict.UNKNOWN
