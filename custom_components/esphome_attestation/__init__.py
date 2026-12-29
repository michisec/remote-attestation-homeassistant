"""Remote attestation for ESPHome devices.

An entry stands for a verifier. Each of its subentries is a device that this verifier checks.
"""

from homeassistant.config_entries import SOURCE_IGNORE, ConfigSubentry
from homeassistant.const import CONF_URL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType

from .const import CONF_INTERVAL, DOMAIN, SUBENTRY_DEVICE
from .coordinator import AttestationConfigEntry, AttestationCoordinator
from .verifier import normalize_url

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    await _merge_old_entries(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AttestationConfigEntry) -> bool:
    entry.runtime_data = {
        subentry.subentry_id: AttestationCoordinator(hass, entry, subentry)
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_DEVICE
    }
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # When Home Assistant starts, the devices are not connected yet. Until the first check
    # the state is unknown, not the one from before the restart.
    for coordinator in entry.runtime_data.values():
        entry.async_on_unload(async_at_started(hass, coordinator.async_first_check))
    # Also called when a device is added or removed.
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AttestationConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _reload(hass: HomeAssistant, entry: AttestationConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def _merge_old_entries(hass: HomeAssistant) -> None:
    """Before this repository was public, every device had an entry of its own with the address of the verifier.

    The first entry of each verifier stays and takes over the devices of the others. Disabled entries
    are only merged with each other, otherwise their devices would be checked again.
    """
    registry = er.async_get(hass)
    verifiers: dict[tuple, AttestationConfigEntry] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.version != 1 or entry.source == SOURCE_IGNORE:
            continue
        url, interval = normalize_url(entry.options[CONF_URL]), entry.options[CONF_INTERVAL]
        # The unique IDs of the entities start with the ID of the old entry. Kept as the ID of the subentry, they
        # do not change, and neither do the names and the history of the entities.
        device = ConfigSubentry(
            data=entry.data,
            subentry_id=entry.entry_id,
            subentry_type=SUBENTRY_DEVICE,
            title=entry.title,
            unique_id=entry.unique_id,
        )
        parent = verifiers.setdefault((url, entry.disabled_by), entry)
        hass.config_entries.async_add_subentry(parent, device)
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
            if entity.config_subentry_id is None:
                registry.async_update_entity(
                    entity.entity_id, config_entry_id=parent.entry_id, config_subentry_id=device.subentry_id
                )
        if parent is entry:
            hass.config_entries.async_update_entry(
                entry, title=url, unique_id=None, data={}, options={CONF_URL: url, CONF_INTERVAL: interval}, version=2
            )
        else:
            # No device may be checked less often than before.
            shortest = min(interval, parent.options[CONF_INTERVAL])
            hass.config_entries.async_update_entry(parent, options={**parent.options, CONF_INTERVAL: shortest})
            await hass.config_entries.async_remove(entry.entry_id)
