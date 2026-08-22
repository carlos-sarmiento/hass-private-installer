"""Update entity behavior tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.private_installer.models import PackageRecord
from custom_components.private_installer.update import PrivateInstallerUpdateEntity


def record() -> PackageRecord:
    """Create an installed package record."""
    return PackageRecord(
        package_id="package-1",
        provider="github",
        base_url="https://github.com",
        credential_subentry_id="credential-1",
        owner="owner",
        repository="project",
        repository_url="https://github.com/owner/project",
        repository_path="",
        package_type="integration",
        channel="release",
        display_name="Demo",
        target_path="custom_components/demo",
        installed_version="v1",
        latest_version="v2",
        repository_private=True,
        release_url="https://github.com/owner/project/releases/v2",
        release_notes="Changes",
    )


def entity(tmp_path: object) -> tuple[PrivateInstallerUpdateEntity, MagicMock]:
    """Create an entity with a mocked manager."""
    manager = MagicMock()
    manager.packages = {"package-1": record()}
    target = MagicMock()
    target.exists.return_value = True
    manager._target.return_value = target
    manager.async_update = AsyncMock()
    update = PrivateInstallerUpdateEntity(manager, "package-1")
    update.async_write_ha_state = MagicMock()  # type: ignore[method-assign]
    return update, manager


async def test_private_update_entity_hides_release_url_and_installs(tmp_path: object) -> None:
    """Expose update data without leaking a private repository URL."""
    update, manager = entity(tmp_path)

    assert update.title == "Demo"
    assert update.installed_version == "v1"
    assert update.latest_version == "v2"
    assert update.release_url is None
    assert await update.async_release_notes() == "Changes"

    await update.async_install(None, False)

    manager.async_update.assert_awaited_once_with("package-1")
    assert update.in_progress is False


async def test_update_entity_clears_progress_after_failure(tmp_path: object) -> None:
    """Never leave the update entity stuck in progress after an operation error."""
    update, manager = entity(tmp_path)
    manager.async_update.side_effect = RuntimeError("failed")

    with pytest.raises(RuntimeError, match="failed"):
        await update.async_install(None, False)

    assert update.in_progress is False
