"""Pinned-dependency predicate over real lockfiles.

Lockfiles only. ``pyproject.toml`` and ``package.json`` declare *ranges*; a range that still
matches tells you nothing about which version is installed, and pretending otherwise would be
the kind of quietly-wrong answer this whole project exists to avoid.

Supported: ``uv.lock``, ``poetry.lock``, ``package-lock.json``, ``requirements.txt``.
Adding another format is a deliberately small, well-marked ``good-first-issue``.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from ..models import Memory, ValidityContract
from ..pathsafe import resolve_target
from .base import EvalContext, Predicate, PredicateResult, failed, passed, register, unknown

if sys.version_info >= (3, 11):  # pragma: no cover -- exercised by the CI matrix, not locally
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

#: Checked in this order when the contract does not name a manifest.
LOCKFILES: tuple[str, ...] = ("uv.lock", "poetry.lock", "package-lock.json", "requirements.txt")

_REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([^\s;#]+)")


def normalise_name(name: str) -> str:
    """PEP 503 normalisation, applied to npm names too (harmlessly, they are already lower)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _from_toml_packages(data: dict[str, Any], package: str) -> str | None:
    """``uv.lock`` and ``poetry.lock`` share an ``[[package]] name/version`` layout."""
    entries = data.get("package")
    if not isinstance(entries, list):
        return None
    wanted = normalise_name(package)
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if isinstance(name, str) and normalise_name(name) == wanted:
            version = entry.get("version")
            return str(version) if version is not None else None
    return None


def _from_package_lock(data: dict[str, Any], package: str) -> str | None:
    """npm lockfile v2/v3 (``packages``) with a fallback to v1 (``dependencies``)."""
    packages = data.get("packages")
    if isinstance(packages, dict):
        for key, entry in packages.items():
            if not isinstance(entry, dict) or not isinstance(key, str):
                continue
            if key == f"node_modules/{package}" or key.endswith(f"/node_modules/{package}"):
                version = entry.get("version")
                if version is not None:
                    return str(version)
    legacy = data.get("dependencies")
    if isinstance(legacy, dict):
        entry = legacy.get(package)
        if isinstance(entry, dict) and entry.get("version") is not None:
            return str(entry["version"])
    return None


def _from_requirements(text: str, package: str) -> str | None:
    wanted = normalise_name(package)
    for line in text.splitlines():
        match = _REQUIREMENT.match(line)
        if match and normalise_name(match.group(1)) == wanted:
            return match.group(2).strip()
    return None


def read_version(path: Path, package: str) -> tuple[str | None, str | None]:
    """Return ``(version, error)``. ``error`` set means the file could not be parsed at all."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, f"could not read {path.name}: {exc}"

    name = path.name
    try:
        if name.endswith(".lock"):
            return _from_toml_packages(tomllib.loads(raw.decode("utf-8")), package), None
        if name.endswith(".json"):
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                return None, f"{name} is not a JSON object"
            return _from_package_lock(parsed, package), None
        return _from_requirements(raw.decode("utf-8"), package), None
    except (tomllib.TOMLDecodeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, f"{name} is malformed: {exc}"


class DependencyVersion(Predicate):
    """Valid while ``package`` is pinned to ``version`` in a lockfile."""

    type = "dependency_version"
    summary = "A package is still pinned to the recorded version in a lockfile"
    required = ("package", "version")

    def _manifest(self, memory: Memory, ctx: EvalContext) -> tuple[Path | None, str | None]:
        declared = memory.valid_while.get("manifest")
        confine = memory.origin == "imported"
        if isinstance(declared, str) and declared:
            path, refusal = resolve_target(ctx.repo_root, declared, confine=confine)
            if path is None:
                return None, refusal
            if not path.is_file():
                return None, f"manifest {declared} does not exist"
            return path, None
        for candidate in LOCKFILES:
            path = ctx.repo_root / candidate
            if path.is_file():
                return path, None
        return None, (
            f"no supported lockfile found in {ctx.repo_root} (looked for {', '.join(LOCKFILES)})"
        )

    def evaluate(self, memory: Memory, ctx: EvalContext) -> PredicateResult:
        contract = memory.valid_while
        package = contract.get("package")
        expected = contract.get("version")
        if not isinstance(package, str) or not package:
            return unknown("contract has no package name")
        if not isinstance(expected, str) or not expected:
            return unknown("contract has no version to compare against")

        manifest, refusal = self._manifest(memory, ctx)
        if manifest is None:
            return unknown(refusal or "no manifest available")

        actual, error = read_version(manifest, package)
        detail: dict[str, Any] = {
            "package": package,
            "expected_version": expected,
            "manifest": manifest.name,
            "actual_version": actual,
        }
        if error is not None:
            return unknown(f"could not read a version out of {manifest.name}: {error}", **detail)
        if actual is None:
            return failed(f"{package} is no longer present in {manifest.name}", **detail)
        if actual == expected:
            return passed(f"{package} is still {expected} in {manifest.name}", **detail)
        return failed(f"{package} is {actual} in {manifest.name}, was {expected}", **detail)

    def anchor(self, memory: Memory, ctx: EvalContext) -> ValidityContract | None:
        package = memory.valid_while.get("package")
        if not isinstance(package, str) or not package:
            return None
        manifest, _ = self._manifest(memory, ctx)
        if manifest is None:
            return None
        actual, error = read_version(manifest, package)
        if error is not None or actual is None:
            return None
        return memory.valid_while.with_params(package=package, version=actual)


register(DependencyVersion())
