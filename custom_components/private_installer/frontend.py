"""Sidebar panel, plugin static path, and Lovelace resources."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from homeassistant.components import panel_custom
from homeassistant.components.frontend import async_remove_panel
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import DOMAIN, PANEL_PATH, PANEL_URL_PREFIX, PLUGIN_URL_PREFIX


class FrontendManager:
    """Own Private Installer frontend registrations."""

    def __init__(self, hass: HomeAssistant, plugin_directory: Path) -> None:
        """Initialize frontend paths."""
        self.hass = hass
        self.plugin_directory = plugin_directory
        self.integration_directory = Path(__file__).parent
        self._panel_registered = False

    async def async_setup(self) -> None:
        """Register static paths and the admin-only sidebar."""
        self.plugin_directory.mkdir(parents=True, exist_ok=True)
        registrations = self.hass.data.setdefault(f"{DOMAIN}_static_paths", set())
        paths: list[StaticPathConfig] = []
        if PLUGIN_URL_PREFIX not in registrations:
            paths.append(StaticPathConfig(PLUGIN_URL_PREFIX, str(self.plugin_directory), True))
            registrations.add(PLUGIN_URL_PREFIX)
        panel_directory = self.integration_directory / "frontend"
        panel_directory.mkdir(parents=True, exist_ok=True)
        if PANEL_URL_PREFIX not in registrations:
            paths.append(StaticPathConfig(PANEL_URL_PREFIX, str(panel_directory), True))
            registrations.add(PANEL_URL_PREFIX)
        if paths:
            await self.hass.http.async_register_static_paths(paths)

        panel_file = panel_directory / "private-installer.js"
        if panel_file.exists() and DOMAIN not in self.hass.data.get("frontend_panels", {}):
            await panel_custom.async_register_panel(
                self.hass,
                frontend_url_path=PANEL_PATH,
                webcomponent_name="private-installer-panel",
                sidebar_title="Private Installer",
                sidebar_icon="mdi:source-repository-multiple",
                module_url=f"{PANEL_URL_PREFIX}/private-installer.js",
                require_admin=True,
                config_panel_domain=DOMAIN,
                handle_safe_area=True,
            )
            self._panel_registered = True

    async def async_unload(self) -> None:
        """Remove the sidebar panel; static routes remain for HA's lifetime."""
        if self._panel_registered:
            async_remove_panel(self.hass, PANEL_PATH)
            self._panel_registered = False

    def _resources(self) -> Any | None:
        lovelace = self.hass.data.get("lovelace")
        return getattr(lovelace, "resources", None) if lovelace is not None else None

    async def async_set_resource(self, package_id: str, url: str) -> bool:
        """Create or update a storage-mode Lovelace module resource."""
        resources = self._resources()
        if resources is None or not hasattr(resources, "store") or resources.store is None:
            return False
        if not resources.loaded:
            await resources.async_load()
        namespace = f"{PLUGIN_URL_PREFIX}/{package_id}/"
        for item in resources.async_items():
            if str(item.get("url", "")).startswith(namespace):
                if item["url"] != url:
                    await resources.async_update_item(item["id"], {"url": url})
                return True
        await resources.async_create_item({"res_type": "module", "url": url})
        return True

    async def async_remove_resource(self, package_id: str) -> bool:
        """Remove only the resource namespace owned by a package."""
        resources = self._resources()
        if resources is None or not hasattr(resources, "store") or resources.store is None:
            return False
        if not resources.loaded:
            await resources.async_load()
        namespace = f"{PLUGIN_URL_PREFIX}/{package_id}/"
        for item in tuple(resources.async_items()):
            if str(item.get("url", "")).startswith(namespace):
                await resources.async_delete_item(item["id"])
                return True
        return True
