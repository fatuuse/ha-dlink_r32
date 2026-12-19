"""Tests for rate and connected-since post-processing."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import fixture

from dlink_r32 import hnap
from dlink_r32.models import InterfaceStats, RouterInterface
from dlink_r32.summaries import compute_rates, connected_since, enrich

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def test_rates_mbit() -> None:
    before = {RouterInterface.WAN: InterfaceStats(sent=0, received=0)}
    after = {RouterInterface.WAN: InterfaceStats(sent=3_750_000, received=7_500_000)}
    stats = compute_rates(after, before, 30)[RouterInterface.WAN]
    assert stats.tx_rate == 1.0
    assert stats.rx_rate == 2.0


def test_rates_reset_and_first_sample() -> None:
    before = {RouterInterface.LAN: InterfaceStats(sent=100, received=100)}
    after = {RouterInterface.LAN: InterfaceStats(sent=50, received=200)}
    stats = compute_rates(after, before, 10)[RouterInterface.LAN]
    assert stats.tx_rate is None
    assert stats.rx_rate is not None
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
