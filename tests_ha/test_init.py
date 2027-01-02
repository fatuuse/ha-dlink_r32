"""Setup, entities, device removal and diagnostics."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from unittest.mock import MagicMock

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dlink_r32 import async_remove_config_entry_device
from custom_components.dlink_r32.const import DOMAIN
from custom_components.dlink_r32.device_tracker import DlinkR32ClientTracker
from custom_components.dlink_r32.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.dlink_r32.hnap import (
    HnapConnectionError,
    HnapLoginRejectedError,
    HnapParseError,
    HnapSessionError,
)
from custom_components.dlink_r32.models import (
    ClientConnection,
    RouterClient,
    RouterData,
)

from .conftest import ENTRY_DATA, ROUTER_MAC, setup_integration


def _entry_state(entry: MockConfigEntry) -> ConfigEntryState:
    state: ConfigEntryState = entry.state
    return state


def _state_of(hass: HomeAssistant, entity_id: str | None) -> str | None:
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    return state.state


def _unique_id(registry: er.EntityRegistry, entity_id: str | None) -> str | None:
    assert entity_id is not None
    entry = registry.async_get(entity_id)
    assert entry is not None
    return entry.unique_id


def _entities(hass: HomeAssistant, entry: MockConfigEntry, domain: str) -> list[str]:
    return [
        e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.domain == domain
    ]


async def test_setup_and_unload(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED
    # 3 of 4 clients are connected; the offline one gets no tracker.
    assert len(_entities(hass, mock_entry, "device_tracker")) == 3
    assert _entities(hass, mock_entry, "binary_sensor")
    assert _entities(hass, mock_entry, "button")
    internet = er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"{ROUTER_MAC}_internet"
    )
    assert internet is not None
    assert _state_of(hass, internet) == "on"
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert _entry_state(mock_entry) is ConfigEntryState.NOT_LOADED


async def test_auth_failure_starts_reauth(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    mock_api.async_fetch_data.side_effect = HnapLoginRejectedError("rejected")
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(flow["context"]["source"] == SOURCE_REAUTH for flow in flows)


async def test_connection_failure_retries(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    mock_api.async_fetch_data.side_effect = HnapConnectionError("timeout")
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY


async def test_new_client_added_when_connected(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api: MagicMock,
    router_data: RouterData,
) -> None:
    await setup_integration(hass, mock_entry)
    new = RouterClient(
        mac="02:00:00:00:00:99",
        ip="192.168.0.199",
        name="Test New",
        connection=ClientConnection.WIFI_5,
        connected=True,
        signal=70,
    )
    mock_api.async_fetch_data.return_value = replace(
        router_data, clients={**router_data.clients, new.mac: new}
    )
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(_entities(hass, mock_entry, "device_tracker")) == 4


async def test_remove_device(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    registry = dr.async_get(hass)
    # Client devices come from the client sensors (or another integration);
    # trackers no longer create them, so the test creates the device itself.
    connected = registry.async_get_or_create(
        config_entry_id=mock_entry.entry_id,
        connections={(dr.CONNECTION_NETWORK_MAC, "02:00:00:00:00:01")},
    )
    assert not await async_remove_config_entry_device(hass, mock_entry, connected)

    offline = registry.async_get_or_create(
        config_entry_id=mock_entry.entry_id,
        connections={(dr.CONNECTION_NETWORK_MAC, "02:00:00:00:00:04")},
    )
    assert await async_remove_config_entry_device(hass, mock_entry, offline)

    router = registry.async_get_device_by_identifier(
        (DOMAIN, ROUTER_MAC), mock_entry.entry_id
    )
    assert router is not None
    assert not await async_remove_config_entry_device(hass, mock_entry, router)


async def test_diagnostics_are_redacted(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    diag = await async_get_config_entry_diagnostics(hass, mock_entry)
    assert diag["entry"]["data"]["password"] == "**REDACTED**"
    assert diag["entry"]["data"]["host"] == "**REDACTED**"
    assert diag["clients"]["connected"] == 3
    assert "Test Phone A" not in str(diag)


async def test_refresh_button(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    entity_id = er.async_get(hass).async_get_entity_id(
        "button", DOMAIN, f"{ROUTER_MAC}_refresh"
    )
    assert entity_id is not None
    entry = er.async_get(hass).async_get(entity_id)
    assert entry is not None and entry.entity_category is None  # under Controls
    calls = mock_api.async_fetch_data.await_count
    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True
    )
    await hass.async_block_till_done()
    assert mock_api.async_fetch_data.await_count == calls + 1


async def test_migrate_unique_ids(hass: HomeAssistant, mock_api: MagicMock) -> None:
    """1.1 entries: client ids without router prefix are migrated."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="D-Link R32",
        unique_id=ROUTER_MAC,
        data=ENTRY_DATA,
        version=1,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    mac = "02:00:00:00:00:01"
    old_tracker = registry.async_get_or_create(
        "device_tracker", DOMAIN, mac, config_entry=entry
    )
    old_sensor = registry.async_get_or_create(
        "sensor", DOMAIN, f"{mac}_signal_strength", config_entry=entry
    )
    router_sensor = registry.async_get_or_create(
        "sensor", DOMAIN, f"{ROUTER_MAC}_connected_clients", config_entry=entry
    )
    await setup_integration(hass, entry)
    assert entry.minor_version == 4
    # Trackers end with the bare MAC (1.4); sensors keep the prefix.
    assert _unique_id(registry, old_tracker.entity_id) == mac
    assert (
        _unique_id(registry, old_sensor.entity_id)
        == f"{ROUTER_MAC}_{mac}_signal_strength"
    )
    # Router entities keep their ids.
    assert (
        _unique_id(registry, router_sensor.entity_id)
        == f"{ROUTER_MAC}_connected_clients"
    )


async def test_device_renamed_when_router_name_changes(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api: MagicMock,
    router_data: RouterData,
) -> None:
    """Device follows the router's name; a name set by the user is kept."""
    await setup_integration(hass, mock_entry)
    registry = dr.async_get(hass)
    macs = [mac for mac, client in router_data.clients.items() if client.connected][:2]
    renamed, user_named = macs
    # Client devices come from the client sensors; create them as those would.
    for mac in macs:
        registry.async_get_or_create(
            config_entry_id=mock_entry.entry_id,
            connections={(dr.CONNECTION_NETWORK_MAC, mac)},
        )

    def device(mac: str) -> dr.DeviceEntry:
        entry = registry.async_get_device_by_connection(
            (dr.CONNECTION_NETWORK_MAC, mac), mock_entry.entry_id
        )
        assert entry is not None
        return entry

    registry.async_update_device(device(user_named).id, name_by_user="Test Mine")
    clients = dict(router_data.clients)
    clients[renamed] = replace(clients[renamed], name="Test Renamed")
    clients[user_named] = replace(clients[user_named], name="Test Other")
    mock_api.async_fetch_data.return_value = replace(router_data, clients=clients)
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert device(renamed).name == "Test Renamed"
    assert device(user_named).name_by_user == "Test Mine"

    # No name in the next answer: device and tracker keep the last name.
    clients[renamed] = replace(clients[renamed], name=None)
    mock_api.async_fetch_data.return_value = replace(router_data, clients=clients)
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert device(renamed).name == "Test Renamed"
    tracker = er.async_get(hass).async_get_entity_id("device_tracker", DOMAIN, renamed)
    assert tracker is not None
    state = hass.states.get(tracker)
    assert state is not None
    assert state.attributes.get("host_name") == "Test Renamed"


async def test_tracker_consider_home(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api: MagicMock,
    router_data: RouterData,
) -> None:
    """A client that disconnects stays home until consider_home has passed."""
    await setup_integration(hass, mock_entry)
    coordinator = mock_entry.runtime_data
    mac = next(m for m, c in router_data.clients.items() if c.connected)
    tracker = er.async_get(hass).async_get_entity_id("device_tracker", DOMAIN, mac)
    assert tracker is not None, "tracker not registered"
    reg_entry = er.async_get(hass).async_get(tracker)
    assert reg_entry is not None
    assert reg_entry.disabled_by is None, f"tracker disabled: {reg_entry.disabled_by}"
    # In the test harness a tracker sometimes has no state right after setup
    # (seen in CI, cause unknown); a refresh always writes it.
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(tracker)
    assert state is not None, "tracker has no state after refresh"
    assert state.state == "home"
    clients = dict(router_data.clients)
    clients[mac] = replace(clients[mac], connected=False)
    mock_api.async_fetch_data.return_value = replace(router_data, clients=clients)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(tracker)
    assert state is not None, "tracker state missing after disconnect"
    assert state.state == "home"

    coordinator.clients.last_active[mac] -= coordinator.clients.consider_home
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(tracker)
    assert state is not None, "tracker state missing after consider_home"
    assert state.state == "not_home"


async def test_unnamed_client_skipped_when_track_unknown_off(
    hass: HomeAssistant,
    mock_api: MagicMock,
    router_data: RouterData,
) -> None:
    """With track_unknown off, a new client without a name gets no entities."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="D-Link R32",
        unique_id=ROUTER_MAC,
        data=ENTRY_DATA,
        options={"track_unknown": False},
        version=1,
        minor_version=4,
    )
    entry.add_to_hass(hass)
    await setup_integration(hass, entry)
    before = len(_entities(hass, entry, "device_tracker"))
    unnamed = RouterClient(
        mac="02:00:00:00:00:98",
        ip="192.168.0.198",
        name=None,
        connection=ClientConnection.WIFI_2_4,
        connected=True,
    )
    named = replace(unnamed, mac="02:00:00:00:00:97", name="Test Named")
    mock_api.async_fetch_data.return_value = replace(
        router_data,
        clients={**router_data.clients, unnamed.mac: unnamed, named.mac: named},
    )
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(_entities(hass, entry, "device_tracker")) == before + 1
    assert (
        dr.async_get(hass).async_get_device_by_connection(
            (dr.CONNECTION_NETWORK_MAC, unnamed.mac), entry.entry_id
        )
        is None
    )


async def test_migrate_duplicate_trackers(
    hass: HomeAssistant, mock_api: MagicMock
) -> None:
    """1.2 entries (0.0.6): duplicate removed, original tracker gets bare MAC."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="D-Link R32",
        unique_id=ROUTER_MAC,
        data=ENTRY_DATA,
        version=1,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    twin, single = "02:00:00:00:00:01", "02:00:00:00:00:02"
    migrated = registry.async_get_or_create(
        "device_tracker", DOMAIN, f"{ROUTER_MAC}_{twin}", config_entry=entry
    )
    duplicate = registry.async_get_or_create(
        "device_tracker", DOMAIN, twin, config_entry=entry
    )
    prefixed = registry.async_get_or_create(
        "device_tracker", DOMAIN, f"{ROUTER_MAC}_{single}", config_entry=entry
    )
    await setup_integration(hass, entry)
    assert entry.minor_version == 4
    assert registry.async_get(duplicate.entity_id) is None
    assert _unique_id(registry, migrated.entity_id) == twin
    assert _unique_id(registry, prefixed.entity_id) == single
    assert (
        registry.async_get_entity_id("device_tracker", DOMAIN, f"{ROUTER_MAC}_{twin}")
        is None
    )


async def test_tracker_owns_no_device_and_is_not_diagnostic(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    """Pins the overrides that keep the tracker without a device of its own.

    If Home Assistant changes how device_info or entity_category work, this
    test fails in the beta run before a release goes out.
    """
    await setup_integration(hass, mock_entry)
    coordinator = mock_entry.runtime_data
    mac = next(iter(coordinator.data.clients))
    tracker = DlinkR32ClientTracker(coordinator, mac, None)
    assert not tracker.device_info
    assert tracker.entity_category is None
    assert tracker.entity_registry_enabled_default is True


async def test_tracker_is_enabled_with_state(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    """Trackers are enabled by default and get a state, without a device."""
    await setup_integration(hass, mock_entry)
    registry = er.async_get(hass)
    tracker = registry.async_get_entity_id(
        "device_tracker", DOMAIN, "02:00:00:00:00:01"
    )
    assert tracker is not None
    entry = registry.async_get(tracker)
    assert entry is not None
    assert entry.disabled_by is None
    assert entry.entity_category is None  # not diagnostic
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(tracker) is not None


async def test_options_applied_without_reload(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    """Changed options take effect at once, without a reload or new login."""
    await setup_integration(hass, mock_entry)
    coordinator = mock_entry.runtime_data
    hass.config_entries.async_update_entry(
        mock_entry,
        options={"scan_interval": 120, "consider_home": 60, "track_unknown": False},
    )
    await hass.async_block_till_done()
    assert mock_entry.runtime_data is coordinator  # not reloaded
    assert coordinator.update_interval == timedelta(seconds=120)
    assert coordinator.clients.consider_home == timedelta(seconds=60)
    assert coordinator.clients.track_unknown is False


async def test_session_error_does_not_start_reauth(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    """A rejected session (e.g. router restarting) retries; no reauth flow."""
    mock_api.async_fetch_data.side_effect = HnapSessionError("HTTP 401")
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY
    flows = hass.config_entries.flow.async_progress()
    assert not any(flow["context"]["source"] == SOURCE_REAUTH for flow in flows)


async def test_recovers_after_outage(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api: MagicMock,
    router_data: RouterData,
) -> None:
    """Entities go unavailable during an outage and come back afterwards."""
    await setup_integration(hass, mock_entry)
    coordinator = mock_entry.runtime_data
    internet = er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"{ROUTER_MAC}_internet"
    )
    assert internet is not None
    mock_api.async_fetch_data.side_effect = HnapConnectionError("refused")
    for _ in range(3):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state_of(hass, internet) == "unavailable"
    mock_api.async_fetch_data.side_effect = None
    mock_api.async_fetch_data.return_value = router_data
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state_of(hass, internet) == "on"


async def test_unsupported_issue_after_repeated_failures(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api: MagicMock,
    router_data: RouterData,
) -> None:
    """One odd answer raises no repair; three in a row do; success clears it."""
    await setup_integration(hass, mock_entry)
    coordinator = mock_entry.runtime_data
    issues = ir.async_get(hass)
    issue_id = f"unsupported_firmware_{mock_entry.entry_id}"
    mock_api.async_fetch_data.side_effect = HnapParseError("odd")
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    mock_api.async_fetch_data.side_effect = None
    mock_api.async_fetch_data.return_value = router_data
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is None
