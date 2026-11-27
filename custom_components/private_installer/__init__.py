"""Private Installer integration setup."""

from __future__ import annotations

from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_custom_components

from .const import DOMAIN, PLATFORMS, REQUIREMENTS_DIRECTORY
from .manager import PrivateInstallerManager
from .requirements import activate
from .services import async_register_services, async_unregister_services
from .websocket import async_register_websocket

type PrivateInstallerConfigEntry = ConfigEntry[PrivateInstallerManager]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, _config: ConfigType) -> bool:
    """Put managed integrations' offline requirements on the import path.

    Integrations with offline requirements depend on this domain, so Home
    Assistant runs this before it checks their requirements. When a package's
    offline requirements are unusable, its already-loaded manifest gets its
    original requirements back, so Home Assistant installs them from their
    declared source instead of resolving the pinned name on an index.
    """
    config = Path(hass.config.config_dir)
    result = await hass.async_add_executor_job(
        activate,
        config / ".storage" / DOMAIN / REQUIREMENTS_DIRECTORY,
        config / "custom_components",
    )
    if result.fallback:
        integrations = await async_get_custom_components(hass)
        for domain, original in result.fallback.items():
            if (integration := integrations.get(domain)) is None:
                continue
            integration.manifest["requirements"] = list(original)
            # Integration.requirements is a cached property.
            integration.__dict__.pop("requirements", None)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: PrivateInstallerConfigEntry) -> bool:
    """Set up the singleton controller."""
    manager = PrivateInstallerManager(hass, entry)
    entry.runtime_data = manager
    hass.data[DOMAIN] = manager
    await manager.async_setup()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_register_services(hass, manager)
    async_register_websocket(hass, manager)

    async def updated(
        _hass: HomeAssistant, _entry: PrivateInstallerConfigEntry
    ) -> None:
        await manager.async_credentials_changed()

    entry.async_on_unload(entry.add_update_listener(updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PrivateInstallerConfigEntry) -> bool:
    """Unload the controller without deleting installed packages."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unloaded:
        return False
    await entry.runtime_data.async_unload()
    async_unregister_services(hass)
    hass.data.pop(DOMAIN, None)
    return True
