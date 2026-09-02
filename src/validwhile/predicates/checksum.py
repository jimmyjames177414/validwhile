"""Content digest over a single file.

The narrower cousin of ``git_paths_unchanged``: it does not need a repository, and it notices
an edit that was never committed. Prior art is everywhere -- Bazel action-cache keys, Nix,
Rails cache digests, and EvidenceSpine, which already recomputes sha256 over grounded
excerpts for exactly this purpose.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from ..models import Memory, ValidityContract
from ..pathsafe import resolve_target
from .base import EvalContext, Predicate, PredicateResult, failed, passed, register, unknown

_CHUNK = 1 << 20


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


class FileChecksum(Predicate):
    """Valid while ``path`` still hashes to ``sha256``."""

    type = "file_checksum"
    summary = "A file still has the recorded sha256 digest"
    required = ("path", "sha256")

    def evaluate(self, memory: Memory, ctx: EvalContext) -> PredicateResult:
        contract = memory.valid_while
        raw_path = contract.get("path")
        expected = contract.get("sha256")
        if not isinstance(raw_path, str) or not raw_path:
            return unknown("contract has no path to hash")
        if not isinstance(expected, str) or not expected:
            return unknown("contract has no sha256 to compare against")

        target, refusal = resolve_target(
            ctx.repo_root, raw_path, confine=memory.origin == "imported"
        )
        if target is None:
            return unknown(refusal or "path could not be resolved")

        detail: dict[str, Any] = {"path": raw_path, "expected_sha256": expected}
        if not target.exists():
            # Deleted is a definite change, not an inability to look.
            return failed(f"{raw_path} no longer exists", **detail)
        if target.is_dir():
            return unknown(f"{raw_path} is a directory; file_checksum needs a file", **detail)
        try:
            actual = sha256_file(target)
        except OSError as exc:
            return unknown(f"could not read {raw_path}: {exc}", **detail)

        detail["actual_sha256"] = actual
        if actual == expected.lower():
            return passed(f"{raw_path} matches the recorded digest", **detail)
        return failed(
            f"{raw_path} changed (sha256 {expected[:12]}... -> {actual[:12]}...)", **detail
        )

    def anchor(self, memory: Memory, ctx: EvalContext) -> ValidityContract | None:
        raw_path = memory.valid_while.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            return None
        target, refusal = resolve_target(
            ctx.repo_root, raw_path, confine=memory.origin == "imported"
        )
        if target is None or refusal is not None or not target.is_file():
            return None
        try:
            return memory.valid_while.with_params(path=raw_path, sha256=sha256_file(target))
        except OSError:
            return None


register(FileChecksum())
