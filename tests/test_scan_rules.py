"""Claim extraction from an instruction file.

The fixture below is an invented project. The tests pin what the heuristic finds AND what it
misses, because the misses are the honest part: ``scan-rules`` proposes, a human confirms, and
a test suite that only showed the wins would misrepresent how good it is.
"""

from __future__ import annotations

from pathlib import Path

from helpers import write
from validwhile.rules import memory_for, normalise_evidence, scan_text
from validwhile.rules.scan import looks_like_path, strip_markdown

SAMPLE = """\
# CLAUDE.md

Larkspur is a note-taking API.

## Authentication

Authentication uses JWT bearer tokens, verified in `src/auth/middleware.ts`.
Session cookies are **not** used anywhere.

## Storage

- Notes are stored in `var/larkspur.db`.
- The migration runner lives at `scripts/migrate.py` and is idempotent.

## Pricing

The public pricing page at https://example.invalid/pricing lists three tiers.

## Examples

```python
# this block should be ignored entirely
import src/fake/path.py
print("nothing here is a claim")
```

Short line.
"""


def test_finds_claims_that_reference_a_path() -> None:
    proposals = scan_text(SAMPLE)
    claims = [proposal.claim for proposal in proposals]
    assert any("JWT bearer tokens" in claim for claim in claims)
    assert any("var/larkspur.db" in claim for claim in claims)
    assert any("scripts/migrate.py" in claim for claim in claims)


def test_backticks_and_emphasis_are_stripped_from_the_stored_claim() -> None:
    proposals = scan_text(SAMPLE)
    auth = next(p for p in proposals if "JWT" in p.claim)
    assert "`" not in auth.claim
    assert auth.claim.endswith("verified in src/auth/middleware.ts.")
    assert auth.evidence == ["src/auth/middleware.ts"]


def test_code_blocks_are_skipped_entirely() -> None:
    """A path inside a fence is an example, not an assertion about this repo."""
    claims = " ".join(p.claim for p in scan_text(SAMPLE))
    assert "src/fake/path.py" not in claims


def test_headings_are_not_claims() -> None:
    assert not any(p.claim in {"Authentication", "Storage", "Pricing"} for p in scan_text(SAMPLE))


def test_urls_are_captured_for_a_conditional_get() -> None:
    pricing = next(p for p in scan_text(SAMPLE) if "pricing page" in p.claim)
    assert pricing.urls == ["https://example.invalid/pricing"]
    assert pricing.evidence == []


def test_line_numbers_point_back_at_the_source() -> None:
    auth = next(p for p in scan_text(SAMPLE) if "JWT" in p.claim)
    assert SAMPLE.splitlines()[auth.line - 1].startswith("Authentication uses JWT")


def test_headings_are_carried_as_context() -> None:
    auth = next(p for p in scan_text(SAMPLE) if "JWT" in p.claim)
    assert auth.heading == "Authentication"


def test_a_sentence_with_no_path_and_no_url_is_not_a_claim() -> None:
    """Honest limitation: "Session cookies are not used" IS a claim, and we cannot bind it."""
    claims = [p.claim for p in scan_text(SAMPLE)]
    assert not any("Session cookies" in claim for claim in claims)


def test_bullets_lose_their_marker() -> None:
    (proposal,) = scan_text("- Notes live in `var/db.sqlite` for now.\n")
    assert proposal.claim.startswith("Notes live in")


def test_very_short_fragments_are_ignored() -> None:
    assert scan_text("See `a.py`\n") == []


def test_scanning_an_empty_file_yields_nothing() -> None:
    assert scan_text("") == []


def test_sentences_are_split_so_one_line_can_yield_two_claims() -> None:
    text = "Auth lives in `src/auth/`. Storage lives in `src/store/`.\n"
    proposals = scan_text(text)
    assert len(proposals) == 2
    assert proposals[0].evidence == ["src/auth/"]
    assert proposals[1].evidence == ["src/store/"]


# -- binding ------------------------------------------------------------------------------


def test_a_directory_becomes_a_recursive_glob(tmp_path: Path) -> None:
    (tmp_path / "src" / "auth").mkdir(parents=True)
    assert normalise_evidence(["src/auth"], tmp_path) == ["src/auth/**"]


def test_a_file_is_left_alone(tmp_path: Path) -> None:
    write(tmp_path, "src/auth/middleware.ts", "x")
    assert normalise_evidence(["src/auth/middleware.ts"], tmp_path) == ["src/auth/middleware.ts"]


def test_an_existing_glob_is_left_alone(tmp_path: Path) -> None:
    (tmp_path / "src" / "auth").mkdir(parents=True)
    assert normalise_evidence(["src/auth/**"], tmp_path) == ["src/auth/**"]


def test_a_path_that_does_not_exist_is_kept_verbatim(tmp_path: Path) -> None:
    """A path in an instruction file that does not exist is itself worth surfacing."""
    assert normalise_evidence(["src/ghost.ts"], tmp_path) == ["src/ghost.ts"]


def test_evidence_is_deduplicated_in_order(tmp_path: Path) -> None:
    assert normalise_evidence(["a.ts", "b.ts", "a.ts"], tmp_path) == ["a.ts", "b.ts"]


def test_path_evidence_binds_to_the_git_predicate(tmp_path: Path) -> None:
    (proposal,) = scan_text("Auth is in `src/auth/middleware.ts`, always.\n")
    memory = memory_for(proposal, tmp_path, "CLAUDE.md")
    assert memory.valid_while.type == "git_paths_unchanged"
    assert memory.source.kind == "scan"
    assert memory.source.ref == "CLAUDE.md:1"
    # No anchor yet: the contract must not carry a value nobody observed.
    assert memory.valid_while.get("since_commit") is None


def test_url_only_evidence_binds_to_the_etag_predicate(tmp_path: Path) -> None:
    (proposal,) = scan_text("Our pricing page at https://example.invalid/pricing has 3 tiers.\n")
    memory = memory_for(proposal, tmp_path, "CLAUDE.md")
    assert memory.valid_while.type == "url_etag"
    assert memory.valid_while.get("url") == "https://example.invalid/pricing"


# -- small pieces ---------------------------------------------------------------------------


def test_looks_like_path() -> None:
    assert looks_like_path("src/auth/x.ts")
    assert looks_like_path("src/**")
    assert looks_like_path("migrate.py")
    assert not looks_like_path("JWT")
    assert not looks_like_path("some words here")
    assert not looks_like_path("")


def test_strip_markdown_handles_links() -> None:
    assert strip_markdown("See [the docs](https://example.invalid) for **more**.") == (
        "See the docs for more."
    )
