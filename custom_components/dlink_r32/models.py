"""Internal data models. No Home Assistant imports."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class ClientConnection(StrEnum):
    """How a client is connected to the router."""

    WIFI_2_4 = "wifi_2_4"
    WIFI_5 = "wifi_5"
    LAN = "lan"
    OFFLINE = "offline"
    UNKNOWN = "unknown"


class RouterInterface(StrEnum):
    """Router interfaces with traffic statistics."""

    WAN = "wan"
    LAN = "lan"
    WLAN_2_4 = "wlan_2_4"
    WLAN_5 = "wlan_5"


@dataclass(frozen=True, slots=True)
class RouterClient:
    """A client known by the router."""

    mac: str
    ip: str | None
    name: str | None
    connection: ClientConnection
    connected: bool
    signal: int | None = None
    blocked: bool = False
    last_seen: datetime | None = None
    tcp_flows: int | None = None
    udp_flows: int | None = None


@dataclass(frozen=True, slots=True)
class DeviceSettings:
    """Static router information."""

    model: str | None
    firmware: str | None
    hardware: str | None
    name: str | None
    mac: str | None
    api_version: str | None = None
    # Actions the router lists in SOAPActions (bare names); empty if unknown.
    actions: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class WanInfo:
    """WAN (internet) status."""

    status: str | None
    connected: bool | None
    ip: str | None
    uptime: int | None = None
    connected_since: datetime | None = None
    # False when the uptime group was not fetched in this refresh.
    uptime_fetched: bool = True


@dataclass(frozen=True, slots=True)
class InterfaceStats:
    """Traffic counters for one interface. Rates are Mbit/s."""

    sent: int
    received: int
    tx_packets: int | None = None
    rx_packets: int | None = None
    errors: int | None = None
    sessions: int | None = None
    tx_rate: float | None = None
    rx_rate: float | None = None


@dataclass(frozen=True, slots=True)
class ParentalProfile:
    """A parental control profile."""

    uuid: str
    name: str
    blocked: bool
    devices: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RouterData:
    """Everything fetched in one refresh."""

    device: DeviceSettings
    clients: dict[str, RouterClient]
    wan: WanInfo
    connected_clients: int
    wifi_2_4_clients: int
    wifi_5_clients: int
    lan_clients: int
    interfaces: dict[RouterInterface, InterfaceStats] = field(default_factory=dict)
    profiles: tuple[ParentalProfile, ...] = ()
