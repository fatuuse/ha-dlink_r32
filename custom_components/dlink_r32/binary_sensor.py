"""Binary sensors for the D-Link R32."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import DlinkR32ConfigEntry, DlinkR32Coordinator
from .entity import DlinkR32Entity

PARALLEL_UPDATES = 0

INTERNET = BinarySensorEntityDescription(
    key="internet",
    translation_key="internet",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DlinkR32ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up binary sensors."""
    async_add_entities([DlinkR32InternetSensor(entry.runtime_data, INTERNET)])


class DlinkR32InternetSensor(DlinkR32Entity, BinarySensorEntity):
    """Internet (WAN) connectivity."""

    def __init__(
        self,
        coordinator: DlinkR32Coordinator,
        description: BinarySensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._update_value()

    @callback
    def _update_value(self) -> None:
        self._attr_is_on = self.coordinator.data.wan.connected

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_value()
        super()._handle_coordinator_update()
