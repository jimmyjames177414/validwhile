"""Helpers shared by the test modules.

Kept out of ``conftest.py`` so test modules can import them by name; pytest puts the ``tests``
directory on ``sys.path``, and a conftest is not importable that way.
"""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

FIXED_NOW = datetime(2026, 9, 2, 12, 0, 0, tzinfo=timezone.utc)


def git(root: Path, *args: str) -> str:
    """Run real git in ``root`` and return stdout, raising on failure.

    A hermetic environment: no system or user config, no credential prompts, no locale
    surprises. A fixture that depends on the developer's ``~/.gitconfig`` is not a fixture.
    """
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=True,
        env={
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "HOME": str(root),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        },
    )
    return completed.stdout


def write(root: Path, relative: str, content: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")  # CRLF would change the checksum
    return path


def commit_all(root: Path, message: str) -> str:
    """Stage everything and commit. Returns the new HEAD sha."""
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "--no-gpg-sign", "-m", message)
    return git(root, "rev-parse", "HEAD").strip()
