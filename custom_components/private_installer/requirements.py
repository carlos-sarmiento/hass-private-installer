"""Offline Python requirements for managed integrations.

Home Assistant installs an integration's ``manifest.json`` requirements into
the container's own site-packages, which a container recreation discards. A
direct-URL requirement is also never treated as installed, so Home Assistant
downloads it again on every start. Both make a managed integration depend on
the network at startup.

For each managed integration whose requirements the running Home Assistant
image does not already satisfy, Private Installer keeps a per-package wheel
cache and an installed site directory under
``.storage/private_installer/requirements/<package-id>/``. Those directories
are appended to ``sys.path`` before dependent integrations load, so image
packages always take precedence. URL requirements in the installed manifest are
rewritten to the exact ``name==version`` that was built, which Home Assistant
recognizes as installed without contacting any server.

Everything in this module is blocking filesystem or subprocess work and must
run in an executor.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from .const import DOMAIN
from .exceptions import RequirementsError

LOGGER = logging.getLogger(__name__)

LOCK_FILENAME = "lock.json"
LOCK_VERSION = 1
WHEELS_DIRECTORY = "wheels"
SITE_DIRECTORY = "site"
BUILD_TIMEOUT_SECONDS = 600
OFFLINE_TIMEOUT_SECONDS = 120

Runner = Callable[[Sequence[str]], None]

# Entries present before Private Installer appends anything. Checks for whether
# the image already satisfies a requirement must ignore our own directories.
_BASE_SYS_PATH: tuple[str, ...] = tuple(sys.path)


def python_tag() -> str:
    """Return the interpreter tag that installed site directories are bound to."""
    return f"cp{sys.version_info.major}{sys.version_info.minor}"


MAX_ERROR_DETAIL_LENGTH = 300
_URL_USERINFO = re.compile(r"(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*://)[^/\s@]+@")
_SECRET_QUERY = re.compile(
    r"(?P<name>[?&;][^=&\s]*(?:token|key|secret|password|passwd|auth|sig|signature|credential)"
    r"[^=&\s]*=)[^&\s]+",
    re.IGNORECASE,
)
_TOKEN_LITERAL = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,})"
)


def sanitize_tool_output(text: str) -> str:
    """Redact URL credentials and token-like values from package tool output."""
    text = _URL_USERINFO.sub(r"\g<scheme>***@", text)
    text = _SECRET_QUERY.sub(r"\g<name>***", text)
    return _TOKEN_LITERAL.sub("***", text)


def run_command(args: Sequence[str]) -> None:
    """Run a package tool and raise with its trimmed stderr on failure."""
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            list(args),
            capture_output=True,
            check=False,
            close_fds=False,
            timeout=BUILD_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        raise RequirementsError(f"{args[2] if len(args) > 2 else args[0]} failed: {err}") from err
    if completed.returncode != 0:
        detail = [
            line
            for line in sanitize_tool_output(
                completed.stderr.decode("utf-8", "replace")
            ).strip().splitlines()
            if line.strip()
        ]
        if detail:
            LOGGER.warning(
                "%s exited with status %s:\n%s",
                args[2] if len(args) > 2 else args[0],
                completed.returncode,
                "\n".join(detail[-20:]),
            )
        message = detail[-1].strip() if detail else f"exit status {completed.returncode}"
        if len(message) > MAX_ERROR_DETAIL_LENGTH:
            message = f"{message[: MAX_ERROR_DETAIL_LENGTH - 3]}..."
        raise RequirementsError(f"Requirement installation failed: {message}")


@dataclass(slots=True, frozen=True)
class RequirementsLock:
    """The materialized requirements of one installed integration."""

    key: str
    original: tuple[str, ...]
    pinned: tuple[str, ...]
    materialized: tuple[str, ...]
    created_at: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RequirementsLock:
        """Load a lock written by ``to_dict``."""
        if data.get("version") != LOCK_VERSION:
            raise ValueError("unsupported lock version")
        return cls(
            key=str(data["key"]),
            original=tuple(str(item) for item in data["original"]),
            pinned=tuple(str(item) for item in data["pinned"]),
            materialized=tuple(str(item) for item in data["materialized"]),
            created_at=str(data["created_at"]),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize for storage."""
        return {
            "version": LOCK_VERSION,
            "key": self.key,
            "original": list(self.original),
            "pinned": list(self.pinned),
            "materialized": list(self.materialized),
            "created_at": self.created_at,
        }


def requirements_key(requirements: Iterable[str]) -> str:
    """Return a stable identifier for one requirement list."""
    digest = hashlib.sha256("\n".join(sorted(requirements)).encode("utf-8"))
    return digest.hexdigest()[:16]


def parse_requirement(requirement: str) -> Requirement:
    """Parse a manifest requirement or raise a public error."""
    try:
        return Requirement(requirement)
    except InvalidRequirement as err:
        raise RequirementsError(f"Invalid requirement {requirement!r}") from err


def _core_distributions() -> frozenset[str]:
    """Return Home Assistant core and everything it depends on.

    Only these ship with the image. Other packages in system site-packages may
    have been installed by Home Assistant at runtime, and a container
    recreation discards them.
    """
    seen: set[str] = set()
    pending = ["homeassistant"]
    while pending:
        name = canonicalize_name(pending.pop())
        if name in seen:
            continue
        try:
            distribution = next(
                iter(importlib.metadata.distributions(name=name, path=list(_BASE_SYS_PATH)))
            )
        except StopIteration:
            continue
        seen.add(name)
        for raw in distribution.requires or []:
            try:
                dependency = Requirement(raw)
            except InvalidRequirement:
                continue
            if dependency.marker is None or dependency.marker.evaluate({"extra": ""}):
                pending.append(dependency.name)
    return frozenset(seen)


def image_satisfies(requirement: str) -> bool:
    """Return whether the Home Assistant image itself satisfies a requirement.

    Direct-URL requirements are never satisfied: Home Assistant cannot verify
    them and reinstalls them on every start. Index requirements count only when
    Home Assistant core depends on the package and the installed version fits.
    """
    parsed = parse_requirement(requirement)
    if parsed.url:
        return False
    name = canonicalize_name(parsed.name)
    if name not in _core_distributions():
        return False
    for distribution in importlib.metadata.distributions(name=name, path=list(_BASE_SYS_PATH)):
        installed = distribution.version
        if installed and parsed.specifier.contains(installed, prereleases=True):
            return True
    return False


def needs_materialization(requirements: Iterable[str]) -> tuple[str, ...]:
    """Return the requirements that must be kept outside the image."""
    return tuple(item for item in requirements if not image_satisfies(item))


def package_directory(root: Path, package_id: str) -> Path:
    """Return one package's requirements directory."""
    return root / package_id


def read_lock(root: Path, package_id: str) -> RequirementsLock | None:
    """Return the committed lock, or ``None`` when absent or unreadable."""
    path = package_directory(root, package_id) / LOCK_FILENAME
    try:
        return RequirementsLock.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as err:
        LOGGER.warning("Ignoring unreadable requirements lock %s: %s", path, err)
        return None


def write_lock(root: Path, package_id: str, lock: RequirementsLock | None) -> None:
    """Atomically replace or remove the committed lock."""
    directory = package_directory(root, package_id)
    path = directory / LOCK_FILENAME
    if lock is None:
        path.unlink(missing_ok=True)
        return
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / f".{LOCK_FILENAME}.{uuid.uuid4().hex}"
    temporary.write_text(json.dumps(lock.to_dict(), indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def site_directory(root: Path, package_id: str, key: str) -> Path:
    """Return the interpreter-specific installed directory for one lock key."""
    return package_directory(root, package_id) / key / SITE_DIRECTORY / python_tag()


def _wheel_directory(root: Path, package_id: str, key: str) -> Path:
    return package_directory(root, package_id) / key / WHEELS_DIRECTORY


def _constraints_file() -> Path | None:
    try:
        import homeassistant
    except ImportError:
        return None
    path = Path(homeassistant.__file__).parent / "package_constraints.txt"
    return path if path.is_file() else None


def _constraint_args() -> list[str]:
    constraints = _constraints_file()
    return ["--constraint", str(constraints)] if constraints else []


def _install_site(
    wheels: Path, target: Path, pinned: Sequence[str], runner: Runner
) -> None:
    """Install pinned requirements from a wheel directory without any index."""
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}")
    try:
        runner(
            [
                sys.executable,
                "-m",
                "uv",
                "pip",
                "install",
                "--quiet",
                "--offline",
                "--no-index",
                "--find-links",
                str(wheels),
                "--target",
                str(temporary),
                "--python",
                sys.executable,
                *pinned,
            ]
        )
        if target.exists():
            shutil.rmtree(target)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)


def _pinned_requirements(
    requirements: Sequence[str], wheels: Path
) -> tuple[str, ...]:
    """Replace direct-URL requirements with the exact version that was built."""
    built: dict[str, str] = {}
    for wheel in wheels.glob("*.whl"):
        name, version = wheel.name.split("-")[:2]
        built[canonicalize_name(name)] = version
    pinned: list[str] = []
    for requirement in requirements:
        parsed = parse_requirement(requirement)
        if not parsed.url:
            pinned.append(requirement)
            continue
        version = built.get(canonicalize_name(parsed.name))
        if version is None:
            raise RequirementsError(f"No wheel was built for {parsed.name}")
        extras = f"[{','.join(sorted(parsed.extras))}]" if parsed.extras else ""
        pinned.append(f"{parsed.name}{extras}=={version}")
    return tuple(pinned)


def materialize(
    root: Path,
    package_id: str,
    requirements: Sequence[str],
    created_at: str,
    runner: Runner = run_command,
) -> RequirementsLock | None:
    """Build wheels and an installed site directory for missing requirements.

    Returns ``None`` when the image satisfies every requirement. Reuses the
    committed lock when it already covers the same requirement list. Does not
    commit the lock; the caller does so after the integration files commit.
    """
    original = tuple(requirements)
    missing = needs_materialization(original)
    if not missing:
        return None
    key = requirements_key(original)
    current = read_lock(root, package_id)
    if current and current.key == key:
        ensure_site(root, package_id, current, runner)
        return current

    wheels = _wheel_directory(root, package_id, key)
    temporary = wheels.with_name(f".{wheels.name}.{uuid.uuid4().hex}")
    temporary.mkdir(parents=True)
    try:
        runner(
            [
                sys.executable,
                "-m",
                "pip",
                "wheel",
                "--quiet",
                "--disable-pip-version-check",
                "--no-input",
                "--wheel-dir",
                str(temporary),
                *_constraint_args(),
                *missing,
            ]
        )
        if wheels.exists():
            shutil.rmtree(wheels)
        os.replace(temporary, wheels)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)

    pinned_missing = _pinned_requirements(missing, wheels)
    target = site_directory(root, package_id, key)
    target.parent.mkdir(parents=True, exist_ok=True)
    _install_site(wheels, target, pinned_missing, runner)
    replacements = dict(zip(missing, pinned_missing, strict=True))
    return RequirementsLock(
        key=key,
        original=original,
        pinned=tuple(replacements.get(item, item) for item in original),
        materialized=pinned_missing,
        created_at=created_at,
    )


def ensure_site(
    root: Path, package_id: str, lock: RequirementsLock, runner: Runner = run_command
) -> Path:
    """Return the lock's site directory, rebuilding it offline if missing.

    A missing directory means the interpreter changed since the wheels were
    built. Pure-Python wheels reinstall without network access.
    """
    target = site_directory(root, package_id, lock.key)
    if target.is_dir():
        return target
    wheels = _wheel_directory(root, package_id, lock.key)
    if not wheels.is_dir():
        raise RequirementsError(f"Wheel cache for {package_id} is missing")
    target.parent.mkdir(parents=True, exist_ok=True)
    _install_site(wheels, target, lock.materialized, runner)
    return target


def prune(root: Path, package_id: str, keep: str | None) -> None:
    """Delete every lock key directory except ``keep``; remove all when None."""
    directory = package_directory(root, package_id)
    if not directory.is_dir():
        return
    if keep is None:
        shutil.rmtree(directory, ignore_errors=True)
        return
    for child in directory.iterdir():
        if child.is_dir() and child.name != keep:
            shutil.rmtree(child, ignore_errors=True)
    tag = python_tag()
    sites = directory / keep / SITE_DIRECTORY
    if sites.is_dir():
        for child in sites.iterdir():
            if child.name != tag:
                shutil.rmtree(child, ignore_errors=True)


@dataclass(slots=True)
class Activation:
    """Result of putting offline requirements on the import path."""

    activated: list[Path]
    # Domains whose offline requirements are unusable, mapped to the original
    # manifest requirements Home Assistant must fall back to.
    fallback: dict[str, list[str]]


def activate(root: Path, components: Path, runner: Runner = run_command) -> Activation:
    """Append offline site directories of rewritten manifests to ``sys.path``.

    Runs before dependent integrations process their requirements. A manifest
    whose lock is missing, stale, or cannot be rebuilt offline gets its
    original requirements back, so Home Assistant installs them from their
    declared source and never resolves a former direct-URL name on an index.
    """
    result = Activation([], {})
    if not components.is_dir():
        return result
    for manifest_path in sorted(components.glob("*/manifest.json")):
        try:
            content = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        marker = content.get(DOMAIN)
        if not isinstance(marker, dict) or not isinstance(marker.get("package_id"), str):
            continue
        domain = str(content.get("domain"))
        original = [str(item) for item in marker.get("original_requirements", [])]
        package_id = marker["package_id"]
        lock = read_lock(root, package_id)
        try:
            if lock is None or lock.key != requirements_key(original):
                raise RequirementsError("lock is missing or does not match the manifest")
            site = ensure_site(root, package_id, lock, runner)
        except (RequirementsError, OSError) as err:
            LOGGER.error(
                "Offline requirements for %s are unavailable (%s); "
                "falling back to its declared requirements",
                domain,
                err,
            )
            try:
                rewrite_manifest(manifest_path, None)
            except OSError as write_err:
                LOGGER.error("Cannot restore %s requirements: %s", domain, write_err)
            result.fallback[domain] = original
            continue
        path = str(site)
        if path not in sys.path:
            sys.path.append(path)
        result.activated.append(site)
    if result.activated:
        importlib.invalidate_caches()
    return result


def rewrite_manifest(
    path: Path, lock: RequirementsLock | None, package_id: str | None = None
) -> bool:
    """Point an installed manifest at its offline requirements, or restore it.

    With a lock, replaces locked requirements with their pinned form, makes the
    integration depend on Private Installer so its site directories are on
    ``sys.path`` first, and records the original requirements under a
    ``private_installer`` key. Without a lock, restores the recorded original
    requirements and dependencies. Returns whether the file changed.
    """
    content = json.loads(path.read_text(encoding="utf-8"))
    before = json.dumps(content, sort_keys=True)
    marker = content.get(DOMAIN) if isinstance(content.get(DOMAIN), dict) else None
    if lock is not None and content.get("domain") != DOMAIN:
        if package_id is None and marker is not None:
            package_id = marker.get("package_id")
        if package_id is None:
            raise RequirementsError("A package id is required to rewrite a manifest")
        dependencies = content.get("dependencies")
        if not isinstance(dependencies, list):
            dependencies = []
        added = bool(marker["added_dependency"]) if marker else DOMAIN not in dependencies
        content[DOMAIN] = {
            "package_id": package_id,
            "original_requirements": list(lock.original),
            "added_dependency": added,
        }
        content["requirements"] = list(lock.pinned)
        if DOMAIN not in dependencies:
            content["dependencies"] = [*dependencies, DOMAIN]
    elif lock is None and marker is not None:
        content["requirements"] = list(marker.get("original_requirements", []))
        if marker.get("added_dependency") and isinstance(content.get("dependencies"), list):
            content["dependencies"] = [d for d in content["dependencies"] if d != DOMAIN]
        content.pop(DOMAIN)
    if json.dumps(content, sort_keys=True) == before:
        return False
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}")
    temporary.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)
    return True


def manifest_requirements(path: Path) -> tuple[str, ...]:
    """Read an integration's declared requirements, before any rewrite."""
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as err:
        raise RequirementsError(f"Cannot read {path.name}") from err
    marker = content.get(DOMAIN)
    if isinstance(marker, dict) and "original_requirements" in marker:
        requirements = marker["original_requirements"]
    else:
        requirements = content.get("requirements") or []
    if not isinstance(requirements, list) or not all(isinstance(r, str) for r in requirements):
        raise RequirementsError("manifest.json requirements must be a list of strings")
    return tuple(requirements)
