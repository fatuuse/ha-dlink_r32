"""Diagnostics for the D-Link R32 (no MACs, names or IPs)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .coordinator import DlinkR32ConfigEntry

TO_REDACT = {CONF_HOST, CONF_PASSWORD, CONF_USERNAME}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: DlinkR32ConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics."""
    coordinator = entry.runtime_data
    data = coordinator.data
    api = coordinator.api
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "api": {
            "batch_supported": api.multiple_supported,
            "unsupported_actions": sorted(api.unsupported_actions),
            "supported_actions": sorted(api.supported_actions),
            "content_mismatches": api.content_mismatches,
        },
        "device": {
            "model": data.device.model,
            "firmware": data.device.firmware,
            "hardware": data.device.hardware,
            "has_mac": data.device.mac is not None,
            "api_version": data.device.api_version,
        },
        "interfaces": sorted(data.interfaces),
        "wan": {"status": data.wan.status, "connected": data.wan.connected},
        "clients": {
            "known": len(data.clients),
            "connected": data.connected_clients,
            "wifi_2_4": data.wifi_2_4_clients,
            "wifi_5": data.wifi_5_clients,
            "lan": data.lan_clients,
            "with_signal": sum(c.signal is not None for c in data.clients.values()),
        },
    }
