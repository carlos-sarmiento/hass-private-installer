"""Admin-only Home Assistant services."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service

from .const import CHANNELS, DOMAIN, PACKAGE_TYPES
from .exceptions import PrivateInstallerError
from .manager import PrivateInstallerManager

SERVICE_ADOPT = "adopt"
SERVICE_INSTALL = "install"
SERVICE_UPDATE = "update"
SERVICE_CHANGE_CHANNEL = "change_channel"
SERVICE_REMOVE = "remove"
SERVICE_REFRESH = "refresh"

INSTALL_SCHEMA = vol.Schema(
    {
        vol.Required("repository_url"): cv.string,
        vol.Required("package_type"): vol.In(PACKAGE_TYPES),
        vol.Optional("channel", default="release"): vol.In(CHANNELS),
        vol.Optional("repository_path", default=""): cv.string,
    }
)
ADOPT_SCHEMA = INSTALL_SCHEMA.extend(
    {
        vol.Required("package_type"): vol.In(["integration"]),
        vol.Required("expected_domain"): cv.string,
        vol.Required("confirm"): vol.All(bool, True),
    }
)
PACKAGE_SCHEMA = vol.Schema({vol.Required("package_id"): cv.string})
CHANGE_CHANNEL_SCHEMA = vol.Schema(
    {
        vol.Required("package_id"): cv.string,
        vol.Required("channel"): vol.In(CHANNELS),
    }
)
REMOVE_SCHEMA = vol.Schema(
    {
        vol.Required("package_id"): cv.string,
        vol.Required("confirm"): cv.boolean,
    }
)
REFRESH_SCHEMA = vol.Schema({vol.Optional("package_id"): cv.string})


def _error(err: PrivateInstallerError) -> HomeAssistantError:
    return HomeAssistantError(f"{err.code}: {err}")


def async_register_services(hass: HomeAssistant, manager: PrivateInstallerManager) -> None:
    """Register the public service contract."""

    async def install(call: ServiceCall) -> dict[str, Any]:
        try:
            result = await manager.async_install(**call.data)
        except PrivateInstallerError as err:
            raise _error(err) from err
        return result.to_dict()

    async def adopt(call: ServiceCall) -> dict[str, Any]:
        try:
            result = await manager.async_adopt(**call.data, actor_id=call.context.user_id)
        except PrivateInstallerError as err:
            raise _error(err) from err
        return result.to_dict()

    async def update(call: ServiceCall) -> dict[str, Any]:
        try:
            result = await manager.async_update(call.data["package_id"])
        except PrivateInstallerError as err:
            raise _error(err) from err
        return result.to_dict()

    async def remove(call: ServiceCall) -> dict[str, Any]:
        try:
            result = await manager.async_remove(
                call.data["package_id"], confirm=call.data["confirm"]
            )
        except PrivateInstallerError as err:
            raise _error(err) from err
        return result.to_dict()

    async def change_channel(call: ServiceCall) -> dict[str, Any]:
        try:
            result = await manager.async_change_channel(
                call.data["package_id"], call.data["channel"]
            )
        except PrivateInstallerError as err:
            raise _error(err) from err
        return result.to_dict()

    async def refresh(call: ServiceCall) -> dict[str, Any]:
        try:
            return await manager.async_refresh(call.data.get("package_id"))
        except PrivateInstallerError as err:
            raise _error(err) from err

    for name, handler, schema in (
        (SERVICE_INSTALL, install, INSTALL_SCHEMA),
        (SERVICE_ADOPT, adopt, ADOPT_SCHEMA),
        (SERVICE_UPDATE, update, PACKAGE_SCHEMA),
        (SERVICE_CHANGE_CHANNEL, change_channel, CHANGE_CHANNEL_SCHEMA),
        (SERVICE_REMOVE, remove, REMOVE_SCHEMA),
        (SERVICE_REFRESH, refresh, REFRESH_SCHEMA),
    ):
        async_register_admin_service(
            hass,
            DOMAIN,
            name,
            handler,
            schema,
            supports_response=SupportsResponse.OPTIONAL,
        )


def async_unregister_services(hass: HomeAssistant) -> None:
    """Remove all integration services."""
    for name in (
        SERVICE_INSTALL,
        SERVICE_ADOPT,
        SERVICE_UPDATE,
        SERVICE_CHANGE_CHANNEL,
        SERVICE_REMOVE,
        SERVICE_REFRESH,
    ):
        hass.services.async_remove(DOMAIN, name)
