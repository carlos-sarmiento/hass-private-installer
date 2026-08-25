"""Private Installer repair flow tests."""

from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant

from custom_components.private_installer.const import RESTART_ISSUE_ID
from custom_components.private_installer.repairs import (
    RestartRequiredFixFlow,
    async_create_fix_flow,
)


async def test_restart_repair_flow(hass: HomeAssistant) -> None:
    """Require confirmation before requesting a Home Assistant restart."""
    flow = await async_create_fix_flow(hass, RESTART_ISSUE_ID)
    assert isinstance(flow, RestartRequiredFixFlow)
    flow.hass = hass

    restart = AsyncMock()
    hass.services.async_register("homeassistant", "restart", restart)

    result = await flow.async_step_init()
    assert result["type"] == "form"
    assert result["step_id"] == "confirm_restart"
    restart.assert_not_awaited()

    result = await flow.async_step_confirm_restart({})
    await hass.async_block_till_done()

    assert result["type"] == "create_entry"
    restart.assert_awaited_once()


async def test_unknown_repair_has_no_flow(hass: HomeAssistant) -> None:
    """Ignore repair issue identifiers that this platform does not own."""
    assert await async_create_fix_flow(hass, "unknown") is None
