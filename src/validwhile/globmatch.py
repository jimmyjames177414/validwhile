"""Path-pattern matching with documented, testable semantics.

We match in Python rather than handing patterns to ``git`` as a pathspec. Reason: git
pathspec magic (``:(glob)``) has subtly different ``**`` rules from gitignore, from
``fnmatch``, and from what a user typing ``src/auth/**`` expects. Owning the matcher means
the behaviour is specified by ``tests/test_globmatch.py`` instead of by a git version.

Rules (all tested):

* ``*``  matches any run of characters except ``/``.
* ``?``  matches exactly one character except ``/``.
* ``**`` matches zero or more whole path segments when it is not the last segment
  (``a/**/b`` matches ``a/b`` and ``a/x/y/b``), and one or more segments when it is
  (``src/auth/**`` matches ``src/auth/x.ts`` but NOT ``src/auth`` itself).
* A pattern containing no wildcard matches that exact path, or anything beneath it if it
  names a directory: ``src/auth`` matches ``src/auth`` and ``src/auth/x.ts``. Typing a bare
  directory and getting nothing would be a nasty silent failure.
* Character classes (``[abc]``) are NOT supported; the brackets are matched literally.
* ``é`` as one character and as ``e`` with an accent behind it are the same. macOS hands out the
  second form and git reports the first.
* Matching is case-sensitive, and separators are normalised to ``/`` first so Windows-style
  input still works.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from functools import lru_cache

_WILDCARD = re.compile(r"[*?]")


def normalise(path: str) -> str:
    """Backslashes to slashes, collapse ``./``, strip leading and trailing separators."""
    text = unicodedata.normalize("NFC", path).replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.strip("/")


def _segment_regex(segment: str) -> str:
    out: list[str] = []
    for char in segment:
        if char == "*":
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(char))
    return "".join(out)


@lru_cache(maxsize=512)
def _compile(pattern: str) -> re.Pattern[str]:
    parts = normalise(pattern).split("/")
    tokens: list[str] = []
    last_index = len(parts) - 1
    for index, part in enumerate(parts):
        if part == "**":
            if index == last_index:
                tokens.append(r"[^/]+(?:/[^/]+)*")
            else:
                # Consume the following separator too, so `a/**/b` also matches `a/b`.
                tokens.append(r"(?:[^/]+/)*")
                continue
        else:
            tokens.append(_segment_regex(part))
        if index != last_index:
            tokens.append("/")
    return re.compile("^" + "".join(tokens) + "$")


def matches(pattern: str, path: str) -> bool:
    """True if ``path`` is covered by ``pattern``. See the module docstring for the rules."""
    clean_pattern = normalise(pattern)
    clean_path = normalise(path)
    if not clean_pattern:
        return False
    if not _WILDCARD.search(clean_pattern):
        return clean_path == clean_pattern or clean_path.startswith(clean_pattern + "/")
    return bool(_compile(clean_pattern).match(clean_path))


def matching(patterns: Iterable[str], paths: Iterable[str]) -> list[str]:
    """Every path in ``paths`` covered by at least one pattern, order preserved, de-duplicated."""
    pattern_list = list(patterns)
    seen: set[str] = set()
    hits: list[str] = []
    for path in paths:
        if path in seen:
            continue
        if any(matches(pattern, path) for pattern in pattern_list):
            seen.add(path)
            hits.append(path)
    return hits
