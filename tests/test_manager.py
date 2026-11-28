"""Package lifecycle manager tests."""

from __future__ import annotations

import asyncio
import json
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.private_installer.const import DOMAIN, RESTART_ISSUE_ID
from custom_components.private_installer.exceptions import (
    RemovalNotConfirmedError,
    SelfRemovalError,
    StorageError,
    TargetCollisionError,
)
from custom_components.private_installer.manager import PrivateInstallerManager
from custom_components.private_installer.models import Credential, ResolvedVersion
from custom_components.private_installer.providers import RepositoryMetadata


class FakeBus:
    """Collect fired Home Assistant events."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def async_fire(self, event_type: str, data: dict[str, Any]) -> None:
        """Record an event."""
        self.events.append((event_type, data))


class FakeHass:
    """Execute executor jobs inline for deterministic filesystem tests."""

    def __init__(self) -> None:
        self.bus = FakeBus()
        self.config_entries = MagicMock()
        self.config_entries.async_entries.return_value = []

    async def async_add_executor_job(self, target: Any, *args: Any) -> Any:
        """Run the target synchronously."""
        return target(*args)


class FakeStore:
    """In-memory package store with optional one-shot failure."""

    def __init__(self) -> None:
        self.packages: dict[str, Any] = {}
        self.fail_next = False
        self.saves = 0
        self.process_marker: str | None = None
        self.restart_required = False

    async def async_save(self, _marker: str) -> None:
        """Record persistence or fail once."""
        self.saves += 1
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("storage unavailable")


class FakeFrontend:
    """Record Lovelace resource mutations."""

    def __init__(self) -> None:
        self.resources: dict[str, str] = {}

    async def async_set_resource(self, package_id: str, url: str) -> bool:
        """Create or update a resource."""
        self.resources[package_id] = url
        return True

    async def async_remove_resource(self, package_id: str) -> bool:
        """Remove a resource."""
        self.resources.pop(package_id, None)
        return True


@dataclass
class FakeProvider:
    """Serve an in-memory repository at a mutable version."""

    archive: bytes
    version: str = "v1.0.0"
    hacs_manifest: bytes | None = None

    async def repository(self, _ref: Any) -> RepositoryMetadata:
        """Return repository metadata."""
        return RepositoryMetadata(
            private=True,
            default_branch="main",
            html_url="https://github.com/owner/project",
        )

    async def resolve_version(self, _ref: Any, _channel: str) -> ResolvedVersion:
        """Return the mutable version."""
        return ResolvedVersion(
            ref=self.version,
            display_version=self.version,
            full_sha=None,
            release_url="https://github.com/owner/project/releases/latest",
            release_notes=f"Notes for {self.version}",
        )

    async def get_file(self, _ref: Any, _path: str, _version_ref: str) -> bytes | None:
        """Return the optional HACS manifest."""
        return self.hacs_manifest

    async def download_source(self, _ref: Any, _version_ref: str) -> bytes:
        """Return the source archive."""
        return self.archive


def source_zip(files: dict[str, str]) -> bytes:
    """Build a Git provider-style source archive."""
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for path, content in files.items():
            archive.writestr(f"project-sha/{path}", content)
    return stream.getvalue()


def integration_zip(
    version: str,
    *,
    domain: str = "demo",
    persistent_value: str | None = None,
) -> bytes:
    """Build a valid custom integration source archive."""
    files = {
        f"custom_components/{domain}/manifest.json": json.dumps(
            {"domain": domain, "name": "Demo", "version": version}
        ),
        f"custom_components/{domain}/__init__.py": f'VERSION = "{version}"\n',
    }
    if persistent_value is not None:
        files[f"custom_components/{domain}/data/upstream.txt"] = persistent_value
    return source_zip(files)


def plugin_zip(content: str) -> bytes:
    """Build a valid frontend plugin source archive."""
    return source_zip({"dist/project.js": content, "dist/project.css": "/* styles */"})


def manager(tmp_path: Path) -> PrivateInstallerManager:
    """Create a manager backed by a temporary Home Assistant config directory."""
    instance = PrivateInstallerManager.__new__(PrivateInstallerManager)
    instance.hass = FakeHass()  # type: ignore[assignment]
    instance.session = None
    instance.config_directory = tmp_path
    instance.component_directory = tmp_path / "custom_components"
    instance.plugin_directory = tmp_path / "www" / "private_installer"
    instance.state_directory = tmp_path / ".storage" / "private_installer"
    instance.work_directory = instance.state_directory / "work"
    instance.journal_directory = instance.state_directory / "operations"
    instance.requirements_directory = instance.state_directory / "requirements"
    instance.requirements_runner = MagicMock(side_effect=AssertionError("unexpected tool run"))
    instance.component_directory.mkdir(parents=True)
    instance.plugin_directory.mkdir(parents=True)
    instance.store = FakeStore()  # type: ignore[assignment]
    instance.frontend = FakeFrontend()  # type: ignore[assignment]
    credential = Credential("credential-1", "github", "https://github.com", "token")
    instance.credentials = {credential.base_url: credential}
    instance._listeners = set()
    instance._mutation_lock = asyncio.Lock()
    instance.process_marker = "process-marker"
    instance._create_restart_issue = MagicMock()
    instance._create_requirements_issue = MagicMock()
    instance._clear_requirements_issue = MagicMock()
    return instance


async def test_integration_install_noop_update_update_and_remove(tmp_path: Path) -> None:
    """Exercise the complete integration lifecycle and restart contract."""
    installer = manager(tmp_path)
    provider = FakeProvider(integration_zip("1.0.0"))

    with patch("custom_components.private_installer.manager.create_provider", return_value=provider):
        installed = await installer.async_install(
            "https://github.com/owner/project", "integration", "release"
        )
        repeated = await installer.async_install(
            "https://github.com/owner/project", "integration", "release"
        )
        no_update = await installer.async_update(installed.package_id)
        provider.version = "v2.0.0"
        provider.archive = integration_zip("2.0.0")
        updated = await installer.async_update(installed.package_id)
        removed = await installer.async_remove(installed.package_id, confirm=True)

    target = tmp_path / "custom_components" / "demo"
    assert installed.changed is True
    assert installed.restart_required is True
    assert repeated.changed is False
    assert no_update.changed is False
    assert updated.changed is True
    assert removed.changed is True
    assert removed.restart_required is True
    assert not target.exists()
    assert installer.store.packages == {}
    assert installer.store.restart_required is True
    assert installer._create_restart_issue.call_count == 3


async def test_plugin_install_registers_versioned_resource(tmp_path: Path) -> None:
    """Install all dist assets and register the JavaScript entry point."""
    installer = manager(tmp_path)
    provider = FakeProvider(plugin_zip("export const card = true;"))

    with patch("custom_components.private_installer.manager.create_provider", return_value=provider):
        result = await installer.async_install(
            "https://github.com/owner/project", "plugin", "release"
        )

    target = tmp_path / "www" / "private_installer" / result.package_id
    assert (target / "project.js").read_text() == "export const card = true;"
    assert (target / "project.css").is_file()
    assert result.resource_url == installer.frontend.resources[result.package_id]
    assert result.resource_url.endswith("/project.js?version=v1.0.0")
    assert result.restart_required is False
    installer._create_restart_issue.assert_not_called()


async def test_unmanaged_integration_collision_is_preserved(tmp_path: Path) -> None:
    """Refuse to overwrite an integration not owned by Private Installer."""
    installer = manager(tmp_path)
    target = tmp_path / "custom_components" / "demo"
    target.mkdir()
    sentinel = target / "user-file.txt"
    sentinel.write_text("keep me")
    provider = FakeProvider(integration_zip("1.0.0"))

    with (
        patch("custom_components.private_installer.manager.create_provider", return_value=provider),
        pytest.raises(TargetCollisionError),
    ):
        await installer.async_install(
            "https://github.com/owner/project", "integration", "release"
        )

    assert sentinel.read_text() == "keep me"
    assert installer.store.packages == {}


async def test_self_install_adopts_existing_private_installer_directory(tmp_path: Path) -> None:
    """Allow Private Installer to adopt and replace its manual installation."""
    installer = manager(tmp_path)
    target = tmp_path / "custom_components" / "private_installer"
    target.mkdir()
    (target / "old.py").write_text("manual installation")
    provider = FakeProvider(integration_zip("2.0.0", domain="private_installer"))

    with patch("custom_components.private_installer.manager.create_provider", return_value=provider):
        result = await installer.async_install(
            "https://github.com/owner/project", "integration", "release"
        )

    assert result.changed is True
    assert result.restart_required is True
    assert not (target / "old.py").exists()
    assert (target / "__init__.py").read_text() == 'VERSION = "2.0.0"\n'
    assert installer.store.packages[result.package_id].integration_domain == "private_installer"
    installer._create_restart_issue.assert_called_once()


async def test_self_managed_private_installer_cannot_be_removed(tmp_path: Path) -> None:
    """Protect the manager's own installed integration from every API surface."""
    installer = manager(tmp_path)
    provider = FakeProvider(integration_zip("2.0.0", domain="private_installer"))

    with patch("custom_components.private_installer.manager.create_provider", return_value=provider):
        result = await installer.async_install(
            "https://github.com/owner/project", "integration", "release"
        )

    with pytest.raises(SelfRemovalError, match="cannot remove itself"):
        await installer.async_remove(result.package_id, confirm=True)

    assert (tmp_path / "custom_components" / "private_installer").is_dir()
    assert result.package_id in installer.store.packages
    assert installer.public_state()["packages"][0]["can_remove"] is False


async def test_remove_requires_explicit_confirmation(tmp_path: Path) -> None:
    """Refuse file deletion until the caller acknowledges the permanent removal."""
    installer = manager(tmp_path)
    provider = FakeProvider(plugin_zip("export const card = true;"))

    with patch("custom_components.private_installer.manager.create_provider", return_value=provider):
        result = await installer.async_install(
            "https://github.com/owner/project", "plugin", "release"
        )

    with pytest.raises(RemovalNotConfirmedError):
        await installer.async_remove(result.package_id)

    assert (tmp_path / "www" / "private_installer" / result.package_id).is_dir()
    assert result.package_id in installer.store.packages


async def test_persistent_directory_survives_update(tmp_path: Path) -> None:
    """Preserve the installed persistent directory instead of upstream content."""
    installer = manager(tmp_path)
    provider = FakeProvider(
        integration_zip("1.0.0", persistent_value="upstream-v1"),
        hacs_manifest=json.dumps(
            {"name": "Demo", "persistent_directory": "data"}
        ).encode(),
    )

    with patch("custom_components.private_installer.manager.create_provider", return_value=provider):
        result = await installer.async_install(
            "https://github.com/owner/project", "integration", "release"
        )
        data = tmp_path / "custom_components" / "demo" / "data"
        (data / "local.txt").write_text("local state")
        provider.version = "v2.0.0"
        provider.archive = integration_zip("2.0.0", persistent_value="upstream-v2")
        await installer.async_update(result.package_id)

    assert (data / "local.txt").read_text() == "local state"
    assert (data / "upstream.txt").read_text() == "upstream-v1"


async def test_channel_changes_preserve_record_target_and_persistent_data(
    tmp_path: Path,
) -> None:
    """Switch release, main, and master in place using update transactions."""
    installer = manager(tmp_path)
    provider = FakeProvider(
        integration_zip("1.0.0", persistent_value="upstream-v1"),
        hacs_manifest=json.dumps(
            {"name": "Demo", "persistent_directory": "data"}
        ).encode(),
    )

    with patch("custom_components.private_installer.manager.create_provider", return_value=provider):
        result = await installer.async_install(
            "https://github.com/owner/project", "integration", "release"
        )
        data = tmp_path / "custom_components" / "demo" / "data"
        (data / "local.txt").write_text("local state")

        for channel, version in (("main", "main-sha"), ("master", "master-sha"), ("release", "v2")):
            provider.version = version
            provider.archive = integration_zip(version, persistent_value=f"upstream-{version}")
            changed = await installer.async_change_channel(result.package_id, channel)
            assert changed.changed is True
            assert installer.store.packages[result.package_id].channel == channel
            assert (data / "local.txt").read_text() == "local state"
            assert (data / "upstream.txt").read_text() == "upstream-v1"

    assert set(installer.store.packages) == {result.package_id}


async def test_public_state_reports_configured_integrations_and_removal_protection(
    tmp_path: Path,
) -> None:
    """Expose config-entry warnings and self-removal protection to the sidebar."""
    installer = manager(tmp_path)
    provider = FakeProvider(integration_zip("1.0.0"))

    with patch("custom_components.private_installer.manager.create_provider", return_value=provider):
        result = await installer.async_install(
            "https://github.com/owner/project", "integration", "release"
        )

    installer.hass.config_entries.async_entries.return_value = [object(), object()]
    package = installer.public_state()["packages"][0]

    assert package["package_id"] == result.package_id
    assert package["configured"] is True
    assert package["config_entry_count"] == 2
    assert package["can_remove"] is True
    installer.hass.config_entries.async_entries.assert_called_once_with("demo")


async def test_removing_only_package_preserves_global_restart_until_new_process(
    tmp_path: Path,
) -> None:
    """Keep the restart obligation independently of surviving package records."""
    installer = manager(tmp_path)
    provider = FakeProvider(integration_zip("1.0.0"))

    with patch("custom_components.private_installer.manager.create_provider", return_value=provider):
        result = await installer.async_install(
            "https://github.com/owner/project", "integration", "release"
        )
        installer.store.restart_required = False
        installer.store.packages[result.package_id].restart_required = False
        await installer.async_remove(result.package_id, confirm=True)

    assert installer.store.packages == {}
    assert installer.public_state()["restart_required"] is True

    installer.store.process_marker = "previous-process"
    with patch("custom_components.private_installer.manager.ir.async_delete_issue"):
        assert installer._clear_restart_state_after_restart() is True
    assert installer.public_state()["restart_required"] is False


async def test_storage_failure_rolls_back_new_install(tmp_path: Path) -> None:
    """Restore filesystem and metadata when persistence fails after the swap."""
    installer = manager(tmp_path)
    installer.store.fail_next = True
    provider = FakeProvider(integration_zip("1.0.0"))

    with (
        patch("custom_components.private_installer.manager.create_provider", return_value=provider),
        pytest.raises(StorageError),
    ):
        await installer.async_install(
            "https://github.com/owner/project", "integration", "release"
        )

    assert not (tmp_path / "custom_components" / "demo").exists()
    assert installer.store.packages == {}
    assert list(installer.journal_directory.glob("*.json")) == []
    installer._create_restart_issue.assert_not_called()


def test_restart_issue_is_fixable_and_persistent(tmp_path: Path) -> None:
    """Register the shared restart repair with the expected behavior."""
    installer = manager(tmp_path)

    with patch("custom_components.private_installer.manager.ir.async_create_issue") as create_issue:
        PrivateInstallerManager._create_restart_issue(installer)

    create_issue.assert_called_once_with(
        installer.hass,
        DOMAIN,
        RESTART_ISSUE_ID,
        is_fixable=True,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="restart_required",
    )


def test_restart_state_only_clears_after_new_process(tmp_path: Path) -> None:
    """Keep restart state through reloads and clear it after a process restart."""
    installer = manager(tmp_path)
    record = type("Record", (), {"restart_required": True, "status": "restart_required"})()
    installer.store.packages["package"] = record
    installer.store.restart_required = True

    with patch("custom_components.private_installer.manager.ir.async_delete_issue") as delete_issue:
        installer.store.process_marker = installer.process_marker
        assert installer._clear_restart_state_after_restart() is False
        assert record.restart_required is True
        delete_issue.assert_not_called()

        installer.store.process_marker = "previous-process"
        assert installer._clear_restart_state_after_restart() is True

    assert record.restart_required is False
    assert record.status == "ready"
    assert installer.store.restart_required is False
    delete_issue.assert_called_once_with(installer.hass, DOMAIN, RESTART_ISSUE_ID)


async def test_journal_scans_run_in_the_executor(tmp_path: Path) -> None:
    """Home Assistant flags directory scans on the event loop as blocking calls."""
    instance = manager(tmp_path)
    in_executor = False
    scans: list[bool] = []
    run_inline = instance.hass.async_add_executor_job

    async def executor_job(target: Any, *args: Any) -> Any:
        nonlocal in_executor
        in_executor = True
        try:
            return await run_inline(target, *args)
        finally:
            in_executor = False

    original_glob = Path.glob

    def tracking_glob(self: Path, pattern: str, *args: Any, **kwargs: Any) -> Any:
        if self == instance.journal_directory:
            scans.append(in_executor)
        return original_glob(self, pattern, *args, **kwargs)

    instance.hass.async_add_executor_job = executor_job  # type: ignore[method-assign]
    with patch.object(Path, "glob", tracking_glob):
        await instance.async_reconcile_requirements()
        assert await instance._async_journal_pending() is False

    assert scans == [True, True]
