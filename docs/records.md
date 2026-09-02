# The record

One claim, its evidence, and the condition under which it stays believable. Schema:
[`schemas/memory.schema.json`](../schemas/memory.schema.json).

```json
{
  "schema_version": "0.1",
  "id": "01M1HYH4A5RAZ2E9Z97NHZTB20",
  "claim": "Authentication uses JWT bearer tokens",
  "evidence": ["src/auth/**"],
  "source": { "kind": "human", "ref": "CLAUDE.md:8" },
  "observed_at": "2026-09-02T15:41:00Z",
  "verified_at": "2026-09-02T15:41:00Z",
  "confidence": 0.95,
  "state": "stale",
  "origin": "local",
  "valid_while": {
    "type": "git_paths_unchanged",
    "paths": ["src/auth/**"],
    "since_commit": "f8e98713c2b1..."
  },
  "last_checked_at": "2026-09-02T16:02:00Z",
  "last_reason": "src/auth/** changed after this was verified",
  "history": [
    { "at": "2026-09-02T15:41:00Z", "from": "proposed", "to": "verified",
      "reason": "src/auth/** unchanged since f8e9871" },
    { "at": "2026-09-02T16:02:00Z", "from": "verified", "to": "stale",
      "reason": "src/auth/** changed after this was verified" }
  ]
}
```

## Fields worth explaining

**`valid_while`** is the whole idea. It is the condition that would make the claim false,
stored **as data, next to the claim**, in a form a different process can re-execute later.
That portability is the packaging contribution: in a truth-maintenance system the
justification is an internal graph, and in Bazel it is implicit in the action graph. Here it
is a JSON object you can read, diff, review, and email to somebody.

Parameters sit flat alongside `type` rather than in a nested `params` bag, so a human reading
the file sees one obvious object.

**`evidence`** is the human-facing list. **`valid_while`** is what the machine checks. They
usually agree, and when they do not, the machine one is what happened.

**`confidence` is author-asserted and validwhile never computes, adjusts, or infers it.** It
is whatever number you typed. There is no model scoring your claims and no arithmetic
adjusting the value as checks pass or fail. A computed-looking confidence score would be a
fake metric, and this project is not going to ship one. If you do not have a considered number
in mind, leave it out.

**`origin`** is `local` for records you created and `imported` for anything that came through
`validwhile import` — set on the way in, overriding whatever the file said. It gates command
execution and confines file access. See [SECURITY.md](../SECURITY.md).

**`id`** is a ULID: a 48-bit millisecond timestamp plus 80 random bits, Crockford base32.
Sortable by creation time, so `list` is stable without a separate index. Any unambiguous
prefix works as an argument, like a short sha.

**`history`** is append-only and never rewritten. A check that does not change the state
updates `last_checked_at`/`last_reason` and appends nothing, so a nightly run on a healthy
store does not grow the file forever.

**`schema_version`** is mandatory. A reader that does not recognise it must reject the record
rather than guess at its shape; `Memory.from_json` does exactly that.

## Where it lives

`.validwhile/store.db`, a SQLite file next to the code the claims are about, so the store
travels with the branch. The full record is one JSON column with a few values denormalised
into columns for querying — the JSON is the source of truth, and `validwhile export` is a
straight dump of it, so nothing exists only inside the database.

No service, no daemon, no container, no Postgres. Local-first, because a staleness check that
needs infrastructure will not be run.

## What "stale" actually means

**"The evidence changed" is not "the claim is false."**

`src/auth/**` changing might mean JWTs were ripped out. It might mean somebody fixed a typo in
a comment. validwhile cannot tell the difference and does not pretend to. `stale` means *stop
trusting this until a human re-reads it*, which is a claim about your confidence, not about
the world.

This distinction is the most important thing on this page. A tool that blurred it would either
be ignored (too many false alarms presented as facts) or dangerous (silence read as
confirmation). Keeping the tool useful means keeping the claim modest.
