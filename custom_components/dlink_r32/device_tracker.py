"""Device tracker for clients of the D-Link R32."""

from __future__ import annotations

from homeassistant.components.device_tracker import ScannerEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import DlinkR32ConfigEntry, DlinkR32Coordinator
from .ids import client_unique_id, parse_client_unique_id

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DlinkR32ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up trackers for known clients and clients seen connected.

    Clients only in the router's history (offline) get no tracker until they
    connect, so long-gone devices do not clutter Home Assistant.
    """
    coordinator = entry.runtime_data
    tracked = coordinator.tracked_macs
    registry = er.async_get(hass)
    router = entry.unique_id or entry.entry_id
    restored = [
        DlinkR32ClientTracker(coordinator, parsed[0], reg.original_name)
        for reg in er.async_entries_for_config_entry(registry, entry.entry_id)
        if reg.domain == Platform.DEVICE_TRACKER
        and (parsed := parse_client_unique_id(router, reg.unique_id)) is not None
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
            and client.connected
            and coordinator.wants_client(mac, client)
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
    # The tracker is the device's main entity and takes the device name.
    _attr_name = None
    # ScannerEntity is disabled by default in newer Home Assistant versions.
    # Trackers are only created for clients seen connected, so keep them on.
    _attr_entity_registry_enabled_default = True

    def __init__(
        self, coordinator: DlinkR32Coordinator, mac: str, name: str | None
    ) -> None:
        """Initialize the tracker."""
        super().__init__(coordinator)
        self.mac = mac
        entry = coordinator.config_entry
        self._attr_unique_id = client_unique_id(entry.unique_id or entry.entry_id, mac)
        client = coordinator.data.clients.get(mac)
        known = coordinator.client_names.get(mac)
        device_name = (client.name if client else None) or known or name or mac
        # Same device as the client sensors, matched by MAC (required by HA).
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_NETWORK_MAC, mac)},
            name=device_name,
        )
        self._connected = False
        self._ip: str | None = None
        self._hostname: str | None = known or name
        self._update_from_data()

    @callback
    def _update_from_data(self) -> None:
        self._connected = self.coordinator.client_is_home(self.mac)
        client = self.coordinator.data.clients.get(self.mac)
        if client is None:
            return
        self._ip = client.ip
        self._hostname = (
            client.name or self.coordinator.client_names.get(self.mac) or self._hostname
        )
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
    def unique_id(self) -> str | None:
        """Return the prefixed unique id.

        ScannerEntity otherwise uses the bare MAC, which ignores _attr_unique_id.
        """
        return self._attr_unique_id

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
