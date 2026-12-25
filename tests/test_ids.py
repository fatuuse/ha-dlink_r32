"""Tests for client unique id helpers."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import helpers  # noqa: F401  (registers the dlink_r32 package)

from dlink_r32.ids import (
    client_unique_id,
    parse_client_unique_id,
    parse_legacy_client_unique_id,
)

ROUTER = "02:00:00:aa:bb:01"
MAC = "02:00:00:00:00:09"


def test_roundtrip() -> None:
    assert client_unique_id(ROUTER, MAC) == f"{ROUTER}_{MAC}"
    assert parse_client_unique_id(ROUTER, client_unique_id(ROUTER, MAC)) == (MAC, None)
    sensor = client_unique_id(ROUTER, MAC, "signal_strength")
    assert parse_client_unique_id(ROUTER, sensor) == (MAC, "signal_strength")


def test_router_entities_do_not_match() -> None:
    assert parse_client_unique_id(ROUTER, f"{ROUTER}_internet") is None
    assert parse_client_unique_id(ROUTER, f"{ROUTER}_wan_tx_rate") is None


def test_other_router_and_bad_input() -> None:
    other = client_unique_id("02:00:00:aa:bb:99", MAC, "ip_address")
    assert parse_client_unique_id(ROUTER, other) is None
    assert parse_client_unique_id(ROUTER, f"{ROUTER}_02:00:00:00:00") is None
    assert parse_client_unique_id(ROUTER, f"{ROUTER}_02:00:00:00:00:0G") is None


def test_entry_id_as_router() -> None:
    router = "01JTESTENTRYID"
    uid = client_unique_id(router, MAC, "last_seen")
    assert parse_client_unique_id(router, uid) == (MAC, "last_seen")


def test_legacy() -> None:
    assert parse_legacy_client_unique_id(MAC) == (MAC, None)
    assert parse_legacy_client_unique_id(f"{MAC}_active_flows") == (MAC, "active_flows")
    assert parse_legacy_client_unique_id("not-a-mac_key") is None


if __name__ == "__main__":
    for name, func in list(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"ok {name}")
