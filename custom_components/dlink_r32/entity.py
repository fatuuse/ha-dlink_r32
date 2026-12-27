"""Base entities for the D-Link R32."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.core import callback
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEFAULT_TITLE, DOMAIN, MANUFACTURER
from .coordinator import DlinkR32ConfigEntry, DlinkR32Coordinator
from .ids import client_unique_id
from .models import RouterClient


class DlinkR32Entity(CoordinatorEntity[DlinkR32Coordinator]):
    """Entity attached to the router device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: DlinkR32Coordinator, key: str) -> None:
        """Set unique id and device info."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        base_id = entry.unique_id or entry.entry_id
        device = coordinator.data.device
        self._attr_unique_id = f"{base_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, base_id)},
            connections=(
                {(CONNECTION_NETWORK_MAC, device.mac)} if device.mac else set()
            ),
            manufacturer=MANUFACTURER,
            model=device.model,
            # Fixed name, independent of the config entry title.
            name=f"{MANUFACTURER} {device.model}" if device.model else DEFAULT_TITLE,
            sw_version=device.firmware,
            hw_version=device.hardware,
            configuration_url=coordinator.api.configuration_url,
        )


class DlinkR32ClientEntity(CoordinatorEntity[DlinkR32Coordinator]):
    """Entity attached to a client device (matched by MAC)."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: DlinkR32Coordinator, mac: str, key: str | None
    ) -> None:
        """Set unique id and client device info."""
        super().__init__(coordinator)
        self.mac = mac
        client = coordinator.data.clients.get(mac)
        name = (
            (client.name if client else None)
            or coordinator.clients.names.get(mac)
            or mac
        )
        entry = coordinator.config_entry
        router = entry.unique_id or entry.entry_id
        self._attr_unique_id = client_unique_id(router, mac, key)
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_NETWORK_MAC, mac)},
            name=name,
        )
        self._present = client is not None

    @property
    def client(self) -> RouterClient | None:
        """Current client data."""
        return self.coordinator.data.clients.get(self.mac)

    @property
    def available(self) -> bool:
        """Unavailable when the router no longer lists the client."""
        return super().available and self._present


@callback
def async_add_new_clients(
    coordinator: DlinkR32Coordinator,
    entry: DlinkR32ConfigEntry,
    create: Callable[[list[str]], None],
    known: set[str],
    only_connected: bool = False,
) -> None:
    """Call create() with MACs not seen before, now and after each refresh.

    With only_connected, a client is added the first time it is connected, so
    long-gone clients in the router's history get no entities. Clients without
    a name are skipped when the track-unknown option is off.
    """

    @callback
    def _check() -> None:
        new = [
            mac
            for mac, client in coordinator.data.clients.items()
            if mac not in known
            and (client.connected or not only_connected)
            and coordinator.clients.wants(mac, client)
        ]
        if new:
            known.update(new)
            create(new)

    _check()
    entry.async_on_unload(coordinator.async_add_listener(_check))
