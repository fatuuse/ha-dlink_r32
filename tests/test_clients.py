"""Tests for client bookkeeping."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import helpers  # noqa: F401  (registers the dlink_r32 package)

from dlink_r32.clients import MAX_REMEMBERED_CLIENTS, ClientTracker
from dlink_r32.models import ClientConnection, RouterClient

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


def _client(
    mac: str, name: str | None = "Test", connected: bool = True
) -> RouterClient:
    return RouterClient(
        mac=mac,
        ip=None,
        name=name,
        connection=ClientConnection.WIFI_2_4 if connected else ClientConnection.OFFLINE,
        connected=connected,
    )


def _mac(n: int) -> str:
    return f"02:00:00:00:{n // 256:02x}:{n % 256:02x}"


def test_forgotten_when_router_drops_client() -> None:
    tracker = ClientTracker()
    tracker.update({_mac(1): _client(_mac(1), "Test A")}, NOW)
    assert tracker.names == {_mac(1): "Test A"}
    # Gone from the router list, no entities: dropped after consider_home.
    later = NOW + timedelta(minutes=10)
    tracker.update({}, later)
    assert tracker.names == {}
    assert tracker.last_active == {}


def test_kept_while_entities_exist() -> None:
    tracker = ClientTracker()
    tracker.update({_mac(1): _client(_mac(1), "Test A")}, NOW)
    tracker.tracked_macs.add(_mac(1))
    tracker.update({}, NOW + timedelta(days=1))
    assert tracker.names == {_mac(1): "Test A"}
    tracker.forget([_mac(1)])
    assert tracker.names == {}
    assert tracker.tracked_macs == set()


def test_bounded_size() -> None:
    tracker = ClientTracker()
    many = MAX_REMEMBERED_CLIENTS + 50
    clients = {_mac(n): _client(_mac(n), f"Test {n}") for n in range(many)}
    tracker.tracked_macs.update(clients)
    tracker.update(clients, NOW)
    assert len(tracker.names) == MAX_REMEMBERED_CLIENTS
    assert len(tracker.last_active) == MAX_REMEMBERED_CLIENTS


def test_wants_and_is_home() -> None:
    tracker = ClientTracker(track_unknown=False)
    named, unnamed = _client(_mac(1), "Test"), _client(_mac(2), None)
    assert tracker.wants(_mac(1), named)
    assert not tracker.wants(_mac(2), unnamed)
    tracker.update({_mac(1): named}, NOW)
    offline = _client(_mac(1), "Test", connected=False)
    assert tracker.is_home(_mac(1), offline, NOW + timedelta(minutes=2))
    assert not tracker.is_home(_mac(1), offline, NOW + timedelta(minutes=4))
