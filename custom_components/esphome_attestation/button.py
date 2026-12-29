"""Check right now."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AttestationConfigEntry
from .entity import AttestationEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: AttestationConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    for subentry_id, coordinator in entry.runtime_data.items():
        async_add_entities([CheckButton(coordinator, "check_now")], config_subentry_id=subentry_id)


class CheckButton(AttestationEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    async def async_press(self) -> None:
        await self.coordinator.async_refresh()
