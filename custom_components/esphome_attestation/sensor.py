"""Status with reason and time of the last check."""

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AttestationConfigEntry, Status
from .entity import AttestationEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: AttestationConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    for subentry_id, coordinator in entry.runtime_data.items():
        entities = [StatusSensor(coordinator, "status"), LastCheckSensor(coordinator, "last_check")]
        async_add_entities(entities, config_subentry_id=subentry_id)


class StatusSensor(AttestationEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [status.value for status in Status]

    @property
    def native_value(self) -> str | None:
        return self.result and self.result.status.value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.result is None:
            return None
        return {
            "reason": "; ".join(self.result.reasons),
            "reason_codes": self.result.codes,
            "firmware_version": self.result.version,
        }


class LastCheckSensor(AttestationEntity, SensorEntity):
    """Last completed check. Stays as it is when the device stops answering."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> datetime | None:
        return self.result and self.result.verified_at
