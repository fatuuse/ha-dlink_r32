"""Parser against an anonymized copy of a real R32 batch response (fw 1.11.02)."""

from __future__ import annotations

import sys
from collections import Counter
from datetime import UTC
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import fixture

from dlink_r32 import hnap
from dlink_r32.models import ClientConnection, RouterInterface

DATA = hnap.parse_router_data(hnap.parse_xml(fixture("r32_batch.xml")), UTC)


def test_device() -> None:
    assert DATA.device.model == "R32"
    assert DATA.device.firmware == "1.11.02"
    assert DATA.device.mac == "02:00:00:aa:bb:01"
    assert DATA.device.api_version == "0300"


def test_clients() -> None:
    assert len(DATA.clients) == 34
    assert DATA.connected_clients == 18
    assert (DATA.wifi_2_4_clients, DATA.wifi_5_clients, DATA.lan_clients) == (17, 0, 1)
    kinds = Counter(c.connection for c in DATA.clients.values())
    assert kinds[ClientConnection.OFFLINE] == 16
    assert sum(c.blocked for c in DATA.clients.values()) == 5
    assert sum(c.last_seen is None for c in DATA.clients.values()) == 3
    assert all(
        c.signal is None
        for c in DATA.clients.values()
        if c.connection is not ClientConnection.WIFI_2_4
    )
    assert sum(c.signal is not None for c in DATA.clients.values()) == 15


def test_wan_and_interfaces() -> None:
    assert DATA.wan.connected is True
    assert DATA.wan.uptime == 5020698
    assert DATA.wan.ip == "203.0.113.10"
    assert set(DATA.interfaces) == set(RouterInterface)
    wan = DATA.interfaces[RouterInterface.WAN]
    assert wan.sent > 0 and wan.received > wan.sent
    assert DATA.interfaces[RouterInterface.WLAN_5].errors is not None


def test_redaction_removes_fixture_names() -> None:
    redacted = hnap.redact_text(fixture("r32_batch.xml"))
    assert "Test Client" not in redacted
    assert "test-client" not in redacted
    assert "Test Router" not in redacted
    assert "2001:db8" not in redacted


if __name__ == "__main__":
    for name, func in list(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"ok {name}")
