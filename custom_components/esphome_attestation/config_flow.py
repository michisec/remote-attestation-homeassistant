"""Setup: address of the verifier, and the ESPHome devices it checks.

A verifier is an entry, each device a subentry of it. Devices with "attestation:" announce themselves
via mDNS, see the manifest.
"""

from types import MappingProxyType
from typing import Any

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    ConfigEntry,
    ConfigEntryState,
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
    BooleanSelector,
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
import voluptuous as vol

from .const import (
    CONF_ADMIN_TOKEN,
    CONF_INTERVAL,
    CONF_NODE,
    CONF_REPLACE,
    CONF_VERIFIER,
    DEFAULT_INTERVAL,
    DOMAIN,
    SUBENTRY_DEVICE,
)
from .coordinator import DeviceError, action_name, ask_identity, ask_token
from .verifier import (
    AlreadyRegisteredError,
    NotRegisteredError,
    RefusedError,
    VerifierClient,
    VerifierError,
    WrongTokenError,
    normalize_url,
)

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

# The token allows any firmware for any device. So it is asked for every time and never stored.
ENROLL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_ADMIN_TOKEN): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="off")
        )
    }
)
# Not shown as an error, the dialog continues with the step "enroll".
NOT_ENROLLED = {"base": "not_enrolled"}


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
    client = VerifierClient(async_get_clientsession(hass), url)
    try:
        try:
            await client.challenge(node)
        except NotRegisteredError:
            return NOT_ENROLLED if await client.can_enroll() else {"base": "not_registered"}
    except VerifierError:
        return {"base": "cannot_connect"}
    return {}


async def _enroll(
    hass: HomeAssistant, device_id: str, node: str, url: str, admin_token: str, replace: bool = False
) -> tuple[dict[str, str], str]:
    """Registers the device and allows the firmware it runs. Returns the errors for the form and the reason.

    Can be repeated: what is already registered stays as it is.
    """
    client = VerifierClient(async_get_clientsession(hass), url)
    device = dr.async_get(hass).async_get(device_id)
    version = (device and device.sw_version) or ""
    try:
        identity, interval_max = await ask_identity(hass, device_id, node)
        await client.enroll(admin_token, node, identity, replace)
        token = await ask_token(hass, device_id, node, await client.challenge(node))
        await client.allow_firmware(admin_token, node, token, version, interval_max)
    except DeviceError as err:
        return {"base": "no_response"}, str(err)
    except WrongTokenError:
        return {CONF_ADMIN_TOKEN: "wrong_token"}, ""
    except AlreadyRegisteredError:
        return {"base": "already_registered"}, ""
    except RefusedError as err:
        return {"base": "refused"}, str(err)
    except VerifierError:
        return {"base": "cannot_connect"}, ""
    return {}, ""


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
    # Only for the step "enroll": what the device is added to afterwards
    _options: dict[str, Any]
    _verifier_id: str | None  # ID of an entry, None for a new one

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
            elif errors is NOT_ENROLLED:
                self._options, self._verifier_id = dict(verifier.options), verifier.entry_id
                return await self.async_step_enroll()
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
                return await self._add_with_verifier(options)
            if errors is NOT_ENROLLED:
                self._options, self._verifier_id = options, None
                return await self.async_step_enroll()
        return self.async_show_form(
            step_id="discovery_verifier",
            data_schema=self.add_suggested_values_to_schema(VERIFIER_SCHEMA, user_input),
            description_placeholders=self.context["title_placeholders"],
            errors=errors,
        )

    async def async_step_enroll(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Registers the device with the verifier, then adds it."""
        self._abort_if_device_configured()
        errors: dict[str, str] = {}
        reason = ""
        if user_input is not None:
            if (device_id := _device_by_mac(self.hass, self._mac)) is None:
                errors = {"base": "not_in_esphome"}
            else:
                node, url = _node_name(self.hass, device_id), self._options[CONF_URL]
                errors, reason = await _enroll(self.hass, device_id, node, url, user_input[CONF_ADMIN_TOKEN].strip())
            if not errors:
                self._abort_if_device_configured()
                if self._verifier_id is None:
                    return await self._add_with_verifier(self._options)
                if verifier := self.hass.config_entries.async_get_entry(self._verifier_id):
                    return self._add_to(verifier)
                return await self.async_step_discovery_confirm()  # the verifier was removed meanwhile
        return self.async_show_form(
            step_id="enroll",
            data_schema=ENROLL_SCHEMA,
            description_placeholders={**self.context["title_placeholders"], "reason": reason},
            errors=errors,
        )

    async def _add_with_verifier(self, options: dict[str, Any]) -> ConfigFlowResult:
        # Another dialog may have added the verifier while this one was open.
        for entry in _verifiers(self.hass):
            if entry.options[CONF_URL] == options[CONF_URL]:
                return self._add_to(entry)
        device = _device(self.hass, _device_by_mac(self.hass, self._mac))
        await self.async_set_unique_id(None)  # the entry is the verifier, not this device
        return self.async_create_entry(title=options[CONF_URL], data={}, options=options, subentries=[device])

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
    """Adds a device by hand, or enrolls it again."""

    _device_id: str
    _key_changed = False

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._device_id = user_input[CONF_DEVICE_ID]
            if _is_configured(self.hass, self._device_id):
                return self.async_abort(reason="already_configured")
            if not (errors := await _check_device(self.hass, self._device_id, self._get_entry().options[CONF_URL])):
                return self._add()
            if errors is NOT_ENROLLED:
                return await self.async_step_enroll()
        schema = self.add_suggested_values_to_schema(DEVICE_SCHEMA, user_input)
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_enroll(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Registers the device with the verifier, then adds it."""
        errors: dict[str, str] = {}
        reason = ""
        node = _node_name(self.hass, self._device_id)
        if user_input is not None:
            if node is None:
                errors = {"base": "no_attestation"}
            else:
                url, admin_token = self._get_entry().options[CONF_URL], user_input[CONF_ADMIN_TOKEN].strip()
                errors, reason = await _enroll(self.hass, self._device_id, node, url, admin_token)
            if not errors:
                if _is_configured(self.hass, self._device_id):
                    return self.async_abort(reason="already_configured")
                return self._add()
        return self.async_show_form(
            step_id="enroll",
            data_schema=ENROLL_SCHEMA,
            description_placeholders={"name": node or "", "reason": reason},
            errors=errors,
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Enrolls a device again: after new firmware, or with a new key after its flash was erased."""
        entry, subentry = self._get_entry(), self._get_reconfigure_subentry()
        node, url = subentry.data[CONF_NODE], entry.options[CONF_URL]
        errors: dict[str, str] = {}
        reason = ""
        if user_input is None:
            try:
                if not await VerifierClient(async_get_clientsession(self.hass), url).can_enroll():
                    return self.async_abort(reason="verifier_too_old")
            except VerifierError:
                return self.async_abort(reason="cannot_connect")
        else:
            replace = user_input.get(CONF_REPLACE, False)
            errors, reason = await _enroll(
                self.hass, subentry.data[CONF_DEVICE_ID], node, url, user_input[CONF_ADMIN_TOKEN].strip(), replace
            )
            if not errors:
                if entry.state is ConfigEntryState.LOADED:
                    await entry.runtime_data[subentry.subentry_id].async_refresh()
                return self.async_abort(reason="reconfigure_successful")
            if errors == {"base": "already_registered"} and not replace:
                self._key_changed = True  # a new key is only accepted after a confirmation
                errors = {"base": "key_changed"}
        schema = ENROLL_SCHEMA
        if self._key_changed:
            schema = schema.extend({vol.Required(CONF_REPLACE, default=False): BooleanSelector()})
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=schema,
            description_placeholders={"name": node, "reason": reason},
            errors=errors,
        )

    @callback
    def _add(self) -> SubentryFlowResult:
        device = _device(self.hass, self._device_id)
        return self.async_create_entry(title=device["title"], data=device["data"], unique_id=self._device_id)
