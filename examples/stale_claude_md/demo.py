#!/usr/bin/env python3
"""Watch a line in a CLAUDE.md go stale. Fully offline, no API key, no cassettes.

Everything here is real: a real git repository built in a temporary directory, real commits,
and the real ``validwhile`` CLI. Nothing is stubbed, and no model is called at any point --
validwhile never calls one.

    python examples/stale_claude_md/demo.py           # run and clean up
    python examples/stale_claude_md/demo.py --keep    # leave the repo behind to poke at

The repository, the company and the code in it are invented for this demo.
"""

from __future__ import annotations

import argparse
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CLAUDE_MD = """\
# CLAUDE.md - notes for the coding agent

Larkspur is a small note-taking API. Read this before changing anything.

## Authentication

Authentication uses JWT bearer tokens. The token is verified in `src/auth/` on every
request, and the decoded subject is attached to the request context.

## Storage

Notes live in a single SQLite file at `var/larkspur.db`.
"""

MIDDLEWARE_V1 = """\
// Verify the bearer token on every request and attach the subject.
export function authenticate(request) {
  const token = request.headers.authorization?.slice("Bearer ".length);
  request.subject = verifyJwt(token).sub;
}
"""

MIDDLEWARE_V2 = """\
// Session cookies replaced JWTs: look the session up in the store instead of
// verifying a signature.
export function authenticate(request) {
  const sessionId = request.cookies.larkspur_session;
  request.subject = sessionStore.get(sessionId)?.subject ?? null;
}
"""

SESSION_STORE = """\
// Server-side session store. Introduced when JWTs were removed.
export const sessionStore = new Map();
"""


def run(args: list[str], cwd: Path, *, check: bool = True) -> subprocess.CompletedProcess[str]:
    # Flush first: our stdout is block-buffered when piped, the child's is not, and without
    # this the transcript comes out in the wrong order.
    sys.stdout.flush()
    return subprocess.run(args, cwd=cwd, text=True, check=check)


def validwhile(args: list[str], cwd: Path) -> int:
    """Invoke the installed CLI as a real subprocess, so exit codes are the real thing."""
    print(f"$ validwhile {shlex.join(args)}", flush=True)
    completed = subprocess.run(
        [sys.executable, "-m", "validwhile", *args], cwd=cwd, text=True, check=False
    )
    sys.stdout.flush()
    return completed.returncode


def banner(text: str) -> None:
    print(f"\n{'=' * 78}\n{text}\n{'=' * 78}", flush=True)


def build_repo(root: Path) -> None:
    run(["git", "init", "--quiet", "--initial-branch=main", "."], root)
    run(["git", "config", "user.email", "demo@example.invalid"], root)
    run(["git", "config", "user.name", "Larkspur Demo"], root)

    (root / "src" / "auth").mkdir(parents=True)
    (root / "CLAUDE.md").write_text(CLAUDE_MD, encoding="utf-8")
    (root / "src" / "auth" / "middleware.js").write_text(MIDDLEWARE_V1, encoding="utf-8")
    run(["git", "add", "-A"], root)
    run(["git", "commit", "--quiet", "-m", "Larkspur: JWT auth, plus notes for the agent"], root)


def break_the_claim(root: Path) -> None:
    (root / "src" / "auth" / "middleware.js").write_text(MIDDLEWARE_V2, encoding="utf-8")
    (root / "src" / "auth" / "session_store.js").write_text(SESSION_STORE, encoding="utf-8")
    run(["git", "add", "-A"], root)
    run(["git", "commit", "--quiet", "-m", "Replace JWTs with server-side sessions"], root)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="do not delete the temporary repo")
    args = parser.parse_args()

    root = Path(tempfile.mkdtemp(prefix="validwhile-demo-"))
    try:
        banner("1. Build a real git repo with a CLAUDE.md that claims JWT auth")
        build_repo(root)
        print(f"repo: {root}\n", flush=True)
        print(CLAUDE_MD, flush=True)

        banner("2. Record the claim, bound to the code it rests on")
        validwhile(["init"], root)
        validwhile(
            [
                "add",
                "Authentication uses JWT bearer tokens",
                "--evidence",
                "src/auth/**",
                "--while",
                "git_paths_unchanged",
                "--source",
                "CLAUDE.md:8",
                "--confidence",
                "0.95",
            ],
            root,
        )

        banner("3. Nothing has changed yet, so the claim still holds")
        code = validwhile(["check"], root)
        print(f"$ echo $?\n{code}", flush=True)

        banner("4. Someone rips out JWTs and ships session cookies")
        break_the_claim(root)
        run(["git", "--no-pager", "log", "--oneline", "-2"], root)

        banner("5. Nobody edited CLAUDE.md. validwhile notices anyway")
        code = validwhile(["check"], root)
        print(f"$ echo $?\n{code}", flush=True)

        banner("What just happened")
        print(
            "The sentence in CLAUDE.md is now false, and no human told the tool so.\n"
            "No model was called. No network was touched. No API key exists.\n"
            "`validwhile check` exited 1, which is how it gates a commit or a CI job."
        )
        return code
    finally:
        if args.keep:
            print(f"\nrepo left at {root}", flush=True)
        else:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
