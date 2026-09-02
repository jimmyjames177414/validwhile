"""Claim extraction from agent instruction files. Proposes; never decides."""

from __future__ import annotations

from .bind import contract_for, memory_for, normalise_evidence
from .scan import Proposal, scan_file, scan_text

__all__ = [
    "Proposal",
    "contract_for",
    "memory_for",
    "normalise_evidence",
    "scan_file",
    "scan_text",
]
