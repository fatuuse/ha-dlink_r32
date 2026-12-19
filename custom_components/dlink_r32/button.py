"""Buttons for the D-Link R32."""

from __future__ import annotations

from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import DlinkR32ConfigEntry, DlinkR32Coordinator
from .entity import DlinkR32Entity

PARALLEL_UPDATES = 1

REBOOT = ButtonEntityDescription(
    key="reboot",
    device_class=ButtonDeviceClass.RESTART,
    entity_category=EntityCategory.CONFIG,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DlinkR32ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up buttons."""
    async_add_entities([DlinkR32RebootButton(entry.runtime_data, REBOOT)])


class DlinkR32RebootButton(DlinkR32Entity, ButtonEntity):
    """Reboot the router."""

    def __init__(
        self, coordinator: DlinkR32Coordinator, description: ButtonEntityDescription
    ) -> None:
        """Initialize the button."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        """Reboot via the coordinator."""
        await self.coordinator.async_reboot()
