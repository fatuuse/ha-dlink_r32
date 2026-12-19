"""Pure post-processing of parsed data (rates, stable timestamps)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Final

from .models import InterfaceStats, RouterData, RouterInterface

# Keep "connected since" steady unless it moves more than this.
CONNECTED_SINCE_TOLERANCE: Final = timedelta(minutes=2)


def _rate(current: int, previous: int, elapsed: float) -> float | None:
    delta = current - previous
    if delta < 0:
        return None  # counter reset (reboot) or wrap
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
