"""Home Assistant service API tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from homeassistant.auth.models import User
from homeassistant.core import Context, HomeAssistant

from custom_components.private_installer.const import DOMAIN
from custom_components.private_installer.models import OperationResult
from custom_components.private_installer.services import async_register_services


async def test_admin_install_service_returns_structured_response(
    hass: HomeAssistant, hass_admin_user: User
) -> None:
    """Await install and return the manager operation contract."""
    result = OperationResult(
        operation_id="operation-1",
        package_id="package-1",
        changed=True,
        installed_version="v1",
        latest_version="v1",
        restart_required=False,
        resource_url="/private_installerfiles/package-1/card.js?version=v1",
    )
    manager = MagicMock()
    manager.async_install = AsyncMock(return_value=result)
    manager.async_update = AsyncMock()
    manager.async_remove = AsyncMock()
    manager.async_refresh = AsyncMock()
    async_register_services(hass, manager)

    response = await hass.services.async_call(
        DOMAIN,
        "install",
        {
            "repository_url": "https://github.com/owner/project",
            "package_type": "plugin",
        },
        blocking=True,
        return_response=True,
        context=Context(user_id=hass_admin_user.id),
    )

    assert response == result.to_dict()
    manager.async_install.assert_awaited_once_with(
        repository_url="https://github.com/owner/project",
        package_type="plugin",
        channel="release",
        repository_path="",
    )
