"""Sensors for the D-Link R32: router, traffic and per-client."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    Platform,
    UnitOfDataRate,
    UnitOfInformation,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .coordinator import DlinkR32ConfigEntry, DlinkR32Coordinator
from .entity import DlinkR32ClientEntity, DlinkR32Entity, async_add_new_clients
from .ids import parse_client_unique_id
from .models import (
    ClientConnection,
    InterfaceStats,
    RouterClient,
    RouterData,
    RouterInterface,
)

PARALLEL_UPDATES = 0

INTERFACE_LABELS: dict[RouterInterface, str] = {
    RouterInterface.WAN: "WAN",
    RouterInterface.LAN: "LAN",
    RouterInterface.WLAN_2_4: "2.4 GHz",
    RouterInterface.WLAN_5: "5 GHz",
}


@dataclass(frozen=True, kw_only=True)
class DlinkR32SensorDescription(SensorEntityDescription):
    """Router sensor description."""

    value_fn: Callable[[RouterData], StateType | object]


@dataclass(frozen=True, kw_only=True)
class DlinkR32InterfaceSensorDescription(SensorEntityDescription):
    """Interface traffic sensor description."""

    value_fn: Callable[[InterfaceStats], StateType]
    wan_only: bool = False


@dataclass(frozen=True, kw_only=True)
class DlinkR32ClientSensorDescription(SensorEntityDescription):
    """Client sensor description."""

    value_fn: Callable[[RouterClient], StateType | object]


ROUTER_SENSORS: tuple[DlinkR32SensorDescription, ...] = (
    DlinkR32SensorDescription(
        key="connected_clients",
        translation_key="connected_clients",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.connected_clients,
    ),
    DlinkR32SensorDescription(
        key="wifi_2_4_clients",
        translation_key="wifi_2_4_clients",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.wifi_2_4_clients,
    ),
    DlinkR32SensorDescription(
        key="wifi_5_clients",
        translation_key="wifi_5_clients",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.wifi_5_clients,
    ),
    DlinkR32SensorDescription(
        key="lan_clients",
        translation_key="lan_clients",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.lan_clients,
    ),
    DlinkR32SensorDescription(
        key="wan_status",
        translation_key="wan_status",
        value_fn=lambda data: data.wan.status,
    ),
    DlinkR32SensorDescription(
        key="internet_connected_since",
        translation_key="internet_connected_since",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: data.wan.connected_since,
    ),
    DlinkR32SensorDescription(
        key="wan_ip",
        translation_key="wan_ip",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda data: data.wan.ip,
    ),
    DlinkR32SensorDescription(
        key="firmware",
        translation_key="firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.device.firmware,
    ),
)

INTERFACE_SENSORS: tuple[DlinkR32InterfaceSensorDescription, ...] = (
    DlinkR32InterfaceSensorDescription(
        key="tx_rate",
        translation_key="tx_rate",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda stats: stats.tx_rate,
    ),
    DlinkR32InterfaceSensorDescription(
        key="rx_rate",
        translation_key="rx_rate",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda stats: stats.rx_rate,
    ),
    DlinkR32InterfaceSensorDescription(
        key="sent",
        translation_key="sent",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=2,
        value_fn=lambda stats: stats.sent,
    ),
    DlinkR32InterfaceSensorDescription(
        key="received",
        translation_key="received",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=2,
        value_fn=lambda stats: stats.received,
    ),
    DlinkR32InterfaceSensorDescription(
        key="errors",
        translation_key="errors",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda stats: stats.errors,
    ),
    DlinkR32InterfaceSensorDescription(
        key="sessions",
        translation_key="sessions",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        wan_only=True,
        value_fn=lambda stats: stats.sessions,
    ),
)

CLIENT_SENSORS: tuple[DlinkR32ClientSensorDescription, ...] = (
    DlinkR32ClientSensorDescription(
        key="signal_strength",
        translation_key="signal_strength",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        # No value while disconnected, so the icon shows the alert variant.
        value_fn=lambda client: client.signal if client.connected else None,
    ),
    DlinkR32ClientSensorDescription(
        key="connection",
        translation_key="connection",
        device_class=SensorDeviceClass.ENUM,
        options=[connection.value for connection in ClientConnection],
        entity_registry_enabled_default=False,
        value_fn=lambda client: client.connection.value,
    ),
    DlinkR32ClientSensorDescription(
        key="last_seen",
        translation_key="last_seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_registry_enabled_default=False,
        value_fn=lambda client: client.last_seen,
    ),
    DlinkR32ClientSensorDescription(
        key="ip_address",
        translation_key="ip_address",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda client: client.ip,
    ),
    DlinkR32ClientSensorDescription(
        key="active_flows",
        translation_key="active_flows",
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        # Unknown unless both counters are present (no partial sums).
        value_fn=lambda client: (
            None
            if client.tcp_flows is None or client.udp_flows is None
            else client.tcp_flows + client.udp_flows
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DlinkR32ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up router, traffic and client sensors."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        DlinkR32Sensor(coordinator, description) for description in ROUTER_SENSORS
    ]
    entities.extend(
        DlinkR32InterfaceSensor(coordinator, interface, description)
        for interface in coordinator.data.interfaces
        for description in INTERFACE_SENSORS
        if interface is RouterInterface.WAN or not description.wan_only
    )
    async_add_entities(entities)

    @callback
    def _create(macs: list[str]) -> None:
        async_add_entities(
            DlinkR32ClientSensor(coordinator, mac, description)
            for mac in macs
            for description in CLIENT_SENSORS
        )

    known = coordinator.clients.sensor_macs
    router = entry.unique_id or entry.entry_id
    restored = {
        parsed[0]
        for reg in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if reg.domain == Platform.SENSOR
        and (parsed := parse_client_unique_id(router, reg.unique_id)) is not None
        and parsed[1] is not None
    }
    known.update(restored)
    if restored:
        _create(sorted(restored))
    async_add_new_clients(coordinator, entry, _create, known, only_connected=True)


class DlinkR32Sensor(DlinkR32Entity, SensorEntity):
    """Router sensor."""

    entity_description: DlinkR32SensorDescription

    def __init__(
        self,
        coordinator: DlinkR32Coordinator,
        description: DlinkR32SensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._update_value()

    @callback
    def _update_value(self) -> None:
        self._attr_native_value = self.entity_description.value_fn(  # type: ignore[assignment]
            self.coordinator.data
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_value()
        super()._handle_coordinator_update()


class DlinkR32InterfaceSensor(DlinkR32Entity, SensorEntity):
    """Traffic sensor for one interface."""

    entity_description: DlinkR32InterfaceSensorDescription

    def __init__(
        self,
        coordinator: DlinkR32Coordinator,
        interface: RouterInterface,
        description: DlinkR32InterfaceSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, f"{interface}_{description.key}")
        self.entity_description = description
        self._interface = interface
        self._attr_translation_placeholders = {"interface": INTERFACE_LABELS[interface]}
        self._update_value()

    @callback
    def _update_value(self) -> None:
        stats = self.coordinator.data.interfaces.get(self._interface)
        self._attr_native_value = (
            None if stats is None else self.entity_description.value_fn(stats)
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_value()
        super()._handle_coordinator_update()


class DlinkR32ClientSensor(DlinkR32ClientEntity, SensorEntity):
    """Sensor for one client."""

    entity_description: DlinkR32ClientSensorDescription

    def __init__(
        self,
        coordinator: DlinkR32Coordinator,
        mac: str,
        description: DlinkR32ClientSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, mac, description.key)
        self.entity_description = description
        self._update_value()

    @callback
    def _update_value(self) -> None:
        client = self.coordinator.data.clients.get(self.mac)
        self._present = client is not None
        self._attr_native_value = (  # type: ignore[assignment]
            None if client is None else self.entity_description.value_fn(client)
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_value()
        super()._handle_coordinator_update()
