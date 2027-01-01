# Predicates

Eleven types, all deterministic, none of which calls a model. Every one answers **PASS**,
**FAIL** or **UNKNOWN**, and the third answer is the one that keeps the tool honest: it means
*I could not look*, and it can never turn into `valid`.

`validwhile predicates` prints this list from the running build.

| Type | Valid while... | Required parameters |
|---|---|---|
| `git_paths_unchanged` | none of `paths` changed in git since `since_commit` | `paths`, `since_commit` |
| `git_commit_reachable` | `commit` is still an ancestor of `ref` | `commit` |
| `file_checksum` | `path` still hashes to `sha256` | `path`, `sha256` |
| `file_exists` | every listed path or glob still matches something | (`paths`) |
| `file_absent` | none of the listed paths match anything | (`paths`) |
| `url_etag` | the URL's `ETag` is unchanged | `url`, `etag` |
| `url_last_modified` | the URL's `Last-Modified` is no newer | `url`, `last_modified` |
| `dependency_version` | `package` is still pinned to `version` in a lockfile | `package`, `version` |
| `expires_at` | now is before `at` | `at` |
| `superseded_by` | no memory with id `memory_id` exists yet | `memory_id` |
| `command_exit_code` | a command still exits as expected | `command` |

---

## git_paths_unchanged

The one that earns the install.

```json
{ "type": "git_paths_unchanged", "paths": ["src/auth/**"], "since_commit": "abc123def" }
```

Runs `git diff --name-status -M -z <since_commit> HEAD` and matches the result against your
patterns. Rename detection is on, and **both sides of a rename fail**: a claim bound to
`src/auth/**` is just as broken when the file moved to `src/security/` as when it was edited.

`--include-uncommitted` compares against the working tree instead of `HEAD`, which subsumes
committed, staged and unstaged changes. That is what the pre-commit hook uses, because at
pre-commit time the change you care about is in the index and not yet in history.

`add` and `revalidate` pin `HEAD`. When the evidence has changes that are not committed yet,
they also record the blob shas of what was there to read, under `uncommitted`: the version on
disk, and the staged one if it differs. New files count, ignored ones do not.

| What you run | What is held against those versions |
|---|---|
| `check` | `HEAD` |
| the commit hook | the commit in the making: pre-commit puts edits that are not staged aside |
| `check --include-uncommitted` by hand | the work tree |

Any other content fails. Two cases in between:

* A commit that leaves the evidence as `HEAD` has it passes, even when you read an edit that is
  not finished. It does not touch the evidence.
* When the edit you read is neither committed nor on disk any more, `check` says UNKNOWN. That
  includes a CI run on a commit that has the fact and not yet the edit.

**UNKNOWN when:** `git` is not on `PATH`; the directory is not a work tree; `since_commit` is
not present (shallow clone, rewritten history); the diff fails for any other reason; the
contract has no anchor; what was read is gone (above); one of the `paths` matches no file that
git tracks (a typing mistake, or an ignored file, which git would call unchanged for ever).

**Evidence that was renamed or deleted** cannot be revalidated, because there is nothing to
re-read at that path. The report says so: retire the record with `invalidate`, and if the claim
is still true, `add` it again with the new path.

**A path that matches nothing on purpose** ("nothing lives in `src/legacy/`") cannot be told
from a typing mistake, so it is `suspect`, and still turns `stale` the day a file appears there.
Say what you mean instead: `--while file_absent --evidence 'src/legacy/**'` is `valid` until then.

validwhile's own `.validwhile/` is never evidence, also when `**` covers it.

**Pattern rules** (`src/validwhile/globmatch.py`, pinned by `tests/test_globmatch.py`):

* `*` matches within one path segment, `?` matches one character, neither crosses `/`.
* `**` as the last segment matches one or more segments: `src/auth/**` covers
  `src/auth/x.ts` and `src/auth/deep/y.ts` but not `src/auth` itself.
* `**` in the middle matches zero or more: `a/**/b` covers `a/b` and `a/x/y/b`.
* A pattern with no wildcard matches that exact path **or anything beneath it**, so a bare
  `src/auth` behaves the way you would expect rather than silently matching nothing.
* Character classes (`[abc]`) are **not** supported; the brackets are literal.
* Case sensitive. Backslashes are normalised to `/`, and an accented letter is the same in both
  ways of writing it (macOS and git differ).

This is our own matcher, not git's pathspec and not `fnmatch`. Git's `:(glob)` magic,
gitignore syntax and `fnmatch` all disagree about `**`, and owning the rules means they are
specified by tests rather than by a git version.

## git_commit_reachable

```json
{ "type": "git_commit_reachable", "commit": "abc123def", "ref": "main" }
```

Catches what a path diff cannot: a rebase or force-push that removed the commit the claim was
anchored to. The evidence did not change, it stopped existing.

**FAIL** when the commit exists but is not an ancestor of `ref`, or when it is absent from a
full clone. **UNKNOWN** when the repository is shallow and the object is missing, because
there the absence proves nothing.

## file_checksum

```json
{ "type": "file_checksum", "path": "config/schema.sql", "sha256": "9f2c..." }
```

Notices an edit that was never committed, and needs no repository. Prior art everywhere:
Bazel action-cache keys, Nix, Rails cache digests, and EvidenceSpine, which already does
exactly this over grounded excerpts.

**FAIL** when the digest differs *or the file is gone*: a deletion is a definite change.
**UNKNOWN** when the file exists but cannot be read, or when the path is a directory.

## file_exists / file_absent

```json
{ "type": "file_exists", "paths": ["src/auth/middleware.ts", "docs/**/*.md"] }
```

Existence checking, which `lzy02712-spec/agents-md-drift` already does well for AGENTS.md.
It is here so a store can mix an existence check with a git check and a dependency check
without you learning three tools.

`file_absent` is the useful inverse: *"the legacy module is gone"* quietly becomes false the
day somebody restores it.

**Note on globs.** These two use Python's `glob` (which touches the filesystem), not the
matcher above (which filters strings from a diff). The results are filtered to paths that
really exist, because CPython's `glob` returns `<dir>/` for the pattern `<dir>/**` even when
`<dir>` does not exist. Unfiltered, that would report a match for a missing path, which is a
false PASS.

## url_etag / url_last_modified

```json
{ "type": "url_etag", "url": "https://example.invalid/pricing", "etag": "\"v1-abc\"" }
```

Conditional revalidation, RFC 9110 §13.1.1, used as intended: `If-None-Match` (or
`If-Modified-Since`) and a `304` means unchanged. `Last-Modified` values are compared as
dates, because HTTP-date has three legal spellings and byte equality would cry wolf when a
server switched between them.

**PASS** on `304`, or on `200` whose validator matches. **FAIL** on a different validator, or
`404`/`410`. **UNKNOWN** on a timeout, a DNS failure, any other status, `--offline`, or a
server that sends no validator at all.

This predicate is only as good as the server. Plenty of sites send no `ETag` (permanently
`suspect`) or a new one on every request because the footer has a timestamp (permanently
`stale`). Neither is a bug here, and neither is fixable from this side.

Only `http` and `https` are accepted. `file://` would turn an imported store into a local file
reader.

## dependency_version

```json
{ "type": "dependency_version", "package": "httpx", "version": "0.27.2" }
```

Lockfiles only: `uv.lock`, `poetry.lock`, `package-lock.json`, `requirements.txt`, tried in
that order unless `manifest` names one. Python names are normalised per PEP 503, so
`Flask-Login`, `flask_login` and `flask.login` are the same distribution.

`pyproject.toml` and `package.json` are deliberately **not** read: they declare ranges, and a
range that still matches tells you nothing about which version is installed.

**FAIL** when the version differs or the package is gone. **UNKNOWN** when no lockfile is
found, or one is found and does not parse.

Adding a format is a good first issue: write the parser, add a fixture, add the malformed
case.

## expires_at

```json
{ "type": "expires_at", "at": "2027-01-01T00:00:00Z" }
```

Included for completeness, not because it is the point. A TTL is what everyone already has,
and it is the mechanism this project argues against: time is a proxy for change, and a poor
one. Use it when the claim really is about a date, not as a substitute for naming the
evidence.

Give the time zone, `Z` or an offset such as `-06:00`. A time without one is read as UTC, and
the report says so.

## superseded_by

```json
{ "type": "superseded_by", "memory_id": "01J2X..." }
```

The one predicate whose failure is not staleness. When the replacement appears, the record
moves to `superseded` rather than `stale`: nothing about the world went wrong, a newer
statement took over.

## command_exit_code

```json
{ "type": "command_exit_code", "command": ["pytest", "-q", "tests/test_auth.py"],
  "expect_exit_code": 0 }
```

The escape hatch, and the dangerous one. **Read [SECURITY.md](../SECURITY.md) before enabling
it.** Off by default; imported records need a second, separate opt-in; never run through a
shell.

**UNKNOWN** when disabled by policy, when the binary is missing, or when it times out. None
of those tell you anything about the claim.

---

## Adding one

1. Subclass `Predicate` in `src/validwhile/predicates/`.
2. Set `type`, `summary`, `required`, and `network` if it makes requests.
3. Implement `evaluate`. Return `unknown(...)` for **every** case you cannot answer.
4. Implement `anchor` if the contract can be re-pinned to the current world.
5. `register(YourPredicate())`, and import the module in `predicates/__init__.py`.
6. Tests, including at least one UNKNOWN case. `tests/test_predicate_unknown.py` has a
   parametrised test that will pick your predicate up automatically and assert it cannot
   pass on an empty contract.
