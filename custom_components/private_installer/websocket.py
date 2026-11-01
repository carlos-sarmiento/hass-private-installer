"""Admin-only WebSocket API for the sidebar."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .const import CHANNELS, DOMAIN, EVENT_PROGRESS, PACKAGE_TYPES
from .exceptions import PrivateInstallerError
from .manager import PrivateInstallerManager


def async_register_websocket(hass: HomeAssistant, manager: PrivateInstallerManager) -> None:
    """Register sidebar commands closed over the controller manager."""

    @websocket_api.require_admin
    @websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/state"})
    @websocket_api.async_response
    async def state(
        _hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        connection.send_result(msg["id"], manager.public_state())

    async def run_operation(
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
        operation: str,
    ) -> None:
        try:
            if operation == "install":
                result: Any = await manager.async_install(
                    msg["repository_url"],
                    msg["package_type"],
                    msg["channel"],
                    msg["repository_path"],
                )
                result = result.to_dict()
            elif operation == "adopt":
                result = (
                    await manager.async_adopt(
                        msg["repository_url"],
                        msg["package_type"],
                        msg["channel"],
                        msg["repository_path"],
                        expected_domain=msg["expected_domain"],
                        confirm=msg["confirm"],
                        actor_id=connection.user.id,
                    )
                ).to_dict()
            elif operation == "update":
                result = (await manager.async_update(msg["package_id"])).to_dict()
            elif operation == "change_channel":
                result = (
                    await manager.async_change_channel(msg["package_id"], msg["channel"])
                ).to_dict()
            elif operation == "remove":
                result = (
                    await manager.async_remove(msg["package_id"], confirm=msg["confirm"])
                ).to_dict()
            else:
                result = await manager.async_refresh(msg.get("package_id"))
        except PrivateInstallerError as err:
            connection.send_error(msg["id"], err.code, str(err))
            return
        connection.send_result(msg["id"], result)

    @websocket_api.require_admin
    @websocket_api.websocket_command(
        {
            vol.Required("type"): f"{DOMAIN}/install",
            vol.Required("repository_url"): str,
            vol.Required("package_type"): vol.In(PACKAGE_TYPES),
            vol.Optional("channel", default="release"): vol.In(CHANNELS),
            vol.Optional("repository_path", default=""): str,
        }
    )
    @websocket_api.async_response
    async def install(
        _hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        await run_operation(connection, msg, "install")

    @websocket_api.require_admin
    @websocket_api.websocket_command(
        {
            vol.Required("type"): f"{DOMAIN}/adopt",
            vol.Required("repository_url"): str,
            vol.Required("package_type"): vol.In(["integration"]),
            vol.Optional("channel", default="release"): vol.In(CHANNELS),
            vol.Optional("repository_path", default=""): str,
            vol.Required("expected_domain"): str,
            vol.Required("confirm"): vol.All(bool, True),
        }
    )
    @websocket_api.async_response
    async def adopt(
        _hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
    ) -> None:
        await run_operation(connection, msg, "adopt")

    def package_command(name: str) -> Any:
        @websocket_api.require_admin
        @websocket_api.websocket_command(
            {vol.Required("type"): f"{DOMAIN}/{name}", vol.Required("package_id"): str}
        )
        @websocket_api.async_response
        async def handler(
            _hass: HomeAssistant,
            connection: websocket_api.ActiveConnection,
            msg: dict[str, Any],
        ) -> None:
            await run_operation(connection, msg, name)

        return handler

    update = package_command("update")

    @websocket_api.require_admin
    @websocket_api.websocket_command(
        {
            vol.Required("type"): f"{DOMAIN}/change_channel",
            vol.Required("package_id"): str,
            vol.Required("channel"): vol.In(CHANNELS),
        }
    )
    @websocket_api.async_response
    async def change_channel(
        _hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        await run_operation(connection, msg, "change_channel")

    @websocket_api.require_admin
    @websocket_api.websocket_command(
        {
            vol.Required("type"): f"{DOMAIN}/remove",
            vol.Required("package_id"): str,
            vol.Required("confirm"): bool,
        }
    )
    @websocket_api.async_response
    async def remove(
        _hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        await run_operation(connection, msg, "remove")

    @websocket_api.require_admin
    @websocket_api.websocket_command(
        {vol.Required("type"): f"{DOMAIN}/refresh", vol.Optional("package_id"): str}
    )
    @websocket_api.async_response
    async def refresh(
        _hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        await run_operation(connection, msg, "refresh")

    @websocket_api.require_admin
    @websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/subscribe"})
    @websocket_api.async_response
    async def subscribe(
        _hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        @callback
        def forward(event: Any) -> None:
            connection.send_event(msg["id"], event.data)

        connection.subscriptions[msg["id"]] = hass.bus.async_listen(EVENT_PROGRESS, forward)
        connection.send_result(msg["id"])

    for command in (
        state,
        install,
        adopt,
        update,
        change_channel,
        remove,
        refresh,
        subscribe,
    ):
        websocket_api.async_register_command(hass, command)
