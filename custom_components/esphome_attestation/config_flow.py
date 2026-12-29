"""Setup: address of the verifier, and the ESPHome devices it checks.

A verifier is an entry, each device a subentry of it. Devices with "attestation:" announce themselves
via mDNS, see the manifest.
"""

from types import MappingProxyType
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentry,
    ConfigSubentryData,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_DEVICE_ID, CONF_URL
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    ConfigEntrySelector,
    ConfigEntrySelectorConfig,
    DeviceFilterSelectorConfig,
    DeviceSelector,
    DeviceSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .const import CONF_INTERVAL, CONF_NODE, CONF_VERIFIER, DEFAULT_INTERVAL, DOMAIN, SUBENTRY_DEVICE
from .coordinator import action_name
from .verifier import NotRegisteredError, VerifierClient, VerifierError, normalize_url

VERIFIER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_URL): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
        vol.Required(CONF_INTERVAL, default=DEFAULT_INTERVAL): NumberSelector(
            NumberSelectorConfig(min=1, max=1440, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="min")
        ),
    }
)
DEVICE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_DEVICE_ID): DeviceSelector(
            DeviceSelectorConfig(filter=DeviceFilterSelectorConfig(integration="esphome"))
        )
    }
)


@callback
def _node_name(hass: HomeAssistant, device_id: str) -> str | None:
    """ESPHome name for a device from the registry."""
    device = dr.async_get(hass).async_get(device_id)
    entry = hass.config_entries.async_get_entry(device.config_entry_id) if device else None
    return entry.data.get("device_name") if entry and entry.domain == "esphome" else None


@callback
def _device_by_mac(hass: HomeAssistant, mac: str) -> str | None:
    """Device that the ESPHome integration has set up for this MAC address."""
    if entry := hass.config_entries.async_entry_for_domain_unique_id("esphome", mac):
        for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
            if (dr.CONNECTION_NETWORK_MAC, mac) in device.connections:
                return device.id
    return None


@callback
def _verifiers(hass: HomeAssistant) -> list[ConfigEntry]:
    return [entry for entry in hass.config_entries.async_entries(DOMAIN) if entry.source != SOURCE_IGNORE]


@callback
def _is_configured(hass: HomeAssistant, device_id: str) -> bool:
    return any(sub.unique_id == device_id for entry in _verifiers(hass) for sub in entry.subentries.values())


def _options(user_input: dict[str, Any]) -> dict[str, Any]:
    return {CONF_URL: normalize_url(user_input[CONF_URL]), CONF_INTERVAL: int(user_input[CONF_INTERVAL])}


async def _check_verifier(hass: HomeAssistant, url: str) -> dict[str, str]:
    """Returns the errors for the form."""
    if not url.startswith(("http://", "https://")):
        return {"base": "invalid_url"}
    try:
        await VerifierClient(async_get_clientsession(hass), url).ping()
    except VerifierError:
        return {"base": "cannot_connect"}
    return {}


async def _check_device(hass: HomeAssistant, device_id: str, url: str) -> dict[str, str]:
    """Returns the errors for the form."""
    node = _node_name(hass, device_id)
    if node is None or not hass.services.has_service("esphome", action_name(node)):
        return {"base": "no_attestation"}
    try:
        await VerifierClient(async_get_clientsession(hass), url).challenge(node)
    except NotRegisteredError:
        return {"base": "not_registered"}
    except VerifierError:
        return {"base": "cannot_connect"}
    return {}


@callback
def _device(hass: HomeAssistant, device_id: str) -> ConfigSubentryData:
    node = _node_name(hass, device_id)
    return ConfigSubentryData(
        data={CONF_DEVICE_ID: device_id, CONF_NODE: node},
        subentry_type=SUBENTRY_DEVICE,
        title=node,
        unique_id=device_id,
    )


class AttestationConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 2
    _mac: str

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Adds a verifier. Its devices follow as subentries."""
        errors: dict[str, str] = {}
        if user_input is not None:
            options = _options(user_input)
            self._async_abort_entries_match({CONF_URL: options[CONF_URL]})
            if not (errors := await _check_verifier(self.hass, options[CONF_URL])):
                return self.async_create_entry(title=options[CONF_URL], data={}, options=options)
        schema = self.add_suggested_values_to_schema(VERIFIER_SCHEMA, user_input)
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        if not (mac := discovery_info.properties.get("mac")):
            return self.async_abort(reason="no_mac")
        self._mac = dr.format_mac(mac)
        # The device may not be in the registry yet, so the flow is identified by the MAC address.
        # Only an ignored flow leaves an entry with it.
        await self.async_set_unique_id(self._mac)
        self._abort_if_unique_id_configured()
        self._abort_if_device_configured()
        self.context["title_placeholders"] = {"name": discovery_info.name.split(".")[0]}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Adds the device to a verifier that is already set up."""
        self._abort_if_device_configured()
        verifiers = {entry.entry_id: entry for entry in _verifiers(self.hass) if not entry.disabled_by}
        if not verifiers:
            return await self.async_step_discovery_verifier()
        errors: dict[str, str] = {}
        if user_input is not None:
            verifier = verifiers.get(user_input.get(CONF_VERIFIER, next(iter(verifiers))))
            if verifier is None:
                errors = {"base": "verifier_removed"}
            elif not (errors := await self._check_discovered(verifier.options[CONF_URL])):
                return self._add_to(verifier)
        fields = {}
        if len(verifiers) > 1:
            selector = ConfigEntrySelector(ConfigEntrySelectorConfig(integration=DOMAIN))
            fields[vol.Required(CONF_VERIFIER, default=next(iter(verifiers)))] = selector
        return self.async_show_form(
            step_id="discovery_confirm",
            data_schema=vol.Schema(fields),
            description_placeholders=self.context["title_placeholders"],
            errors=errors,
        )

    async def async_step_discovery_verifier(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Adds the device together with the first verifier."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._abort_if_device_configured()
            options = _options(user_input)
            if not (errors := await _check_verifier(self.hass, options[CONF_URL])) and not (
                errors := await self._check_discovered(options[CONF_URL])
            ):
                # Another dialog may have added the verifier while this one was open.
                for entry in _verifiers(self.hass):
                    if entry.options[CONF_URL] == options[CONF_URL]:
                        return self._add_to(entry)
                device = _device(self.hass, _device_by_mac(self.hass, self._mac))
                await self.async_set_unique_id(None)  # the entry is the verifier, not this device
                return self.async_create_entry(
                    title=options[CONF_URL], data={}, options=options, subentries=[device]
                )
        return self.async_show_form(
            step_id="discovery_verifier",
            data_schema=self.add_suggested_values_to_schema(VERIFIER_SCHEMA, user_input),
            description_placeholders=self.context["title_placeholders"],
            errors=errors,
        )

    @callback
    def _abort_if_device_configured(self) -> None:
        if (device_id := _device_by_mac(self.hass, self._mac)) and _is_configured(self.hass, device_id):
            raise AbortFlow("already_configured")

    async def _check_discovered(self, url: str) -> dict[str, str]:
        if (device_id := _device_by_mac(self.hass, self._mac)) is None:
            return {"base": "not_in_esphome"}
        return await _check_device(self.hass, device_id, url)

    @callback
    def _add_to(self, verifier: ConfigEntry) -> ConfigFlowResult:
        device = _device(self.hass, _device_by_mac(self.hass, self._mac))
        subentry = ConfigSubentry(**{**device, "data": MappingProxyType(device["data"])})
        self.hass.config_entries.async_add_subentry(verifier, subentry)
        # A flow for an entry cannot end with a new subentry, only with this message.
        return self.async_abort(reason="device_added", description_placeholders=self.context["title_placeholders"])

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return VerifierOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_DEVICE: DeviceSubentryFlow}


class VerifierOptionsFlow(OptionsFlow):
    """Address and interval, for all devices of the verifier."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self.config_entry
        if user_input is not None:
            options = _options(user_input)
            self._async_abort_entries_match({CONF_URL: options[CONF_URL]})
            if not (errors := await _check_verifier(self.hass, options[CONF_URL])):
                # Keeps a title that the user has chosen. In one step, so that the entry only reloads once.
                title = options[CONF_URL] if entry.title == entry.options[CONF_URL] else entry.title
                self.hass.config_entries.async_update_entry(entry, title=title, options=options)
                return self.async_create_entry(data=options)
        schema = self.add_suggested_values_to_schema(VERIFIER_SCHEMA, user_input or entry.options)
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)


class DeviceSubentryFlow(ConfigSubentryFlow):
    """Adds a device by hand."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            device_id = user_input[CONF_DEVICE_ID]
            if _is_configured(self.hass, device_id):
                return self.async_abort(reason="already_configured")
            if not (errors := await _check_device(self.hass, device_id, self._get_entry().options[CONF_URL])):
                device = _device(self.hass, device_id)
                return self.async_create_entry(title=device["title"], data=device["data"], unique_id=device_id)
        schema = self.add_suggested_values_to_schema(DEVICE_SCHEMA, user_input)
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)
