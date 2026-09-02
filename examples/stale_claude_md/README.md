# The stale CLAUDE.md demo

```bash
python examples/stale_claude_md/demo.py           # run it and clean up
python examples/stale_claude_md/demo.py --keep    # leave the repo behind to poke at
```

**No API key. No network. No cassettes. No model.** validwhile is the only project in this
family whose demo needs no model access at all, and this is that demo.

## What it does

1. Builds a **real git repository** in a temporary directory, with a fictional `CLAUDE.md`
   for a made-up note-taking API called Larkspur. The file says *"Authentication uses JWT
   bearer tokens. The token is verified in `src/auth/`."*
2. Records that claim with `validwhile add`, bound to `src/auth/**` and anchored to the
   current commit.
3. Runs `validwhile check`. Clean. Exit 0.
4. Commits a change that rips out JWTs and replaces them with server-side sessions. **The
   `CLAUDE.md` is not touched** — which is exactly the problem, and exactly what happens in
   real repositories.
5. Runs `validwhile check` again. The claim is stale, the report names the two files that
   changed and the commit range, and the process exits 1.

Everything is real: real `git init`, real commits, the real installed CLI as a subprocess, and
real exit codes. Nothing is stubbed.

## What it is showing

Nobody told the tool anything. No contradicting fact arrived, no episode was narrated, no
model was asked to judge whether the sentence was still true. The world changed and the check
noticed, because the claim was stored with the condition that would make it false.

Exit code 1 is the part that makes it adoptable: that is what fails a pre-commit hook or a CI
job.

## Cleaning up

The temporary repository is deleted on exit unless you pass `--keep`, in which case the path
is printed. Everything lives under your system temp directory; nothing is written inside this
repository.

## Determinism

The transcript is stable except for commit shas, ULIDs, and the date — those differ on every
run, which is why the README says so next to the pasted output rather than pretending
otherwise.
