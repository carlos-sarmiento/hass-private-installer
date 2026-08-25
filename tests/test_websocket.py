"""Private Installer WebSocket command tests."""

from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol

from custom_components.private_installer.models import OperationResult
from custom_components.private_installer.websocket import async_register_websocket


def _command_body(command: Callable[..., Any]) -> Callable[..., Any]:
    """Unwrap Home Assistant authorization and response decorators."""
    while wrapped := getattr(command, "__wrapped__", None):
        command = wrapped
    return command


async def test_channel_change_and_confirmed_remove_commands() -> None:
    """Expose channel changes and require confirmation in the remove schema."""
    hass = MagicMock()
    manager = MagicMock()
    result = OperationResult(
        operation_id="operation-1",
        package_id="package-1",
        changed=True,
        installed_version="main",
        latest_version="main",
        restart_required=True,
        resource_url=None,
    )
    manager.async_change_channel = AsyncMock(return_value=result)
    manager.async_remove = AsyncMock(return_value=result)

    with patch(
        "custom_components.private_installer.websocket.websocket_api.async_register_command"
    ) as register:
        async_register_websocket(hass, manager)

    commands = {
        command._ws_command: command  # type: ignore[attr-defined]
        for call in register.call_args_list
        if (command := call.args[1])
    }
    connection = MagicMock()

    await _command_body(commands["private_installer/change_channel"])(
        hass,
        connection,
        {"id": 1, "package_id": "package-1", "channel": "main"},
    )
    await _command_body(commands["private_installer/remove"])(
        hass,
        connection,
        {"id": 2, "package_id": "package-1", "confirm": True},
    )

    manager.async_change_channel.assert_awaited_once_with("package-1", "main")
    manager.async_remove.assert_awaited_once_with("package-1", confirm=True)
    connection.send_result.assert_any_call(1, result.to_dict())
    connection.send_result.assert_any_call(2, result.to_dict())

    remove_schema = commands["private_installer/remove"]._ws_schema  # type: ignore[attr-defined]
    with pytest.raises(vol.Invalid):
        remove_schema({"id": 3, "type": "private_installer/remove", "package_id": "package-1"})
