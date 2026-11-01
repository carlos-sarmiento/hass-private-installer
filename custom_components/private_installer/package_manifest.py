"""HACS manifest and repository layout resolution."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .const import PACKAGE_INTEGRATION, PACKAGE_PLUGIN
from .exceptions import InvalidLayoutError, InvalidManifestError

DOMAIN_PATTERN = re.compile(r"^[a-z0-9_]+$")


@dataclass(slots=True, frozen=True)
class HacsManifest:
    """Installation-relevant HACS manifest fields."""

    name: str | None = None
    content_in_root: bool = False
    zip_release: bool = False
    filename: str | None = None
    hide_default_branch: bool = False
    homeassistant: str | None = None
    persistent_directory: str | None = None

    @classmethod
    def parse(cls, content: bytes | None) -> HacsManifest:
        """Parse hacs.json, allowing it to be absent."""
        if content is None:
            return cls()
        try:
            raw = json.loads(content)
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise InvalidManifestError("hacs.json is not valid JSON") from err
        if not isinstance(raw, dict):
            raise InvalidManifestError("hacs.json must contain an object")
        name = raw.get("name")
        if name is not None and (not isinstance(name, str) or not name.strip()):
            raise InvalidManifestError("hacs.json name must be a non-empty string")
        filename = raw.get("filename")
        if filename is not None and (
            not isinstance(filename, str)
            or PurePosixPath(filename).name != filename
            or filename in {"", ".", ".."}
        ):
            raise InvalidManifestError("hacs.json filename must be a basename")
        persistent = raw.get("persistent_directory")
        if persistent is not None and (
            not isinstance(persistent, str)
            or not persistent
            or "\\" in persistent
            or any(part in {"", ".", ".."} for part in persistent.split("/"))
            or PurePosixPath(persistent).is_absolute()
            or any(part in {"", ".", ".."} for part in PurePosixPath(persistent).parts)
        ):
            raise InvalidManifestError("persistent_directory must be a safe relative path")
        return cls(
            name=name.strip() if isinstance(name, str) else None,
            content_in_root=bool(raw.get("content_in_root", False)),
            zip_release=bool(raw.get("zip_release", False)),
            filename=filename,
            hide_default_branch=bool(raw.get("hide_default_branch", False)),
            homeassistant=str(raw["homeassistant"]) if raw.get("homeassistant") else None,
            persistent_directory=persistent,
        )


@dataclass(slots=True, frozen=True)
class ResolvedPackage:
    """Validated install payload."""

    source: Path
    display_name: str
    integration_domain: str | None = None
    resource_filename: str | None = None
    payload_sha256: str | None = None


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as err:
        raise InvalidManifestError(f"{label} is not valid JSON") from err
    if not isinstance(result, dict):
        raise InvalidManifestError(f"{label} must contain an object")
    return result


def resolve_integration(root: Path, manifest: HacsManifest, *, release_zip: bool) -> ResolvedPackage:
    """Resolve exactly one Home Assistant integration payload."""
    if release_zip or manifest.content_in_root:
        source = root
    else:
        components = root / "custom_components"
        directories = sorted(path for path in components.iterdir() if path.is_dir()) if components.is_dir() else []
        if len(directories) != 1:
            raise InvalidLayoutError("Integration package must contain exactly one custom_components directory")
        source = directories[0]

    integration_manifest = _read_json(source / "manifest.json", "manifest.json")
    domain = integration_manifest.get("domain")
    if not isinstance(domain, str) or not DOMAIN_PATTERN.fullmatch(domain):
        raise InvalidManifestError("manifest.json has an invalid domain")
    if source.name != domain and not (release_zip or manifest.content_in_root):
        raise InvalidManifestError("manifest.json domain does not match its directory")
    for field in ("name", "version"):
        if not isinstance(integration_manifest.get(field), str) or not integration_manifest[field]:
            raise InvalidManifestError(f"manifest.json is missing {field}")
    return ResolvedPackage(
        source=source,
        display_name=manifest.name or str(integration_manifest["name"]),
        integration_domain=domain,
    )


def plugin_candidates(repository: str, manifest: HacsManifest) -> tuple[str, ...]:
    """Return the exhaustive plugin entry filename order."""
    if manifest.filename:
        return (manifest.filename,)
    short_name = repository.removeprefix("lovelace-")
    return (
        f"{short_name}.js",
        f"{repository}.js",
        f"{repository}.umd.js",
        f"{repository}-bundle.js",
    )


def resolve_plugin(root: Path, repository: str, manifest: HacsManifest) -> ResolvedPackage:
    """Resolve a plugin from dist then repository root."""
    for directory in (root / "dist", root):
        for filename in plugin_candidates(repository, manifest):
            candidate = directory / filename
            if candidate.is_file():
                source = directory if directory.name == "dist" else candidate
                return ResolvedPackage(
                    source=source,
                    display_name=manifest.name or repository,
                    resource_filename=filename,
                )
    raise InvalidLayoutError("No matching frontend JavaScript entry file was found")


def validate_manifest_rules(manifest: HacsManifest, package_type: str, channel: str) -> None:
    """Validate cross-field HACS rules."""
    if channel != "release" and manifest.hide_default_branch:
        raise InvalidManifestError("hacs.json hides default branch installation")
    if manifest.zip_release and package_type != PACKAGE_INTEGRATION:
        raise InvalidManifestError("zip_release is supported only for integrations")
    if manifest.zip_release and channel == "release":
        if not manifest.filename or not manifest.filename.lower().endswith(".zip"):
            raise InvalidManifestError("zip_release requires a .zip filename")
    if manifest.persistent_directory and package_type != PACKAGE_INTEGRATION:
        raise InvalidManifestError("persistent_directory is supported only for integrations")
    if package_type not in {PACKAGE_INTEGRATION, PACKAGE_PLUGIN}:
        raise InvalidLayoutError("Unsupported package type")
