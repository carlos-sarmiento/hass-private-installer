"""Data models for Private Installer."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any


def utcnow_iso() -> str:
    """Return an ISO-formatted UTC timestamp."""
    return datetime.now(UTC).isoformat()


@dataclass(slots=True, frozen=True)
class Credential:
    """Provider credential loaded from a config subentry."""

    subentry_id: str
    provider: str
    base_url: str
    token: str


@dataclass(slots=True, frozen=True)
class RepositoryRef:
    """Normalized repository identity."""

    provider: str
    base_url: str
    owner: str
    repository: str
    repository_url: str

    @property
    def full_name(self) -> str:
        """Return owner/repository."""
        return f"{self.owner}/{self.repository}"


@dataclass(slots=True, frozen=True)
class ResolvedVersion:
    """Provider version selected for an operation."""

    ref: str
    display_version: str
    full_sha: str | None
    release_url: str | None
    release_notes: str | None
    assets: tuple[dict[str, Any], ...] = ()


@dataclass(slots=True)
class PackageRecord:
    """Persisted installed package metadata."""

    package_id: str
    provider: str
    base_url: str
    credential_subentry_id: str | None
    owner: str
    repository: str
    repository_url: str
    repository_path: str
    package_type: str
    channel: str
    display_name: str
    target_path: str
    installed_version: str
    latest_version: str
    installed_sha: str | None = None
    latest_sha: str | None = None
    payload_sha256: str | None = None
    integration_domain: str | None = None
    resource_filename: str | None = None
    resource_url: str | None = None
    release_url: str | None = None
    release_notes: str | None = None
    repository_private: bool = True
    persistent_directory: str | None = None
    available: bool = True
    status: str = "ready"
    restart_required: bool = False
    last_checked: str | None = None
    last_error: str | None = None
    adoption_archive: str | None = None
    adopted_by: str | None = None
    adopted_at: str | None = None
    installed_at: str = field(default_factory=utcnow_iso)
    updated_at: str = field(default_factory=utcnow_iso)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PackageRecord:
        """Deserialize a package record while rejecting unknown state shape."""
        known = cls.__dataclass_fields__
        return cls(**{key: value for key, value in data.items() if key in known})

    def to_dict(self) -> dict[str, Any]:
        """Serialize the record."""
        return asdict(self)

    @property
    def update_available(self) -> bool:
        """Return whether the provider identifier differs."""
        if not self.available:
            return False
        if self.channel == "release":
            return self.latest_version != self.installed_version
        return self.latest_sha != self.installed_sha


@dataclass(slots=True, frozen=True)
class OperationResult:
    """Structured service and WebSocket result."""

    operation_id: str
    package_id: str
    changed: bool
    installed_version: str | None
    latest_version: str | None
    restart_required: bool
    resource_url: str | None
    payload_sha256: str | None = None
    operation: str | None = None
    installed_sha: str | None = None
    adoption_archive: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the result."""
        return asdict(self)


def make_package_id(
    provider: str,
    base_url: str,
    full_name: str,
    package_type: str,
    repository_path: str,
) -> str:
    """Build the stable package identifier."""
    source = "\0".join((provider, base_url, full_name, package_type, repository_path))
    return hashlib.sha256(source.encode()).hexdigest()[:32]
