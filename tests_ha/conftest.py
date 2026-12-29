"""Fixtures for Home Assistant tests."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dlink_r32.const import DOMAIN
from custom_components.dlink_r32.hnap import parse_router_data, parse_xml
from custom_components.dlink_r32.models import ParentalProfile, RouterData

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
ROUTER_MAC = "02:00:00:aa:bb:01"
ENTRY_DATA = {
    CONF_HOST: "192.168.0.1",
    CONF_USERNAME: "Admin",
    CONF_PASSWORD: "testpass",
    CONF_VERIFY_SSL: True,
}
PROFILES = [
    ParentalProfile("uuid-kids", "Test Kids", False, ("02:00:00:00:00:01",)),
    ParentalProfile("uuid-guests", "Test Guests", True),
]


def load_data(name: str = "multiple.xml") -> RouterData:
    """Parsed fixture data."""
    return parse_router_data(parse_xml((FIXTURES / name).read_text()), UTC)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable loading custom_components."""


@pytest.fixture
def router_data() -> RouterData:
    """Default router data (4 clients, 3 connected)."""
    return load_data()


@pytest.fixture
def mock_api(router_data: RouterData) -> Generator[MagicMock]:
    """Replace the API client used by the coordinator."""
    with patch("custom_components.dlink_r32.coordinator.DlinkR32Api") as api_cls:
        api = api_cls.return_value
        api.async_fetch_data = AsyncMock(return_value=router_data)
        api.async_reboot = AsyncMock()
        api.async_get_profiles = AsyncMock(return_value=PROFILES)
        api.async_set_profile_pause = AsyncMock()
        api.async_raw = AsyncMock(return_value="<Envelope/>")
        api.configuration_url = "http://192.168.0.1/"
        api.multiple_supported = True
        api.unsupported_actions = frozenset()
        api.supported_actions = frozenset({"Reboot", "GetClientInfov2"})
        api.content_mismatches = 0
        yield api


@pytest.fixture
def mock_entry(hass: HomeAssistant) -> MockConfigEntry:
    """A config entry added to hass (not set up)."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="D-Link R32",
        unique_id=ROUTER_MAC,
        data=ENTRY_DATA,
        version=1,
        minor_version=4,
    )
    entry.add_to_hass(hass)
    return entry


async def setup_integration(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the entry and wait."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
