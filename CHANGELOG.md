# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- `add` and `revalidate` also record evidence that is changed and not committed yet, on disk and
  staged, so the commit hook lets that commit through when the claim is still true. A commit that
  leaves the evidence alone passes too.
- When the evidence was renamed or deleted, the report no longer prints `revalidate`, which cannot
  help, and says what does.
- When the store itself is committed, a refusal says that it has to be staged again.
- A file name that is not UTF-8, or not in the Windows code page, no longer makes other records
  `suspect` or ends the report in a crash.
- `.validwhile/` is never evidence, also when a pattern such as `**` covers it.
- Evidence that matches no file git tracks, such as a path with a typing mistake, is `suspect`
  and no longer `verified`.
- The id in the `action` line is as long as it has to be to name one record.
- A `stale` record whose evidence came back says why it is still stale.
- `expires_at` says so when a time without a zone was read as UTC.

## [0.1.0] - 2026-09-02

First release. Alpha: the record format and CLI may change before 1.0.

### Added

- **Eleven predicate types** behind one interface: `git_paths_unchanged`,
  `git_commit_reachable`, `file_checksum`, `file_exists`, `file_absent`, `url_etag`,
  `url_last_modified`, `dependency_version`, `expires_at`, `superseded_by`, and the gated
  `command_exit_code` escape hatch. All deterministic; none calls a model.
- **The UNKNOWN safety rule.** A predicate that cannot be evaluated returns `UNKNOWN`, which
  surfaces as `suspect` and never as `valid`. It also never manufactures `stale`, and never
  downgrades an already-stale record.
- **A seven-state machine** (`proposed → verified → valid → suspect → stale`, plus terminal
  `invalidated` and `superseded`) with an append-only history.
- **`validwhile check` exits 1 on stale, 0 on clean, 2 on a usage error.** `--strict` also
  fails on `suspect`.
- **`.pre-commit-hooks.yaml`** with three hooks: `validwhile` (offline, sees the staged
  change), `validwhile-online`, and `validwhile-strict`.
- **SQLite store** at `.validwhile/store.db` with JSONL export and import.
- **`scan-rules`**: deterministic claim extraction from `CLAUDE.md` / `AGENTS.md`. Proposes;
  a human confirms.
- **CXS v0.1 interop.** `export --format cxs` emits Interventions, including the mandatory
  `noop` control arm.
- **The offline demo** in `examples/stale_claude_md/`: a real git repository built in a
  tmpdir, a fictional `CLAUDE.md`, and a claim going stale. No model, no network, no API key.

### Security

- `command_exit_code` is **off by default**, executes without a shell, and requires a second
  separate flag (`--allow-imported-commands`) for records that arrived through
  `validwhile import`.
- Imported records are confined to the project root for file, checksum and dependency
  predicates, and cannot set a working directory outside it.
- URL predicates accept `http` and `https` only; `file://` is refused.
- `origin` is overwritten with `imported` on the way in, whatever the incoming file claims.

### Fixed

Two bugs found by the test suite while writing it, both before release:

- CPython's `glob` returns `<dir>/` for the pattern `<dir>/**` even when `<dir>` does not
  exist, which made `file_exists` report a match for a missing path, a false PASS, the one
  direction this tool must never fail in. Results are now filtered to paths that really
  exist.
- The shipped pre-commit hook failed on a *clean* tree, because `check` recorded the new
  states, which modified `.validwhile/store.db`, and pre-commit fails any hook that touched a
  tracked file. Found by running the real hook rather than by reading the code. `check
  --no-write` now exists and every shipped hook uses it.
- `apply_transition` to a record's current state was an unspecified no-op. It is now
  documented and tested as a re-stamp rather than a transition, so a nightly check on a
  healthy store does not grow every record's history forever.

### Not built yet

Named here rather than stubbed: Mem0 / Zep / Letta adapters, an MCP server, LLM claim
extraction, database-query and API-schema predicates, cascade invalidation, function-level
evidence binding, batched git diffs (each record currently spawns its own subprocesses), and
a web dashboard.

[Unreleased]: https://github.com/jimmyjames177414/validwhile/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/jimmyjames177414/validwhile/releases/tag/v0.1.0
