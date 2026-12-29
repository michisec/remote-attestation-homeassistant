"""Common base: attaches the entities to the existing ESPHome device."""

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import AttestationCoordinator, CheckResult


class AttestationEntity(CoordinatorEntity[AttestationCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: AttestationCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.subentry_id}_{key}"
        self.device_entry = dr.async_get(coordinator.hass).async_get(coordinator.device_id)

    @property
    def available(self) -> bool:
        return True  # "no response" is a state that should be visible too

    @property
    def result(self) -> CheckResult | None:
        return self.coordinator.data
