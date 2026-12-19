"""Device tracker for clients of the D-Link R32."""

from __future__ import annotations

from homeassistant.components.device_tracker import ScannerEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import DlinkR32ConfigEntry, DlinkR32Coordinator

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DlinkR32ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up trackers for known and newly seen clients."""
    coordinator = entry.runtime_data
    tracked: set[str] = set()
    registry = er.async_get(hass)
    restored = [
        DlinkR32ClientTracker(coordinator, reg.unique_id, reg.original_name)
        for reg in er.async_entries_for_config_entry(registry, entry.entry_id)
        if reg.domain == Platform.DEVICE_TRACKER
    ]
    tracked.update(entity.mac for entity in restored)
    if restored:
        async_add_entities(restored)

    @callback
    def _async_add_new() -> None:
        new = [
            DlinkR32ClientTracker(coordinator, mac, client.name)
            for mac, client in coordinator.data.clients.items()
            if mac not in tracked
        ]
        if not new:
            return
        tracked.update(entity.mac for entity in new)
        async_add_entities(new)

    _async_add_new()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new))


class DlinkR32ClientTracker(CoordinatorEntity[DlinkR32Coordinator], ScannerEntity):
    """A client seen by the router."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: DlinkR32Coordinator, mac: str, name: str | None
    ) -> None:
        """Initialize the tracker."""
        super().__init__(coordinator)
        self.mac = mac
        self._attr_unique_id = mac
        self._attr_name = name or mac
        self._connected = False
        self._ip: str | None = None
        self._hostname: str | None = name
        self._update_from_data()

    @callback
    def _update_from_data(self) -> None:
        client = self.coordinator.data.clients.get(self.mac)
        if client is None:
            self._connected = False
            return
        self._connected = client.connected
        self._ip = client.ip
        self._hostname = client.name
        self._attr_extra_state_attributes = {
            "connection": client.connection.value,
            "signal_strength": client.signal,
            "blocked": client.blocked,
        }

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_from_data()
        super()._handle_coordinator_update()

    @property
    def is_connected(self) -> bool:
        """Return whether the client is connected."""
        return self._connected

    @property
    def mac_address(self) -> str:
        """Return the client MAC."""
        return self.mac

    @property
    def ip_address(self) -> str | None:
        """Return the client IP."""
        return self._ip

    @property
    def hostname(self) -> str | None:
        """Return the client name."""
        return self._hostname
