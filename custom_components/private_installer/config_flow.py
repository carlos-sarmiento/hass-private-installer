"""Native configuration flow for provider credentials."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import (
    ConfigFlowResult,
    ConfigSubentry,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_BASE_URL,
    CONF_PROVIDER,
    CONF_TOKEN,
    CONTROLLER_UNIQUE_ID,
    DOMAIN,
    PROVIDER_GITHUB,
    PROVIDERS,
    SUBENTRY_TYPE_CREDENTIAL,
)
from .exceptions import AuthenticationError, InvalidURLError, PrivateInstallerError
from .models import Credential
from .providers import create_provider
from .urls import normalize_base_url


def _credential_schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    defaults = defaults or {}
    return vol.Schema(
        {
            vol.Required(
                CONF_PROVIDER, default=defaults.get(CONF_PROVIDER, PROVIDER_GITHUB)
            ): vol.In(PROVIDERS),
            vol.Optional(
                CONF_BASE_URL, default=defaults.get(CONF_BASE_URL, "https://github.com")
            ): str,
            vol.Required(CONF_TOKEN, default=defaults.get(CONF_TOKEN, "")): str,
        }
    )


async def _validated_data(hass: Any, user_input: dict[str, Any]) -> dict[str, str]:
    provider = str(user_input[CONF_PROVIDER])
    token = str(user_input[CONF_TOKEN]).strip()
    if not token:
        raise AuthenticationError("Access token is required")
    value = str(user_input.get(CONF_BASE_URL) or "")
    base_url = normalize_base_url(provider, value)
    credential = Credential(
        subentry_id="validation",
        provider=provider,
        base_url=base_url,
        token=token,
    )
    await create_provider(async_get_clientsession(hass), credential).validate()
    return {CONF_PROVIDER: provider, CONF_BASE_URL: base_url, CONF_TOKEN: token}


class PrivateInstallerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Create the singleton controller and first credential subentry."""

    VERSION = 1
    MINOR_VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle initial setup."""
        await self.async_set_unique_id(CONTROLLER_UNIQUE_ID)
        self._abort_if_unique_id_configured()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                data = await _validated_data(self.hass, user_input)
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except InvalidURLError:
                errors["base"] = "invalid_url"
            except PrivateInstallerError:
                errors["base"] = "cannot_connect"
            else:
                subentry = ConfigSubentry(
                    data=MappingProxyType(data),
                    subentry_type=SUBENTRY_TYPE_CREDENTIAL,
                    title=data[CONF_BASE_URL],
                    unique_id=data[CONF_BASE_URL],
                )
                return self.async_create_entry(
                    title="Private Installer",
                    data={},
                    subentries=[subentry.as_dict()],
                )
        return self.async_show_form(
            step_id="user",
            data_schema=_credential_schema(user_input),
            errors=errors,
        )

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: config_entries.ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return the credential subentry flow."""
        return {SUBENTRY_TYPE_CREDENTIAL: CredentialSubentryFlow}


class CredentialSubentryFlow(ConfigSubentryFlow):
    """Add and reconfigure one domain credential."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a domain credential."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                data = await _validated_data(self.hass, user_input)
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except InvalidURLError:
                errors["base"] = "invalid_url"
            except PrivateInstallerError:
                errors["base"] = "cannot_connect"
            else:
                entry = self._async_get_config_entry(self.context["entry_id"])
                if any(item.unique_id == data[CONF_BASE_URL] for item in entry.subentries.values()):
                    return self.async_abort(reason="already_configured")
                return self.async_create_entry(
                    title=data[CONF_BASE_URL],
                    data=data,
                    unique_id=data[CONF_BASE_URL],
                )
        return self.async_show_form(
            step_id="user", data_schema=_credential_schema(user_input), errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Replace a credential token while keeping its domain identity."""
        entry = self._async_get_config_entry(self.context["entry_id"])
        subentry = self._get_reconfigure_subentry()
        defaults = dict(subentry.data)
        defaults[CONF_TOKEN] = ""
        errors: dict[str, str] = {}
        if user_input is not None:
            candidate = dict(user_input)
            candidate[CONF_PROVIDER] = subentry.data[CONF_PROVIDER]
            candidate[CONF_BASE_URL] = subentry.data[CONF_BASE_URL]
            try:
                data = await _validated_data(self.hass, candidate)
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except PrivateInstallerError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_and_abort(entry, subentry, data=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): str}),
            errors=errors,
            description_placeholders={"base_url": str(subentry.data[CONF_BASE_URL])},
        )
