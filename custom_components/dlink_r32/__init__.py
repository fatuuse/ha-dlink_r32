"""The D-Link R32 integration."""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .const import DOMAIN, PLATFORMS
from .coordinator import DlinkR32ConfigEntry, DlinkR32Coordinator
from .migration import async_migrate_entry as _async_migrate_entry
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register services once for the integration."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: DlinkR32ConfigEntry) -> bool:
    """Set up D-Link R32 from a config entry."""
    integration = await async_get_integration(hass, DOMAIN)
    _LOGGER.debug("Setting up D-Link R32 %s", integration.version)
    coordinator = DlinkR32Coordinator.from_entry(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DlinkR32ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_migrate_entry(hass: HomeAssistant, entry: DlinkR32ConfigEntry) -> bool:
    """Migrate an old config entry."""
    return await _async_migrate_entry(hass, entry)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: DlinkR32ConfigEntry, device: DeviceEntry
) -> bool:
    """Let the user delete client devices that are not connected."""
    return entry.runtime_data.can_remove_device(device)


async def _async_entry_updated(hass: HomeAssistant, entry: DlinkR32ConfigEntry) -> None:
    """Apply changed options without a reload (and without a new router login).

    Changed connection data comes from reauth or reconfigure, which reload
    the entry themselves.
    """
    coordinator = entry.runtime_data
    if dict(entry.data) != coordinator.entry_data:
        return
    coordinator.apply_options()
    await coordinator.async_request_refresh()
