"""Path-pattern semantics, pinned.

This matcher decides whether a change counts, so its rules need to be specified by tests
rather than by whichever glob implementation was nearest to hand.
"""

from __future__ import annotations

import pytest

from validwhile.globmatch import matches, matching, normalise


@pytest.mark.parametrize(
    ("pattern", "path"),
    [
        # trailing ** means "anything beneath"
        ("src/auth/**", "src/auth/middleware.ts"),
        ("src/auth/**", "src/auth/deep/nested/file.ts"),
        # leading ** means "at any depth"
        ("**/*.py", "main.py"),
        ("**/*.py", "a/b/c/main.py"),
        # ** in the middle matches zero or more segments
        ("a/**/b", "a/b"),
        ("a/**/b", "a/x/b"),
        ("a/**/b", "a/x/y/z/b"),
        # single star stays inside one segment
        ("src/*.ts", "src/index.ts"),
        ("src/**/*.ts", "src/a/b/index.ts"),
        ("?rc/main.py", "src/main.py"),
        # bare paths: exact file, or anything under a directory
        ("src/auth", "src/auth"),
        ("src/auth", "src/auth/middleware.ts"),
        ("src/auth", "src/auth/deep/file.ts"),
        # a lone ** matches everything with at least one segment
        ("**", "anything.txt"),
        ("**", "a/b/c.txt"),
        # separators are normalised
        ("src\\auth\\**", "src/auth/x.ts"),
        ("./src/auth/**", "src/auth/x.ts"),
    ],
)
def test_matches(pattern: str, path: str) -> None:
    assert matches(pattern, path)


@pytest.mark.parametrize(
    ("pattern", "path"),
    [
        # `dir/**` covers what is inside, not the directory entry itself
        ("src/auth/**", "src/auth"),
        # a single star does not cross a separator
        ("src/*.ts", "src/nested/index.ts"),
        ("src/*", "src/a/b"),
        # near misses
        ("src/auth/**", "src/authz/middleware.ts"),
        ("src/auth", "src/authorization/x.ts"),
        ("**/*.py", "main.pyc"),
        ("a/**/b", "a/x/bb"),
        # an empty pattern matches nothing rather than everything
        ("", "anything"),
        ("/", "anything"),
    ],
)
def test_does_not_match(pattern: str, path: str) -> None:
    assert not matches(pattern, path)


def test_matching_preserves_order_and_deduplicates() -> None:
    paths = ["src/a.ts", "docs/x.md", "src/a.ts", "src/b.ts"]
    assert matching(["src/**"], paths) == ["src/a.ts", "src/b.ts"]


def test_matching_accepts_any_of_several_patterns() -> None:
    paths = ["src/a.ts", "docs/x.md", "infra/main.tf"]
    assert matching(["src/**", "infra/**"], paths) == ["src/a.ts", "infra/main.tf"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("src\\auth", "src/auth"),
        ("./src/auth/", "src/auth"),
        ("/src/auth/", "src/auth"),
        ("././a", "a"),
    ],
)
def test_normalise(raw: str, expected: str) -> None:
    assert normalise(raw) == expected


def test_character_classes_are_literal_not_ranges() -> None:
    """Documented limitation: `[abc]` is three characters, not a class."""
    assert matches("src/[abc].ts", "src/[abc].ts")
    assert not matches("src/[abc].ts", "src/a.ts")


def test_matching_is_case_sensitive() -> None:
    assert not matches("src/Auth/**", "src/auth/x.ts")
