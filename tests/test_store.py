"""Storage, serialisation, and the JSONL round trip.

The store is boring by design, so these tests mostly guard the boundaries: what happens to a
record written by another version, what an import does to `origin`, and whether a record
survives a round trip byte-for-byte.
"""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from pathlib import Path

import pytest

from validwhile.errors import RecordError, StoreError, UsageError
from validwhile.models import Memory, Source, ValidityContract, new_id, parse_iso, to_iso, utcnow
from validwhile.states import State
from validwhile.store import Store, export_jsonl, find_root, read_jsonl

MemoryFactory = Callable[..., Memory]


def test_create_is_idempotent(tmp_path: Path) -> None:
    with Store.create(tmp_path):
        pass
    with Store.create(tmp_path) as store:
        assert store.count() == 0


def test_open_without_init_is_a_usage_error(tmp_path: Path) -> None:
    with pytest.raises(UsageError, match=r"validwhile init"):
        Store.open(tmp_path)


def test_find_root_walks_upwards(tmp_path: Path) -> None:
    with Store.create(tmp_path):
        pass
    nested = tmp_path / "a" / "b" / "c"
    nested.mkdir(parents=True)
    assert find_root(nested) == tmp_path.resolve()


def test_find_root_returns_none_when_there_is_no_store(tmp_path: Path) -> None:
    assert find_root(tmp_path) is None


def test_a_store_from_a_future_version_is_refused(tmp_path: Path) -> None:
    """Better a clear error than a silent misreading of a shape we do not know."""
    with Store.create(tmp_path) as store:
        store._connection.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('store_version', '99')"
        )
        store._connection.commit()
    with pytest.raises(StoreError, match="store version 99"):
        Store.open(tmp_path)


def test_round_trip_through_sqlite(tmp_path: Path, make_memory: MemoryFactory) -> None:
    memory = make_memory(
        "git_paths_unchanged",
        claim="Authentication uses JWT bearer tokens",
        evidence=["src/auth/**"],
        paths=["src/auth/**"],
        since_commit="abc123",
    )
    memory.confidence = 0.95
    with Store.create(tmp_path) as store:
        store.put(memory)
        loaded = store.get(memory.id)

    assert loaded is not None
    assert loaded.to_json() == memory.to_json()


def test_resolve_accepts_an_unambiguous_prefix(tmp_path: Path, make_memory: MemoryFactory) -> None:
    memory = make_memory("file_exists", paths=["README.md"])
    with Store.create(tmp_path) as store:
        store.put(memory)
        assert store.resolve(memory.id[:8]).id == memory.id


def test_resolve_reports_an_ambiguous_prefix(tmp_path: Path, make_memory: MemoryFactory) -> None:
    first = make_memory("file_exists", paths=["a"])
    second = make_memory("file_exists", paths=["b"])
    second.id = first.id[:10] + second.id[10:]
    with Store.create(tmp_path) as store:
        store.put_many([first, second])
        with pytest.raises(UsageError, match="ambiguous"):
            store.resolve(first.id[:6])


def test_resolve_reports_a_miss(tmp_path: Path) -> None:
    with Store.create(tmp_path) as store, pytest.raises(UsageError, match="no memory matching"):
        store.resolve("01NOPE")


def test_filter_by_state(tmp_path: Path, make_memory: MemoryFactory) -> None:
    stale = make_memory("file_exists", state=State.STALE, paths=["a"])
    valid = make_memory("file_exists", state=State.VALID, paths=["b"])
    with Store.create(tmp_path) as store:
        store.put_many([stale, valid])
        assert [m.id for m in store.all([State.STALE])] == [stale.id]
        assert store.counts_by_state()[State.VALID] == 1
        assert store.all([]) == []


def test_delete(tmp_path: Path, make_memory: MemoryFactory) -> None:
    memory = make_memory("file_exists", paths=["a"])
    with Store.create(tmp_path) as store:
        store.put(memory)
        assert store.delete(memory.id) is True
        assert store.delete(memory.id) is False
        assert store.count() == 0


# -- JSONL interchange --------------------------------------------------------------------


def test_jsonl_round_trip_preserves_everything_but_origin(
    make_memory: MemoryFactory,
) -> None:
    memory = make_memory(
        "git_paths_unchanged", paths=["src/**"], since_commit="abc", evidence=["src/**"]
    )
    memory.confidence = 0.5
    buffer = io.StringIO()
    assert export_jsonl([memory], buffer) == 1

    buffer.seek(0)
    (restored,) = list(read_jsonl(buffer))

    assert restored.origin == "imported"
    restored.origin = "local"
    assert restored.to_json() == memory.to_json()


def test_import_always_marks_records_imported_whatever_they_claim() -> None:
    """A sender does not get to declare their own record trustworthy."""
    payload = {
        "schema_version": "0.1",
        "id": new_id(),
        "claim": "trust me",
        "state": "valid",
        "origin": "local",
        "valid_while": {"type": "file_exists", "paths": ["README.md"]},
    }
    (memory,) = list(read_jsonl(io.StringIO(json.dumps(payload) + "\n")))
    assert memory.origin == "imported"


def test_blank_lines_in_jsonl_are_skipped() -> None:
    payload = {
        "schema_version": "0.1",
        "id": new_id(),
        "claim": "x",
        "state": "valid",
        "valid_while": {"type": "file_exists"},
    }
    text = "\n" + json.dumps(payload) + "\n\n"
    assert len(list(read_jsonl(io.StringIO(text)))) == 1


def test_malformed_jsonl_names_the_line() -> None:
    good = json.dumps(
        {
            "schema_version": "0.1",
            "id": new_id(),
            "claim": "fine",
            "state": "valid",
            "valid_while": {"type": "file_exists"},
        }
    )
    with pytest.raises(UsageError, match="line 2"):
        list(read_jsonl(io.StringIO(good + "\nnot json\n")))


def test_an_invalid_record_names_its_line_too() -> None:
    good = json.dumps(
        {
            "schema_version": "0.1",
            "id": new_id(),
            "claim": "fine",
            "state": "valid",
            "valid_while": {"type": "file_exists"},
        }
    )
    with pytest.raises(UsageError, match=r"line 2: .*missing required field"):
        list(read_jsonl(io.StringIO(good + '\n{"schema_version": "0.1"}\n')))


def test_a_json_array_line_is_rejected() -> None:
    with pytest.raises(UsageError, match="not a JSON object"):
        list(read_jsonl(io.StringIO("[1, 2, 3]\n")))


# -- record validation ----------------------------------------------------------------------


def test_unknown_schema_version_is_rejected() -> None:
    with pytest.raises(RecordError, match="schema_version"):
        Memory.from_json({"schema_version": "9.9", "id": "x", "claim": "y", "valid_while": {}})


@pytest.mark.parametrize("missing", ["id", "claim", "valid_while"])
def test_required_fields(missing: str) -> None:
    payload: dict[str, object] = {
        "schema_version": "0.1",
        "id": new_id(),
        "claim": "x",
        "valid_while": {"type": "file_exists"},
    }
    payload.pop(missing)
    with pytest.raises(RecordError, match=missing):
        Memory.from_json(payload)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("state", "excellent", "unknown state"),
        ("origin", "trusted", "origin must be"),
        ("confidence", "high", "confidence must be"),
        ("evidence", "src/**", "evidence must be a list"),
        ("source", "me", "source must be an object"),
        ("valid_while", "git", "valid_while must be an object"),
        ("history", "none", "history must be a list"),
    ],
)
def test_bad_field_types_are_rejected(field: str, value: object, message: str) -> None:
    payload: dict[str, object] = {
        "schema_version": "0.1",
        "id": new_id(),
        "claim": "x",
        "valid_while": {"type": "file_exists"},
    }
    payload[field] = value
    with pytest.raises(RecordError, match=message):
        Memory.from_json(payload)


def test_contract_without_a_type_is_rejected() -> None:
    with pytest.raises(RecordError, match=r"valid_while\.type"):
        ValidityContract.from_json({"paths": ["a"]})


def test_contract_serialises_flat() -> None:
    contract = ValidityContract(type="git_paths_unchanged", params={"paths": ["a"]})
    assert contract.to_json() == {"type": "git_paths_unchanged", "paths": ["a"]}


def test_with_params_does_not_mutate_the_original() -> None:
    original = ValidityContract(type="file_checksum", params={"path": "a"})
    updated = original.with_params(sha256="deadbeef")
    assert original.get("sha256") is None
    assert updated.get("path") == "a"


def test_source_kind_is_validated() -> None:
    with pytest.raises(RecordError, match=r"source\.kind"):
        Source.from_json({"kind": "oracle"})


# -- identifiers and timestamps -------------------------------------------------------------


def test_ids_are_26_char_crockford_and_sort_by_time() -> None:
    early = new_id(now_ms=1_000_000_000_000)
    late = new_id(now_ms=2_000_000_000_000)
    assert len(early) == 26
    assert set(early) <= set("0123456789ABCDEFGHJKMNPQRSTVWXYZ")
    assert early < late


def test_ids_are_unique_across_many_calls() -> None:
    assert len({new_id() for _ in range(2000)}) == 2000


def test_iso_round_trip() -> None:
    now = utcnow()
    assert parse_iso(to_iso(now)) == now


def test_naive_timestamps_are_read_as_utc() -> None:
    assert parse_iso("2026-09-02T10:00:00").tzinfo is not None
