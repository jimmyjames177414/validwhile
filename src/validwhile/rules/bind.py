"""Turning a proposal into a record: choosing evidence patterns and a contract.

Binding is where the tool is most likely to be wrong, so the rules are boring and visible:

* a token that names an existing directory becomes ``dir/**``;
* a token that names an existing file stays exactly as written;
* a token that matches neither is kept verbatim and reported, because a path in an
  instruction file that does not exist is itself worth knowing about.

No guessing beyond that. ``docs/scan-rules.md`` shows the output you are expected to edit.
"""

from __future__ import annotations

from pathlib import Path

from ..models import Memory, Source, ValidityContract, new_id
from .scan import Proposal


def normalise_evidence(tokens: list[str], root: Path) -> list[str]:
    """Expand directories to ``dir/**``, de-duplicate, keep input order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for token in tokens:
        pattern = token.strip().strip("`")
        if not pattern:
            continue
        if "*" not in pattern:
            candidate = root / pattern
            try:
                if candidate.is_dir():
                    pattern = pattern.rstrip("/") + "/**"
            except OSError:  # pragma: no cover -- unreadable parent directory
                pass
        if pattern not in seen:
            seen.add(pattern)
            ordered.append(pattern)
    return ordered


def contract_for(proposal: Proposal, evidence: list[str]) -> ValidityContract:
    """Pick a predicate for a proposal.

    Path evidence gets ``git_paths_unchanged``; a proposal that names only URLs gets
    ``url_etag``. ``since_commit``/``etag`` are left empty here and filled in by
    ``engine.anchor`` against the live world, so a contract never carries a value nobody
    observed.
    """
    if evidence:
        return ValidityContract(type="git_paths_unchanged", params={"paths": evidence})
    if proposal.urls:
        return ValidityContract(type="url_etag", params={"url": proposal.urls[0]})
    return ValidityContract(type="file_exists", params={"paths": []})


def memory_for(proposal: Proposal, root: Path, source_file: str) -> Memory:
    """Build an unanchored, ``proposed`` memory from a scan proposal."""
    evidence = normalise_evidence(proposal.evidence, root)
    return Memory(
        id=new_id(),
        claim=proposal.claim,
        valid_while=contract_for(proposal, evidence),
        evidence=evidence,
        source=Source(kind="scan", ref=f"{source_file}:{proposal.line}"),
    )
