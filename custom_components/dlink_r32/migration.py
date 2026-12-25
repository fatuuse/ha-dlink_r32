"""Config entry migrations."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .ids import client_unique_id, parse_legacy_client_unique_id

_LOGGER = logging.getLogger(__name__)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate a config entry to the current version."""
    if entry.version > 1:
        return False  # downgrade from a future version
    if entry.minor_version < 2:
        await _async_prefix_client_unique_ids(hass, entry)
        hass.config_entries.async_update_entry(entry, minor_version=2)
        _LOGGER.debug("Migrated config entry to version 1.2")
    return True


async def _async_prefix_client_unique_ids(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """1.1 -> 1.2: prefix client entity unique ids with the router id."""
    router = entry.unique_id or entry.entry_id

    @callback
    def _update(reg: er.RegistryEntry) -> dict[str, str] | None:
        if reg.unique_id.startswith(f"{router}_"):
            return None  # router entity or already migrated
        parsed = parse_legacy_client_unique_id(reg.unique_id)
        if parsed is None:
            return None
        mac, key = parsed
        return {"new_unique_id": client_unique_id(router, mac, key)}

    await er.async_migrate_entries(hass, entry.entry_id, _update)
