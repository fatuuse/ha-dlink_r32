"""Config entry migrations."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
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
    if entry.minor_version < 3:
        _async_fix_tracker_unique_ids(hass, entry)
        hass.config_entries.async_update_entry(entry, minor_version=3)
        _LOGGER.debug("Migrated config entry to version 1.3")
    return True


@callback
def _async_fix_tracker_unique_ids(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """1.2 -> 1.3: trackers registered with the bare MAC as unique id.

    Up to 0.0.6 the tracker reported the bare MAC (ScannerEntity's default),
    so 0.0.6 registered a second tracker next to the migrated one. The
    duplicate is removed and the migrated tracker, with the original entity id
    and history, takes over. A bare id without a migrated twin is renamed.
    """
    router = entry.unique_id or entry.entry_id
    registry = er.async_get(hass)
    for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
        if reg.domain != Platform.DEVICE_TRACKER:
            continue
        parsed = parse_legacy_client_unique_id(reg.unique_id)
        if parsed is None or parsed[1] is not None:
            continue
        new_id = client_unique_id(router, parsed[0])
        if registry.async_get_entity_id(Platform.DEVICE_TRACKER, DOMAIN, new_id):
            registry.async_remove(reg.entity_id)
        else:
            registry.async_update_entity(reg.entity_id, new_unique_id=new_id)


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
