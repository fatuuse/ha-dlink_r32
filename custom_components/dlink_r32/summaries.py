"""Pure post-processing of parsed data (rates, stable timestamps)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Final

from .models import InterfaceStats, RouterClient, RouterData, RouterInterface

# Keep "connected since" steady unless it moves more than this.
CONNECTED_SINCE_TOLERANCE: Final = timedelta(minutes=2)
# Time zones differ in steps of 15 minutes; smaller gaps are clock drift.
CLOCK_STEP: Final = timedelta(minutes=15)


def _rate(current: int, previous: int, elapsed: float) -> float:
    """Mbit/s between two samples of a byte counter.

    The router's counters are 64-bit (values far above 2**32 are seen), so a
    lower value means the router restarted and the counter began again at 0.
    Adding the counter maximum would create a huge false peak; instead the
    current value is the traffic since the restart.
    """
    delta = current - previous
    if delta < 0:
        delta = current
    return round(delta * 8 / elapsed / 1_000_000, 2)


def compute_rates(
    current: dict[RouterInterface, InterfaceStats],
    previous: dict[RouterInterface, InterfaceStats] | None,
    elapsed: float,
) -> dict[RouterInterface, InterfaceStats]:
    """Add Mbit/s rates from the previous sample."""
    if not previous or elapsed <= 0:
        return current
    result: dict[RouterInterface, InterfaceStats] = {}
    for interface, stats in current.items():
        before = previous.get(interface)
        if before is None:
            result[interface] = stats
            continue
        result[interface] = replace(
            stats,
            tx_rate=_rate(stats.sent, before.sent, elapsed),
            rx_rate=_rate(stats.received, before.received, elapsed),
        )
    return result


def connected_since(
    uptime: int | None, now: datetime, previous: datetime | None
) -> datetime | None:
    """Start of the internet connection, kept steady between refreshes."""
    if uptime is None:
        return None
    since = (now - timedelta(seconds=uptime)).replace(microsecond=0)
    if previous is not None and abs(since - previous) < CONNECTED_SINCE_TOLERANCE:
        return previous
    return since


def enrich(
    data: RouterData,
    previous: RouterData | None,
    now: datetime,
    elapsed: float,
) -> RouterData:
    """Add rates and a stable connected-since time."""
    if not data.wan.uptime_fetched:
        # Uptime not fetched this time: keep the last value while connected.
        keep = previous.wan.connected_since if previous and data.wan.connected else None
        wan = replace(data.wan, connected_since=keep)
    elif data.wan.uptime is None:
        wan = replace(data.wan, connected_since=None)  # WAN down
    else:
        wan = replace(
            data.wan,
            connected_since=connected_since(
                data.wan.uptime,
                now,
                previous.wan.connected_since if previous else None,
            ),
        )
    interfaces = compute_rates(
        data.interfaces, previous.interfaces if previous else None, elapsed
    )
    return replace(data, wan=wan, interfaces=interfaces)


def merge_client_names(
    known: Mapping[str, str], clients: Mapping[str, RouterClient]
) -> tuple[dict[str, str], set[str]]:
    """Known names updated with current ones, and the MACs whose name changed.

    A client reported without a name keeps its last known name.
    """
    names = dict(known)
    changed: set[str] = set()
    for mac, client in clients.items():
        if client.name and names.get(mac) != client.name:
            names[mac] = client.name
            changed.add(mac)
    return names, changed


def update_last_active(
    known: Mapping[str, datetime],
    clients: Mapping[str, RouterClient],
    now: datetime,
) -> dict[str, datetime]:
    """Last time each client was seen connected.

    Connected clients get ``now``. A client not seen by Home Assistant yet
    starts from the router's LastSeen, unless that lies in the future
    (wrong router clock).
    """
    active = dict(known)
    for mac, client in clients.items():
        if client.connected:
            active[mac] = now
        elif mac not in active and client.last_seen and client.last_seen <= now:
            active[mac] = client.last_seen
    return active


def is_home(
    connected: bool,
    last_active: datetime | None,
    now: datetime,
    consider_home: timedelta,
) -> bool:
    """Connected, or seen connected within ``consider_home``."""
    if connected:
        return True
    if last_active is None:
        return False
    return timedelta(0) <= now - last_active < consider_home


def router_clock_offset(
    clients: Mapping[str, RouterClient], now: datetime
) -> timedelta:
    """How far the router's LastSeen times are ahead of real time.

    LastSeen has no time zone. Connected clients are "last seen" right now on
    the router's clock, so the newest of them shows the router's idea of now.
    If the router's time zone (or Home Assistant's) is set differently, the
    gap is whole 15-minute steps; it is rounded to those and 0 otherwise.
    """
    seen = [
        client.last_seen
        for client in clients.values()
        if client.connected and client.last_seen is not None
    ]
    if not seen:
        return timedelta(0)
    gap = max(seen) - now
    steps = round(gap / CLOCK_STEP)
    return CLOCK_STEP * steps


def correct_last_seen(
    clients: dict[str, RouterClient], offset: timedelta
) -> dict[str, RouterClient]:
    """Shift every LastSeen by the router's clock offset."""
    if not offset:
        return clients
    return {
        mac: client
        if client.last_seen is None
        else replace(client, last_seen=client.last_seen - offset)
        for mac, client in clients.items()
    }
