"""Admin-only adoption API and consent schema regressions."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.core import Context
from homeassistant.exceptions import Unauthorized

from custom_components.private_installer.const import DOMAIN
from custom_components.private_installer.models import OperationResult
from custom_components.private_installer.services import ADOPT_SCHEMA, async_register_services
from custom_components.private_installer.websocket import async_register_websocket


def result():
    return OperationResult(
        "operation",
        "package",
        True,
        "v1",
        "v1",
        True,
        None,
        operation="adopt",
        adoption_archive=".storage/private_installer/adoptions/op/original",
    )


@pytest.mark.parametrize("consent", [False, 1, "true", None])
def test_adoption_schema_requires_literal_consent(consent):
    with pytest.raises(vol.Invalid):
        ADOPT_SCHEMA(
            {
                "repository_url": "https://github.com/o/r",
                "package_type": "integration",
                "expected_domain": "demo",
                "confirm": consent,
            }
        )


async def test_admin_adoption_service_forwards_verified_actor(hass, hass_admin_user):
    manager = MagicMock()
    manager.async_adopt = AsyncMock(return_value=result())
    async_register_services(hass, manager)
    data = {
        "repository_url": "https://github.com/o/r",
        "package_type": "integration",
        "expected_domain": "demo",
        "confirm": True,
    }
    response = await hass.services.async_call(
        DOMAIN,
        "adopt",
        data,
        blocking=True,
        return_response=True,
        context=Context(user_id=hass_admin_user.id),
    )
    assert response == result().to_dict()
    manager.async_adopt.assert_awaited_once_with(
        **data, channel="release", repository_path="", actor_id=hass_admin_user.id
    )


async def test_nonadmin_cannot_adopt_via_service(hass, hass_read_only_user):
    manager = MagicMock()
    manager.async_adopt = AsyncMock(return_value=result())
    async_register_services(hass, manager)

    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "adopt",
            {
                "repository_url": "https://github.com/o/r",
                "package_type": "integration",
                "expected_domain": "demo",
                "confirm": True,
            },
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    manager.async_adopt.assert_not_awaited()


async def test_websocket_adoption_schema_and_admin_gate():
    hass = MagicMock()
    manager = MagicMock()
    manager.async_adopt = AsyncMock(return_value=result())
    with patch(
        "custom_components.private_installer.websocket.websocket_api.async_register_command"
    ) as register:
        async_register_websocket(hass, manager)
    commands = {call.args[1]._ws_command: call.args[1] for call in register.call_args_list}
    command = commands["private_installer/adopt"]
    data = {
        "id": 1,
        "type": "private_installer/adopt",
        "repository_url": "https://github.com/o/r",
        "package_type": "integration",
        "expected_domain": "demo",
        "confirm": True,
    }
    parsed = command._ws_schema(data)
    for field in ("confirm", "expected_domain"):
        missing = dict(data)
        missing.pop(field)
        with pytest.raises(vol.Invalid):
            command._ws_schema(missing)
    with pytest.raises(vol.Invalid):
        command._ws_schema({**data, "package_type": "plugin"})
    connection = MagicMock()
    connection.user.is_admin = False
    with pytest.raises(Unauthorized):
        command(hass, connection, parsed)
    manager.async_adopt.assert_not_awaited()
    body = command
    while wrapped := getattr(body, "__wrapped__", None):
        body = wrapped
    connection.user.id = "verified-admin"
    await body(hass, connection, parsed)
    manager.async_adopt.assert_awaited_once_with(
        "https://github.com/o/r",
        "integration",
        "release",
        "",
        expected_domain="demo",
        confirm=True,
        actor_id="verified-admin",
    )
    connection.send_result.assert_called_once_with(1, result().to_dict())
