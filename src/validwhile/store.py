"""SQLite store plus JSONL import/export.

Local-first on purpose. No service, no daemon, no container: a file in ``.validwhile/`` next
to the code the claims are about, so the store travels with the branch and a check costs
nothing. The full record is kept as JSON in one column, with a few values denormalised into
columns for querying -- the JSON is the source of truth, and ``export`` is a straight dump of
it, so no information lives only in the database.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing
from pathlib import Path
from types import TracebackType
from typing import IO

from .errors import RecordError, StoreError, UsageError
from .models import Memory, to_iso, utcnow
from .states import State

#: Directory name created by ``validwhile init``.
STORE_DIRNAME = ".validwhile"
DB_FILENAME = "store.db"
#: Bumped only for incompatible table changes; unrelated to the record ``schema_version``.
STORE_VERSION = "1"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memories (
    id         TEXT PRIMARY KEY,
    state      TEXT NOT NULL,
    claim      TEXT NOT NULL,
    origin     TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    data       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_state ON memories(state);
"""


def store_dir(root: Path) -> Path:
    return root / STORE_DIRNAME


def find_root(start: Path) -> Path | None:
    """Walk up from ``start`` looking for a ``.validwhile`` directory."""
    current = start.resolve()
    for candidate in (current, *current.parents):
        if (candidate / STORE_DIRNAME / DB_FILENAME).is_file():
            return candidate
    return None


class Store:
    """A store bound to one project root."""

    def __init__(self, root: Path, connection: sqlite3.Connection) -> None:
        self.root = root
        self._connection = connection

    # -- lifecycle ---------------------------------------------------------------------

    @classmethod
    def create(cls, root: Path) -> Store:
        """Create ``<root>/.validwhile/store.db``. Idempotent."""
        directory = store_dir(root)
        directory.mkdir(parents=True, exist_ok=True)
        # SQLite's WAL sidecars are transient and must never be committed; without this a
        # `check` inside a repo that tracks the store leaves two mystery files in `git status`.
        # Written once and never overwritten -- re-running `init` must not discard an edit.
        ignore_file = directory / ".gitignore"
        if not ignore_file.exists():
            ignore_file.write_text(
                "# Transient SQLite sidecars. The store itself is yours to commit or ignore;\n"
                "# see docs/cli.md, 'Committing the store'.\n"
                "store.db-wal\nstore.db-shm\n",
                encoding="utf-8",
            )
        connection = _connect(directory / DB_FILENAME)
        with closing(connection.cursor()):
            connection.executescript(_SCHEMA)
            connection.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
                ("store_version", STORE_VERSION),
            )
            connection.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
                ("created_at", to_iso(utcnow())),
            )
            connection.commit()
        return cls(root, connection)

    @classmethod
    def open(cls, root: Path) -> Store:
        """Open an existing store, raising ``UsageError`` when there is none."""
        path = store_dir(root) / DB_FILENAME
        if not path.is_file():
            raise UsageError(
                f"no validwhile store at {store_dir(root)} -- run `validwhile init` first"
            )
        connection = _connect(path)
        version = cls._read_meta(connection, "store_version")
        if version is not None and version != STORE_VERSION:
            connection.close()
            raise StoreError(
                f"store at {path} was written by store version {version}; this build "
                f"speaks version {STORE_VERSION}"
            )
        return cls(root, connection)

    @classmethod
    def discover(cls, start: Path) -> Store:
        """Open the nearest store at or above ``start``."""
        root = find_root(start)
        if root is None:
            raise UsageError(
                f"no validwhile store found in {start} or any parent -- run `validwhile init`"
            )
        return cls.open(root)

    @staticmethod
    def _read_meta(connection: sqlite3.Connection, key: str) -> str | None:
        row = connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0])

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    # -- reads -------------------------------------------------------------------------

    def get(self, memory_id: str) -> Memory | None:
        row = self._connection.execute(
            "SELECT data FROM memories WHERE id = ?", (memory_id,)
        ).fetchone()
        return None if row is None else Memory.from_json(json.loads(row[0]))

    def resolve(self, prefix: str) -> Memory:
        """Look up by full id or unambiguous prefix, the way git resolves short shas."""
        exact = self.get(prefix)
        if exact is not None:
            return exact
        rows = self._connection.execute(
            "SELECT data FROM memories WHERE id LIKE ? ORDER BY id", (prefix + "%",)
        ).fetchall()
        if not rows:
            raise UsageError(f"no memory matching {prefix!r}")
        if len(rows) > 1:
            ids = ", ".join(json.loads(row[0])["id"] for row in rows[:5])
            raise UsageError(f"{prefix!r} is ambiguous; matches {len(rows)} records: {ids}")
        return Memory.from_json(json.loads(rows[0][0]))

    def all(self, states: Iterable[State] | None = None) -> list[Memory]:
        """Every memory, oldest first (ULIDs sort by creation time)."""
        if states is None:
            rows = self._connection.execute("SELECT data FROM memories ORDER BY id").fetchall()
        else:
            wanted = [state.value for state in states]
            if not wanted:
                return []
            placeholders = ",".join("?" * len(wanted))
            rows = self._connection.execute(
                f"SELECT data FROM memories WHERE state IN ({placeholders}) ORDER BY id",  # noqa: S608
                wanted,
            ).fetchall()
        return [Memory.from_json(json.loads(row[0])) for row in rows]

    def count(self) -> int:
        row = self._connection.execute("SELECT COUNT(*) FROM memories").fetchone()
        return int(row[0])

    def counts_by_state(self) -> dict[State, int]:
        rows = self._connection.execute(
            "SELECT state, COUNT(*) FROM memories GROUP BY state"
        ).fetchall()
        return {State(row[0]): int(row[1]) for row in rows}

    # -- writes ------------------------------------------------------------------------

    def put(self, memory: Memory) -> None:
        """Insert or replace one record."""
        self.put_many([memory])

    def put_many(self, memories: Iterable[Memory]) -> None:
        """Insert or replace many records in a single transaction."""
        payload = [
            (
                memory.id,
                memory.state.value,
                memory.claim,
                memory.origin,
                memory.last_checked_at or memory.observed_at,
                _dumps(memory),
            )
            for memory in memories
        ]
        if not payload:
            return
        with self._connection:
            self._connection.executemany(
                "INSERT OR REPLACE INTO memories "
                "(id, state, claim, origin, updated_at, data) VALUES (?, ?, ?, ?, ?, ?)",
                payload,
            )

    def delete(self, memory_id: str) -> bool:
        with self._connection:
            cursor = self._connection.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return cursor.rowcount > 0


def _dumps(memory: Memory) -> str:
    """Readable text, unless a file name in it is not UTF-8 and has to be escaped."""
    text = json.dumps(memory.to_json(), ensure_ascii=False, sort_keys=True)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(memory.to_json(), sort_keys=True)
    return text


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path))
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


# -- JSONL interchange -----------------------------------------------------------------


def export_jsonl(memories: Iterable[Memory], stream: IO[str]) -> int:
    """Write one JSON record per line. Returns how many were written."""
    written = 0
    for memory in memories:
        stream.write(_dumps(memory))
        stream.write("\n")
        written += 1
    return written


def read_jsonl(stream: IO[str]) -> Iterator[Memory]:
    """Parse a JSONL export. Every record is marked ``origin='imported'``.

    That marking is load-bearing, not bookkeeping: ``command_exit_code`` refuses to run for
    imported records without a second explicit opt-in, and file predicates refuse to read
    outside the project root for them. See SECURITY.md.
    """
    for number, line in enumerate(stream, start=1):
        text = line.strip()
        if not text:
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise UsageError(f"line {number} is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise UsageError(f"line {number} is not a JSON object")
        try:
            memory = Memory.from_json(payload)
        except RecordError as exc:
            # Name the line: a bad record in the middle of a large export is otherwise a
            # needle-in-a-haystack for whoever has to fix the file.
            raise UsageError(f"line {number}: {exc}") from exc
        memory.origin = "imported"
        yield memory
