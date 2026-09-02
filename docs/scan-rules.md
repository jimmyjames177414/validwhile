# scan-rules

Pulls candidate claims out of a `CLAUDE.md` or `AGENTS.md`. Deterministic, no model.

```bash
validwhile scan-rules CLAUDE.md            # propose; write nothing
validwhile scan-rules CLAUDE.md --json     # the same, machine readable
validwhile scan-rules CLAUDE.md --apply    # store them
```

## It proposes; you confirm

That is not modesty. It is the honest limit of a regex over prose: this can tell that a
sentence *mentions* `src/auth/**`, and it cannot tell whether the sentence is *about*
`src/auth/**`.

A claim bound to the wrong evidence is worse than no claim at all, because it produces
confident silence — a check that passes forever while the thing it was supposed to watch
drifts. Read the proposals before `--apply`, and expect to edit some.

## The heuristic, in full

1. Fenced code blocks are skipped entirely. A path inside a fence is an example, not an
   assertion about this repository.
2. Headings are skipped. A heading is a label, not a claim.
3. Every other line has its bullet marker stripped and is split into sentences.
4. A sentence is a candidate only if it names at least one **path-like token** or a URL.
5. Path-like means a backticked span containing `/` or `*`, a backticked span ending in a
   known source extension, or a bare word ending in one of those extensions.
6. Markdown decoration — backticks, emphasis, link syntax — is stripped from the stored claim,
   so what you end up reading is a plain sentence.
7. Fragments shorter than 12 characters are dropped.

Then binding:

* a token naming an existing **directory** becomes `dir/**`;
* a token naming an existing **file** is kept exactly as written;
* a token matching neither is kept verbatim, because a path in an instruction file that does
  not exist is itself worth knowing about;
* path evidence binds to `git_paths_unchanged`; a proposal with only URLs binds to `url_etag`.

The anchor (`since_commit`, `etag`) is left empty and filled in against the live world by
`--apply`, so a contract never carries a value nobody observed.

## What it misses

The interesting part, and the reason this is a starting point rather than a workflow.

* **Claims with no path in them.** "Session cookies are not used anywhere" is a real,
  checkable-in-principle claim, and this finds nothing to bind it to. Most of the interesting
  sentences in a `CLAUDE.md` are like this.
* **Claims spanning several sentences or a bullet list.** Each sentence is judged alone.
* **Prose references.** "the auth middleware" is a reference to `src/auth/middleware.ts` that
  no regex here will resolve.
* **Over-binding.** A sentence that mentions three files gets all three as evidence, so any
  one of them changing marks it stale. Sometimes right, often too broad.
* **Under-binding.** A claim about one function binds to the whole file. There is no
  sub-file granularity in v0.1.

Every miss is a false negative you will never hear about. If a claim matters, add it by hand
with `validwhile add` rather than hoping the scanner sees it.

## Example

Given a fictional `CLAUDE.md`:

```markdown
# CLAUDE.md

## Authentication

Authentication uses JWT bearer tokens, verified in `src/auth/middleware.ts`.
Session cookies are **not** used anywhere.

## Storage

- Notes are stored in `var/larkspur.db`.
```

`scan-rules` proposes the first and third sentences and silently ignores the second — which is
arguably the most important one on the page. That is the shape of the trade-off.
