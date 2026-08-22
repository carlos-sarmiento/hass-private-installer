"""Update entities for installed repositories."""

from __future__ import annotations

from typing import Any

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .manager import PrivateInstallerManager
from .models import PackageRecord


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[PrivateInstallerManager],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create current entities and subscribe for new packages."""
    manager = entry.runtime_data
    entities: dict[str, PrivateInstallerUpdateEntity] = {}

    def add(package_id: str) -> None:
        if package_id in entities or package_id not in manager.packages:
            return
        entity = PrivateInstallerUpdateEntity(manager, package_id)
        entities[package_id] = entity
        async_add_entities([entity])

    for package_id in manager.packages:
        add(package_id)

    @callback
    def changed(action: str, package_id: str) -> None:
        if action == "added":
            add(package_id)
        elif action == "removed" and (entity := entities.pop(package_id, None)):
            hass.async_create_task(entity.async_remove())
        else:
            for entity in entities.values():
                entity.async_write_ha_state()

    entry.async_on_unload(manager.add_listener(changed))


class PrivateInstallerUpdateEntity(UpdateEntity):
    """One manual update entity per installed repository."""

    _attr_has_entity_name = True
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.PROGRESS
        | UpdateEntityFeature.RELEASE_NOTES
    )

    def __init__(self, manager: PrivateInstallerManager, package_id: str) -> None:
        """Initialize the package entity."""
        self.manager = manager
        self.package_id = package_id
        self._attr_unique_id = package_id
        self._attr_name = "Update"

    @property
    def record(self) -> PackageRecord:
        """Return current live record."""
        return self.manager.packages[self.package_id]

    @property
    def title(self) -> str:
        """Return package display name."""
        return self.record.display_name

    @property
    def installed_version(self) -> str:
        """Return installed release tag or branch SHA."""
        if not self.manager._target(self.record).exists():
            return "missing"
        return self.record.installed_version

    @property
    def latest_version(self) -> str:
        """Return provider's latest identifier."""
        return self.record.latest_version

    @property
    def available(self) -> bool:
        """Return credential/repository availability."""
        return self.record.available

    @property
    def release_url(self) -> str | None:
        """Hide private repository URLs from general entity state."""
        return None if self.record.repository_private else self.record.release_url

    @property
    def release_summary(self) -> str | None:
        """Show restart and transient-error state."""
        if self.record.restart_required:
            return "Home Assistant restart required"
        return self.record.last_error

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        """Provider identity difference is authoritative for every channel."""
        return latest_version != installed_version

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        """Install the current provider identifier; specific versions are unsupported."""
        del version, backup, kwargs
        self._attr_in_progress = 0
        self.async_write_ha_state()
        try:
            await self.manager.async_update(self.package_id)
        finally:
            self._attr_in_progress = False
            self.async_write_ha_state()

    async def async_release_notes(self) -> str | None:
        """Return provider release notes or branch commit message."""
        return self.record.release_notes
