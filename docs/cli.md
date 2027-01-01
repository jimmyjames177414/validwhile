# CLI

`validwhile --help` is generated from the code and is always right. This page covers the
things `--help` cannot say.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Nothing stale. |
| `1` | At least one claim is stale. With `--strict`, also when anything is suspect. |
| `2` | The command itself was wrong: no store, bad arguments, unreadable file. |

A `suspect` record does **not** fail the build by default. A flaky network should not turn
your pipeline red, but you should be able to choose that, so `--strict` exists.

The contract is verified end to end by `scripts/verify-exit-codes.sh`, which CI runs on Linux
and macOS. Run it yourself:

```bash
VALIDWHILE=./.venv/bin/validwhile ./scripts/verify-exit-codes.sh
```

## Commands

### `init`

Creates `.validwhile/store.db`. Idempotent. Everything else finds it by walking up from the
current directory, so you can run `validwhile check` from anywhere inside the project.

### `add`

```bash
validwhile add "Authentication uses JWT bearer tokens" \
    --evidence 'src/auth/**' \
    --source CLAUDE.md:42
```

`--while` defaults to `git_paths_unchanged` when `--evidence` is given. `--evidence` fills in
the obvious contract parameter (`paths`, or `path` for `file_checksum`) and is also stored on
the record as human-facing prose.

For everything else, `--param KEY=VALUE` sets a string and `--param-json KEY=JSON` sets a
structured value:

```bash
validwhile add "The pricing page lists three tiers" \
    --while url_etag \
    --param url=https://example.invalid/pricing

validwhile add "Both auth entry points still exist" \
    --while file_exists \
    --param-json 'paths=["src/auth/middleware.ts","src/auth/session.ts"]'
```

`add` **anchors** the contract against the world before storing it: it fills in the current
`HEAD`, the current digest, the current `ETag`. If it cannot (no git, URL unreachable), it
warns and stores the record as `proposed` rather than inventing a value nobody observed.

`--confidence` is stored exactly as typed and never touched again. See
[records.md](records.md).

### `check`

The one that matters.

```bash
validwhile check                      # human report, exit 1 if anything is stale
validwhile check --json               # machine report, same exit code
validwhile check --strict             # suspect fails the build too
validwhile check --verbose            # list healthy records instead of counting them
validwhile check --include-uncommitted  # compare against the working tree
validwhile check --offline            # never touch the network
validwhile check --no-write           # report only; do not record the new states
validwhile check --dry-run            # say what would be touched; evaluate nothing
```

`check` writes back: a record that went stale is stored stale, with the transition appended to
its history. `--dry-run` and `--no-write` write nothing.

**Use `--no-write` in a pre-commit hook.** Recording state modifies `.validwhile/store.db`,
and pre-commit fails any hook that touched a tracked file, even one whose check passed. A
gate reports; it does not mutate. The shipped hooks all pass it.

`--dry-run` is the safe first move on a store you did not write. It lists every URL that would
be fetched and every command that is present, tagged with its origin, and runs none of them.

### `revalidate`

```bash
validwhile revalidate 01M1HYH4
validwhile revalidate --all-stale
```

Re-anchors the contract to the world as it is now, then re-checks. This is the **only** way
out of `stale`, and it is a deliberate act: you are asserting that you re-read the claim and
it is still true. If the re-anchor fails, or the evidence is gone, the record stays stale.

Ids can be abbreviated to any unambiguous prefix, the way git takes short shas.

### `invalidate` / `supersede`

```bash
validwhile invalidate 01M1HYH4 --reason "we deleted the feature"
validwhile supersede 01M1HYH4 --by 01M1HZ92
```

Both are terminal. Retired records are never re-checked and cannot fail a build.

### `scan-rules`

```bash
validwhile scan-rules CLAUDE.md            # propose, print, write nothing
validwhile scan-rules CLAUDE.md --apply    # store the proposals
```

Deterministic extraction, no model. It **proposes**; you confirm. Read
[scan-rules.md](scan-rules.md) for exactly what the heuristic does and, more usefully, what
it misses.

### `export` / `import`

```bash
validwhile export -o memories.jsonl
validwhile export --state stale --format cxs
validwhile import memories.jsonl --on-conflict skip
```

JSONL out is one record per line, the same shape as
[`schemas/memory.schema.json`](../schemas/memory.schema.json).

**Every imported record is marked `imported`, whatever the file claims.** That marking is
load-bearing, not bookkeeping: it gates command execution and confines file access. See
[SECURITY.md](../SECURITY.md).

`--format cxs` emits CXS v0.1 Interventions instead; see [cxs-interop.md](cxs-interop.md).

### `list` / `show` / `predicates`

```bash
validwhile list --state stale
validwhile show 01M1HYH4          # full record, including the transition history
validwhile predicates             # every predicate type this build implements
```

## Shared options

Every command that evaluates something takes:

| Flag | Effect |
|---|---|
| `--root DIR` | Project root. Defaults to the nearest ancestor with a `.validwhile/`. |
| `--timeout SECONDS` | Per-predicate wall-clock budget. Default 10. |
| `--workers N` | Parallel evaluations. Default 8. Never changes the answer. |
| `--offline` | No network. URL predicates report `suspect`. |
| `--allow-commands` | Let command predicates you wrote run. Off by default. |
| `--allow-imported-commands` | Also let imported ones run. Requires the flag above too. |
| `--include-uncommitted` | Compare git evidence against the working tree. |

## In CI

```yaml
- run: uvx --from git+https://github.com/jimmyjames177414/validwhile validwhile check --offline
```

It is not on PyPI, so a bare `pipx run validwhile` would run somebody else's code if that name
were ever taken.

Exit 1 fails the job. Add `--strict` if you would rather a check you could not run also
stopped the build.

## As a pre-commit hook

```yaml
repos:
  - repo: https://github.com/jimmyjames177414/validwhile
    rev: main          # no release is tagged yet; pin a commit sha for reproducibility
    hooks:
      - id: validwhile
```

The shipped hook runs `check --include-uncommitted --offline --no-write`:

* `--include-uncommitted` because at pre-commit time the change is in the index, not `HEAD`;
* `--offline` because a hook must not be able to hang on someone else's slow server;
* `--no-write` because a hook that modifies a tracked file is failed by pre-commit even when
  the check itself passed.

`validwhile-online` and `validwhile-strict` are also available.

When the hook refuses a commit, read the claim again. If it is wrong now, `validwhile
invalidate <id> --reason "..."` (and mend the sentence it came from). If it is still true,
`validwhile revalidate <id>` and commit again. If its evidence was renamed or deleted,
`revalidate` cannot help, and the report names what does. If you commit the store itself,
`git add .validwhile` first, as the report then says: pre-commit shows the hook only what is
staged. A commit that leaves the evidence of a healthy claim alone is never refused.

## Committing the store

`.validwhile/store.db` is a SQLite file. `init` writes a `.validwhile/.gitignore` for the
transient WAL sidecars, and leaves the decision about the database itself to you:

* **Commit it** and the claims travel with the branch, which is the point, at the cost of a
  binary blob in your history that nobody can review in a diff.
* **Gitignore it and commit `validwhile export -o memories.jsonl` instead.** One JSON record
  per line, reviewable, mergeable, and `validwhile import` reads it straight back. Note that
  import marks every record `imported`, which is deliberate (see [SECURITY.md](../SECURITY.md)),
  so this is best for a store you rebuild rather than one you round-trip constantly.
