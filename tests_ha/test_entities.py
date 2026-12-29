"""Entity state tests: router, traffic, client sensors and tracker attributes."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dlink_r32.const import DOMAIN
from custom_components.dlink_r32.models import RouterData, RouterInterface

from .conftest import ROUTER_MAC, setup_integration

CLIENT = "02:00:00:00:00:01"


def _state(hass: HomeAssistant, domain: str, unique_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
    assert entity_id is not None, unique_id
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


async def test_router_sensors(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    assert _state(hass, "sensor", f"{ROUTER_MAC}_connected_clients") == "3"
    assert _state(hass, "sensor", f"{ROUTER_MAC}_lan_clients") == "1"
    assert _state(hass, "sensor", f"{ROUTER_MAC}_firmware") == "1.00.00"
    assert _state(hass, "binary_sensor", f"{ROUTER_MAC}_internet") == "on"
    since = _state(hass, "sensor", f"{ROUTER_MAC}_internet_connected_since")
    assert since not in ("unknown", "unavailable")


async def test_traffic_rates_after_two_refreshes(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api: MagicMock,
    router_data: RouterData,
) -> None:
    await setup_integration(hass, mock_entry)
    # Stored in bytes, shown in GB (suggested unit): 1 000 000 bytes = 0.001 GB.
    assert _state(hass, "sensor", f"{ROUTER_MAC}_wan_sent") == "0.001"
    wan = router_data.interfaces[RouterInterface.WAN]
    more = replace(wan, sent=wan.sent + 12_500_000)  # 100 Mbit more
    interfaces = {**router_data.interfaces, RouterInterface.WAN: more}
    mock_api.async_fetch_data.return_value = replace(router_data, interfaces=interfaces)
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    rate = _state(hass, "sensor", f"{ROUTER_MAC}_wan_tx_rate")
    assert rate not in ("unknown", "unavailable")
    assert float(rate) > 0


async def test_client_sensors_disabled_by_default(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    registry = er.async_get(hass)
    for key in ("signal_strength", "connection", "last_seen", "ip_address"):
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{ROUTER_MAC}_{CLIENT}_{key}"
        )
        assert entity_id is not None, key
        entry = registry.async_get(entity_id)
        assert entry is not None
        assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_tracker_attributes(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id("device_tracker", DOMAIN, CLIENT)
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == "home"
    assert state.attributes["connection"] == "wifi_5"
    assert state.attributes["signal_strength"] == 62
    assert state.attributes["blocked"] is False
    assert state.attributes["ip"] == "192.168.0.101"
