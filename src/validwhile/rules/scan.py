"""Extract candidate claims from an agent instruction file. Deterministic, no LLM.

``scan-rules`` **proposes**; a human confirms. That is not modesty, it is the honest limit of a
regex over prose: this can tell that a sentence mentions ``src/auth/**``, and it cannot tell
whether the sentence is *about* ``src/auth/**``. A claim bound to the wrong evidence is worse
than no claim, because it produces confident silence.

The heuristic, in full, so nobody has to guess what it does:

* Fenced code blocks are skipped entirely.
* Headings are skipped -- a heading is a label, not an assertion.
* Every remaining line is split into sentences; a sentence is a candidate only if it names at
  least one path-like token.
* Path-like means: a backticked span containing ``/``, ``*`` or a known source extension, or a
  bare word ending in one of those extensions.
* Markdown decoration (backticks, emphasis, link syntax) is stripped from the claim text.

Everything that heuristic misses is a false negative you will never hear about. That is the
main reason ``scan-rules`` is a starting point rather than a workflow.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

#: File extensions that make a bare word look like a path worth binding to.
_EXTENSIONS_CSV = (
    "ts,tsx,js,jsx,mjs,cjs,py,pyi,go,rs,java,kt,rb,php,cs,c,h,cpp,hpp,swift,scala,"
    "sql,sh,bash,zsh,md,json,yaml,yml,toml,ini,cfg,env,tf,tfvars,proto,graphql"
)
SOURCE_EXTENSIONS: list[str] = _EXTENSIONS_CSV.split(",")

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^\s*#{1,6}\s")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_BACKTICKED = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\[([^\]\n]*)\]\([^)\n]*\)")
_EMPHASIS = re.compile(r"(\*\*|__|\*|_)")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(`\"'])")
_BARE_PATH = re.compile(
    r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:" + "|".join(SOURCE_EXTENSIONS) + r"))(?![\w/])"
)
_URL = re.compile(r"https?://[^\s<>()\[\]`\"']+")

#: Below this, a "sentence" is a fragment, not a claim worth tracking.
MIN_CLAIM_CHARS = 12


@dataclass(frozen=True)
class Proposal:
    """A candidate claim plus the evidence a human should confirm or correct."""

    claim: str
    evidence: list[str]
    line: int
    heading: str | None = None
    urls: list[str] = field(default_factory=list)

    @property
    def ref(self) -> str:
        return f"line {self.line}"

    def to_json(self) -> dict[str, object]:
        return {
            "claim": self.claim,
            "evidence": list(self.evidence),
            "line": self.line,
            "heading": self.heading,
            "urls": list(self.urls),
        }


def looks_like_path(token: str) -> bool:
    """True if a backticked span is plausibly a file path or glob."""
    text = token.strip()
    if not text or " " in text:
        return False
    if "/" in text or "*" in text:
        return True
    suffix = text.rsplit(".", 1)
    return len(suffix) == 2 and suffix[1].lower() in SOURCE_EXTENSIONS


def strip_markdown(text: str) -> str:
    """Remove decoration so the stored claim reads as a plain sentence."""
    without_links = _LINK.sub(r"\1", text)
    without_ticks = _BACKTICKED.sub(r"\1", without_links)
    return _EMPHASIS.sub("", without_ticks).strip()


def _paths_in(text: str) -> list[str]:
    found: list[str] = []
    for match in _BACKTICKED.finditer(text):
        candidate = match.group(1).strip()
        if looks_like_path(candidate):
            found.append(candidate)
    for match in _BARE_PATH.finditer(_BACKTICKED.sub(" ", text)):
        found.append(match.group(1))
    seen: set[str] = set()
    ordered: list[str] = []
    for item in found:
        cleaned = item.rstrip(".,;:")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            ordered.append(cleaned)
    return ordered


def scan_text(text: str) -> list[Proposal]:
    """Run the heuristic over markdown source. Pure function, easy to test."""
    proposals: list[Proposal] = []
    in_fence = False
    heading: str | None = None

    for number, raw_line in enumerate(text.splitlines(), start=1):
        if _FENCE.match(raw_line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if _HEADING.match(raw_line):
            heading = raw_line.lstrip("#").strip() or None
            continue

        line = _BULLET.sub("", raw_line).strip()
        if not line:
            continue

        for sentence in _SENTENCE_SPLIT.split(line):
            candidate = sentence.strip()
            if len(strip_markdown(candidate)) < MIN_CLAIM_CHARS:
                continue
            paths = _paths_in(candidate)
            urls = _URL.findall(candidate)
            if not paths and not urls:
                continue
            proposals.append(
                Proposal(
                    claim=strip_markdown(candidate),
                    evidence=paths,
                    line=number,
                    heading=heading,
                    urls=[url.rstrip(".,;:") for url in urls],
                )
            )
    return proposals


def scan_file(path: Path) -> list[Proposal]:
    """Scan a markdown file. Unreadable input raises ``OSError`` for the caller to report."""
    return scan_text(path.read_text(encoding="utf-8", errors="replace"))
