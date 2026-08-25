"""Home Assistant configuration flow tests."""

from unittest.mock import AsyncMock, MagicMock, patch

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.selector import TextSelector, TextSelectorType

from custom_components.private_installer.const import DOMAIN, SUBENTRY_TYPE_CREDENTIAL


def _form_fields(result: dict) -> dict[str, object]:
    """Return a config form's validators keyed by field name."""
    return {marker.schema: validator for marker, validator in result["data_schema"].schema.items()}


def _assert_password_selector(validator: object) -> None:
    """Assert that a form validator masks its value."""
    assert isinstance(validator, TextSelector)
    assert validator.config["type"] == TextSelectorType.PASSWORD


async def test_initial_flow_creates_controller_and_credential(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Create the singleton with its first domain subentry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert set(_form_fields(result)) == {"provider"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"provider": "forgejo"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "forgejo"
    fields = _form_fields(result)
    assert set(fields) == {"base_url", "token"}
    _assert_password_selector(fields["token"])

    provider = MagicMock()
    provider.validate = AsyncMock()
    with (
        patch("custom_components.private_installer.config_flow.create_provider", return_value=provider),
        patch("custom_components.private_installer.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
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


async def test_github_setup_uses_fixed_domain_and_masks_token(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Do not ask GitHub owners for the provider's fixed base URL."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"provider": "github"}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "github"
    fields = _form_fields(result)
    assert set(fields) == {"token"}
    _assert_password_selector(fields["token"])


async def test_add_and_reconfigure_credential_mask_tokens(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Mask tokens while adding and rotating credentials."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"provider": "forgejo"}
    )
    provider = MagicMock()
    provider.validate = AsyncMock()
    with (
        patch("custom_components.private_installer.config_flow.create_provider", return_value=provider),
        patch("custom_components.private_installer.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "base_url": "https://forge.example",
                "token": "original-token",
            },
        )
    entry = result["result"]
    forgejo_subentry = next(iter(entry.subentries.values()))

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE_CREDENTIAL),
        context={"source": config_entries.SOURCE_USER},
    )
    assert set(_form_fields(result)) == {"provider"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"provider": "github"}
    )
    fields = _form_fields(result)
    assert set(fields) == {"token"}
    _assert_password_selector(fields["token"])

    provider = MagicMock()
    provider.validate = AsyncMock()
    with patch(
        "custom_components.private_installer.config_flow.create_provider",
        return_value=provider,
    ):
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {"token": "github-token"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    github_subentry = next(
        item for item in entry.subentries.values() if item.data["provider"] == "github"
    )
    assert github_subentry.data["base_url"] == "https://github.com"

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE_CREDENTIAL),
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "subentry_id": forgejo_subentry.subentry_id,
        },
    )
    assert result["type"] is FlowResultType.FORM
    fields = _form_fields(result)
    assert set(fields) == {"token"}
    _assert_password_selector(fields["token"])
    token_marker = next(
        marker for marker in result["data_schema"].schema if marker.schema == "token"
    )
    assert token_marker.default is vol.UNDEFINED

    provider = MagicMock()
    provider.validate = AsyncMock()
    with patch(
        "custom_components.private_installer.config_flow.create_provider",
        return_value=provider,
    ):
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {"token": "replacement-token"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.subentries[forgejo_subentry.subentry_id].data["token"] == "replacement-token"
