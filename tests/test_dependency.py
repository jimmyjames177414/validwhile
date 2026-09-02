"""Every lockfile format, plus the malformed case.

Real fixture files rather than a mocked parser: a lockfile format changing shape under us is
precisely the failure this predicate would otherwise hide.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from helpers import write
from validwhile.models import Memory
from validwhile.predicates import EvalContext, get
from validwhile.predicates.dependency import normalise_name
from validwhile.states import Verdict

MemoryFactory = Callable[..., Memory]
DEPENDENCY = get("dependency_version")

UV_LOCK = """\
version = 1
requires-python = ">=3.10"

[[package]]
name = "httpx"
version = "0.27.2"

[[package]]
name = "Flask-Login"
version = "0.6.3"
"""

POETRY_LOCK = """\
[[package]]
name = "httpx"
version = "0.27.2"
description = "http client"
optional = false

[metadata]
lock-version = "2.0"
"""

PACKAGE_LOCK_V3 = json.dumps(
    {
        "name": "larkspur",
        "lockfileVersion": 3,
        "packages": {
            "": {"name": "larkspur"},
            "node_modules/left-pad": {"version": "1.3.0"},
            "node_modules/express/node_modules/cookie": {"version": "0.6.0"},
        },
    },
    indent=2,
)

PACKAGE_LOCK_V1 = json.dumps(
    {"name": "larkspur", "lockfileVersion": 1, "dependencies": {"left-pad": {"version": "1.2.0"}}},
    indent=2,
)

REQUIREMENTS = """\
# a comment
httpx==0.27.2
Flask-Login == 0.6.3
requests>=2.0        # a range, deliberately not matched
"""


def evaluate(memory: Memory, root: Path) -> tuple[Verdict, str]:
    from helpers import FIXED_NOW

    result = DEPENDENCY.evaluate(memory, EvalContext(repo_root=root, now=FIXED_NOW))
    return result.verdict, result.reason


@pytest.mark.parametrize(
    ("filename", "content", "package", "version"),
    [
        ("uv.lock", UV_LOCK, "httpx", "0.27.2"),
        ("poetry.lock", POETRY_LOCK, "httpx", "0.27.2"),
        ("package-lock.json", PACKAGE_LOCK_V3, "left-pad", "1.3.0"),
        ("package-lock.json", PACKAGE_LOCK_V1, "left-pad", "1.2.0"),
        ("requirements.txt", REQUIREMENTS, "httpx", "0.27.2"),
    ],
)
def test_matching_pin_passes(
    tmp_path: Path,
    make_memory: MemoryFactory,
    filename: str,
    content: str,
    package: str,
    version: str,
) -> None:
    write(tmp_path, filename, content)
    memory = make_memory("dependency_version", package=package, version=version)
    verdict, _ = evaluate(memory, tmp_path)
    assert verdict is Verdict.PASS


def test_bumped_version_fails(tmp_path: Path, make_memory: MemoryFactory) -> None:
    write(tmp_path, "uv.lock", UV_LOCK)
    memory = make_memory("dependency_version", package="httpx", version="0.26.0")
    verdict, reason = evaluate(memory, tmp_path)
    assert verdict is Verdict.FAIL
    assert "0.27.2" in reason and "0.26.0" in reason


def test_removed_package_fails(tmp_path: Path, make_memory: MemoryFactory) -> None:
    write(tmp_path, "uv.lock", UV_LOCK)
    memory = make_memory("dependency_version", package="requests", version="2.32.0")
    verdict, reason = evaluate(memory, tmp_path)
    assert verdict is Verdict.FAIL
    assert "no longer present" in reason


def test_pep503_name_normalisation(tmp_path: Path, make_memory: MemoryFactory) -> None:
    """`Flask-Login`, `flask_login` and `flask.login` are the same distribution."""
    write(tmp_path, "uv.lock", UV_LOCK)
    memory = make_memory("dependency_version", package="flask_login", version="0.6.3")
    assert evaluate(memory, tmp_path)[0] is Verdict.PASS


def test_nested_npm_dependency_is_found(tmp_path: Path, make_memory: MemoryFactory) -> None:
    write(tmp_path, "package-lock.json", PACKAGE_LOCK_V3)
    memory = make_memory("dependency_version", package="cookie", version="0.6.0")
    assert evaluate(memory, tmp_path)[0] is Verdict.PASS


def test_a_range_is_not_treated_as_a_pin(tmp_path: Path, make_memory: MemoryFactory) -> None:
    """`requests>=2.0` pins nothing, so we must not pretend to have read a version from it."""
    write(tmp_path, "requirements.txt", REQUIREMENTS)
    memory = make_memory("dependency_version", package="requests", version="2.32.0")
    verdict, reason = evaluate(memory, tmp_path)
    assert verdict is Verdict.FAIL
    assert "no longer present" in reason


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("uv.lock", "[[package\nname = broken"),
        ("poetry.lock", "not = = toml"),
        ("package-lock.json", "{not json"),
        ("package-lock.json", "[1, 2, 3]"),
    ],
)
def test_malformed_manifest_is_unknown(
    tmp_path: Path, make_memory: MemoryFactory, filename: str, content: str
) -> None:
    write(tmp_path, filename, content)
    memory = make_memory("dependency_version", package="httpx", version="0.27.2")
    assert evaluate(memory, tmp_path)[0] is Verdict.UNKNOWN


def test_explicit_manifest_beats_autodetection(tmp_path: Path, make_memory: MemoryFactory) -> None:
    write(tmp_path, "uv.lock", UV_LOCK)
    write(tmp_path, "frontend/package-lock.json", PACKAGE_LOCK_V3)
    memory = make_memory(
        "dependency_version",
        package="left-pad",
        version="1.3.0",
        manifest="frontend/package-lock.json",
    )
    assert evaluate(memory, tmp_path)[0] is Verdict.PASS


def test_missing_declared_manifest_is_unknown(tmp_path: Path, make_memory: MemoryFactory) -> None:
    memory = make_memory(
        "dependency_version", package="httpx", version="1.0.0", manifest="nope/uv.lock"
    )
    verdict, reason = evaluate(memory, tmp_path)
    assert verdict is Verdict.UNKNOWN
    assert "does not exist" in reason


def test_anchor_reads_the_current_version(tmp_path: Path, make_memory: MemoryFactory) -> None:
    from helpers import FIXED_NOW

    write(tmp_path, "uv.lock", UV_LOCK)
    memory = make_memory("dependency_version", package="httpx", version="0.0.0")
    contract = DEPENDENCY.anchor(memory, EvalContext(repo_root=tmp_path, now=FIXED_NOW))
    assert contract is not None
    assert contract.get("version") == "0.27.2"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Flask-Login", "flask-login"), ("flask_login", "flask-login"), ("A.B_c", "a-b-c")],
)
def test_normalise_name(raw: str, expected: str) -> None:
    assert normalise_name(raw) == expected
