"""The D-Link R32 integration."""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.loader import async_get_integration

from .const import DOMAIN, PLATFORMS
from .coordinator import DlinkR32ConfigEntry, DlinkR32Coordinator

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup_entry(hass: HomeAssistant, entry: DlinkR32ConfigEntry) -> bool:
    """Set up D-Link R32 from a config entry."""
    integration = await async_get_integration(hass, DOMAIN)
    _LOGGER.debug("Setting up D-Link R32 %s", integration.version)
    coordinator = DlinkR32Coordinator.from_entry(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DlinkR32ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: DlinkR32ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
