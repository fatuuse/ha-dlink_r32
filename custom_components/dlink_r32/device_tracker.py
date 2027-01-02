"""Device tracker for clients of the D-Link R32."""

from __future__ import annotations

from homeassistant.components.device_tracker.entity import ScannerEntity
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import DlinkR32ConfigEntry, DlinkR32Coordinator
from .ids import parse_legacy_client_unique_id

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
    tracked = coordinator.clients.tracked_macs
    registry = er.async_get(hass)
    restored = [
        DlinkR32ClientTracker(coordinator, parsed[0], reg.original_name)
        for reg in er.async_entries_for_config_entry(registry, entry.entry_id)
        if reg.domain == Platform.DEVICE_TRACKER
        and (parsed := parse_legacy_client_unique_id(reg.unique_id)) is not None
        and parsed[1] is None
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
            and coordinator.clients.wants(mac, client)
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
    # No own name: the entity takes the name of the device it is linked to.
    _attr_name = None

    def __init__(
        self, coordinator: DlinkR32Coordinator, mac: str, name: str | None
    ) -> None:
        """Initialize the tracker."""
        super().__init__(coordinator)
        self.mac = mac
        # ScannerEntity uses the MAC as unique id; Home Assistant's tracker
        # handling relies on that, so trackers keep it (sensors are prefixed).
        self._connected = False
        self._ip: str | None = None
        self._hostname: str | None = coordinator.clients.names.get(mac) or name
        self._update_from_data()

    @property
    def entity_category(self) -> EntityCategory | None:
        """No category: ScannerEntity is diagnostic by default, but presence belongs
        with the sensors on the device page.
        """
        return None

    # HA's ScannerEntity declares device_info final (returning None), so mypy
    # refuses this override. The empty DeviceInfo() is falsy like None.
    @property  # type: ignore[misc]
    def device_info(self) -> DeviceInfo:
        """Empty on purpose: this tracker owns no device.

        Home Assistant then links it to the device another integration registers
        for the MAC address, if there is one. Home Assistant requires this to be
        set explicitly, so the empty DeviceInfo() is returned instead of None.
        """
        return DeviceInfo()

    @property
    def entity_registry_enabled_default(self) -> bool:
        """Trackers are created only for clients seen connected, so keep them on.

        ScannerEntity disables trackers whose MAC no other integration knows;
        it is a property there, so a class attribute would be ignored.
        """
        return True

    @callback
    def _update_from_data(self) -> None:
        self._connected = self.coordinator.client_is_home(self.mac)
        client = self.coordinator.data.clients.get(self.mac)
        if client is None:
            return
        self._ip = client.ip
        self._hostname = (
            client.name
            or self.coordinator.clients.names.get(self.mac)
            or self._hostname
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
