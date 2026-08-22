"""Private Installer integration setup."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN, PLATFORMS
from .manager import PrivateInstallerManager
from .services import async_register_services, async_unregister_services
from .websocket import async_register_websocket

type PrivateInstallerConfigEntry = ConfigEntry[PrivateInstallerManager]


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
