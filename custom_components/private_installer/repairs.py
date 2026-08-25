"""Repair flows for Private Installer."""

from __future__ import annotations

import voluptuous as vol
from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant

from .const import RESTART_ISSUE_ID


class RestartRequiredFixFlow(RepairsFlow):
    """Confirm and initiate a Home Assistant restart."""

    async def async_step_init(
        self, user_input: dict[str, str] | None = None
    ) -> data_entry_flow.FlowResult:
        """Start the repair flow."""
        return await self.async_step_confirm_restart(user_input)

    async def async_step_confirm_restart(
        self, user_input: dict[str, str] | None = None
    ) -> data_entry_flow.FlowResult:
        """Ask for confirmation before restarting Home Assistant."""
        if user_input is not None:
            await self.hass.services.async_call("homeassistant", "restart")
            return self.async_create_entry(title="", data={})

        return self.async_show_form(
            step_id="confirm_restart",
            data_schema=vol.Schema({}),
        )


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None = None,
) -> RepairsFlow | None:
    """Create a repair flow for a supported issue."""
    del hass, data
    if issue_id == RESTART_ISSUE_ID:
        return RestartRequiredFixFlow()
    return None
