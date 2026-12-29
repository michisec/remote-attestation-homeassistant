"""Trusted: yes or no."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AttestationConfigEntry, Status
from .entity import AttestationEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: AttestationConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    for subentry_id, coordinator in entry.runtime_data.items():
        async_add_entities([TrustedSensor(coordinator, "trusted")], config_subentry_id=subentry_id)


class TrustedSensor(AttestationEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool | None:
        """Only an explicit 'trusted' counts. None means: never checked."""
        return None if self.result is None else self.result.status is Status.TRUSTED
