"""Tests for rate and connected-since post-processing."""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import fixture

from dlink_r32 import hnap
from dlink_r32.models import (
    ClientConnection,
    InterfaceStats,
    RouterClient,
    RouterInterface,
)
from dlink_r32.summaries import (
    compute_rates,
    connected_since,
    correct_last_seen,
    enrich,
    is_home,
    merge_client_names,
    router_clock_offset,
    update_last_active,
)

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def test_rates_mbit() -> None:
    before = {RouterInterface.WAN: InterfaceStats(sent=0, received=0)}
    after = {RouterInterface.WAN: InterfaceStats(sent=3_750_000, received=7_500_000)}
    stats = compute_rates(after, before, 30)[RouterInterface.WAN]
    assert stats.tx_rate == 1.0
    assert stats.rx_rate == 2.0


def test_rates_reset_and_first_sample() -> None:
    # Router restarted: sent counter began again at 0 and is now 1.25 MB.
    before = {RouterInterface.LAN: InterfaceStats(sent=9_000_000, received=100)}
    after = {RouterInterface.LAN: InterfaceStats(sent=1_250_000, received=200)}
    stats = compute_rates(after, before, 10)[RouterInterface.LAN]
    assert stats.tx_rate == 1.0  # 1.25 MB * 8 / 10 s, not unknown
    assert stats.rx_rate == 0.0
    assert compute_rates(after, None, 10) is after


def test_connected_since_is_stable() -> None:
    first = connected_since(3600, NOW, None)
    assert first == NOW - timedelta(hours=1)
    jitter = connected_since(3631, NOW + timedelta(seconds=30), first)
    assert jitter == first
    reconnect = connected_since(10, NOW + timedelta(hours=2), first)
    assert reconnect != first
    assert connected_since(None, NOW, first) is None


def test_enrich() -> None:
    data = hnap.parse_router_data(hnap.parse_xml(fixture("multiple.xml")), UTC)
    first = enrich(data, None, NOW, 0)
    assert first.wan.connected_since == NOW - timedelta(hours=1)
    assert first.interfaces[RouterInterface.WAN].tx_rate is None
    second = enrich(data, first, NOW + timedelta(seconds=30), 30)
    assert second.interfaces[RouterInterface.WAN].tx_rate == 0.0


if __name__ == "__main__":
    for name, func in list(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"ok {name}")


def _client(mac: str, name: str | None) -> RouterClient:
    return RouterClient(
        mac=mac,
        ip=None,
        name=name,
        connection=ClientConnection.LAN,
        connected=True,
    )


def test_merge_client_names() -> None:
    a, b, c = "02:00:00:00:00:01", "02:00:00:00:00:02", "02:00:00:00:00:03"
    names, changed = merge_client_names(
        {}, {a: _client(a, "Test A"), b: _client(b, None)}
    )
    assert names == {a: "Test A"}
    assert changed == {a}
    # No name now: last known name is kept, nothing changed.
    names, changed = merge_client_names(names, {a: _client(a, None)})
    assert names == {a: "Test A"}
    assert changed == set()
    # Renamed in the router, plus a new client.
    names, changed = merge_client_names(
        names, {a: _client(a, "Test A2"), c: _client(c, "Test C")}
    )
    assert names == {a: "Test A2", c: "Test C"}
    assert changed == {a, c}


def test_consider_home() -> None:
    a, b, c = "02:00:00:00:00:01", "02:00:00:00:00:02", "02:00:00:00:00:03"
    old = replace(
        _client(b, "Test B"), connected=False, last_seen=NOW - timedelta(minutes=1)
    )
    future = replace(
        _client(c, "Test C"), connected=False, last_seen=NOW + timedelta(hours=1)
    )
    active = update_last_active({}, {a: _client(a, "Test A"), b: old, c: future}, NOW)
    assert active == {a: NOW, b: NOW - timedelta(minutes=1)}
    window = timedelta(minutes=3)
    # a disconnects: home for three minutes, then away.
    later = NOW + timedelta(minutes=2)
    offline = replace(_client(a, "Test A"), connected=False, last_seen=later)
    active = update_last_active(active, {a: offline}, later)
    assert active[a] == NOW
    assert is_home(False, active[a], later, window)
    assert not is_home(False, active[a], NOW + timedelta(minutes=3), window)
    assert is_home(True, None, NOW, window)
    assert not is_home(False, None, NOW, window)
    assert not is_home(False, NOW - timedelta(seconds=1), NOW, timedelta(0))


def test_router_clock_offset() -> None:
    a, b = "02:00:00:00:00:01", "02:00:00:00:00:02"
    # Router stamps local time as if it were an hour ahead (wrong time zone).
    ahead = replace(
        _client(a, "Test A"), last_seen=NOW + timedelta(hours=1, seconds=20)
    )
    offline = replace(
        _client(b, "Test B"), connected=False, last_seen=NOW + timedelta(minutes=30)
    )
    clients = {a: ahead, b: offline}
    offset = router_clock_offset(clients, NOW)
    assert offset == timedelta(hours=1)
    fixed = correct_last_seen(clients, offset)
    assert fixed[a].last_seen == NOW + timedelta(seconds=20)
    assert fixed[b].last_seen == NOW - timedelta(minutes=30)
    # Small drift is not a time zone: left alone.
    drift = {a: replace(ahead, last_seen=NOW + timedelta(minutes=3))}
    assert router_clock_offset(drift, NOW) == timedelta(0)
    assert router_clock_offset({}, NOW) == timedelta(0)
    assert correct_last_seen(clients, timedelta(0)) is clients


def test_connected_since_kept_between_uptime_fetches() -> None:
    """Refreshes without the uptime group keep connected-since (0.1.x bug)."""
    first = hnap.parse_router_data(hnap.parse_xml(fixture("multiple.xml")), UTC)
    enriched = enrich(first, None, NOW, 30)
    assert enriched.wan.connected_since is not None
    fast = replace(first, wan=replace(first.wan, uptime=None, uptime_fetched=False))
    later = enrich(fast, enriched, NOW + timedelta(seconds=30), 30)
    assert later.wan.connected_since == enriched.wan.connected_since
    # WAN down in a fast refresh: cleared.
    down = replace(fast, wan=replace(fast.wan, connected=False))
    assert enrich(down, enriched, NOW, 30).wan.connected_since is None
