"""Home Assistant configuration flow tests."""

from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.private_installer.const import DOMAIN


async def test_initial_flow_creates_controller_and_credential(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Create the singleton with its first domain subentry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    provider = MagicMock()
    provider.validate = AsyncMock()
    with (
        patch("custom_components.private_installer.config_flow.create_provider", return_value=provider),
        patch("custom_components.private_installer.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "provider": "forgejo",
                "base_url": "https://forge.example/",
                "token": "test-token",
            },
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.unique_id == DOMAIN
    assert len(entry.subentries) == 1
    subentry = next(iter(entry.subentries.values()))
    assert subentry.unique_id == "https://forge.example"
    assert subentry.data["token"] == "test-token"
