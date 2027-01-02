"""Buttons for the D-Link R32."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.components.button.const import ButtonDeviceClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import DlinkR32ConfigEntry, DlinkR32Coordinator
from .entity import DlinkR32Entity
from .permissions import async_require_admin

PARALLEL_UPDATES = 1

REBOOT = ButtonEntityDescription(
    key="reboot",
    device_class=ButtonDeviceClass.RESTART,
    entity_category=EntityCategory.CONFIG,
)

# No entity category: shown under "Controls" on the device page.
REFRESH = ButtonEntityDescription(key="refresh", translation_key="refresh")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DlinkR32ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up buttons."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            DlinkR32RefreshButton(coordinator, REFRESH),
            DlinkR32RebootButton(coordinator, REBOOT),
        ]
    )


class DlinkR32RefreshButton(DlinkR32Entity, ButtonEntity):
    """Fetch clients and statistics from the router now."""

    def __init__(
        self, coordinator: DlinkR32Coordinator, description: ButtonEntityDescription
    ) -> None:
        """Initialize the button."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        """Request a refresh (presses close together are merged)."""
        await self.coordinator.async_request_refresh()


class DlinkR32RebootButton(DlinkR32Entity, ButtonEntity):
    """Reboot the router."""

    def __init__(
        self, coordinator: DlinkR32Coordinator, description: ButtonEntityDescription
    ) -> None:
        """Initialize the button."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        """Reboot via the coordinator (admins and automations only)."""
        await async_require_admin(self.hass, self._context)
        await self.coordinator.async_reboot()
