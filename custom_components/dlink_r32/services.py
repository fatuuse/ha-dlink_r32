"""Services for the D-Link R32 (parental control profiles)."""

from __future__ import annotations

import probatio
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_PAUSED,
    ATTR_PROFILE,
    DOMAIN,
    SERVICE_GET_PROFILES,
    SERVICE_PAUSE_PROFILE,
)
from .coordinator import DlinkR32Coordinator
from .permissions import async_require_admin

PAUSE_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_PROFILE): cv.string,
        probatio.Optional(ATTR_PAUSED, default=True): cv.boolean,
        probatio.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
    }
)
GET_SCHEMA = probatio.Schema({probatio.Optional(ATTR_CONFIG_ENTRY_ID): cv.string})


def _coordinator(hass: HomeAssistant, entry_id: str | None) -> DlinkR32Coordinator:
    """Pick the loaded entry (by id, or the only one)."""
    entries = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
        and (entry_id is None or entry.entry_id == entry_id)
    ]
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_loaded_entry"
        )
    if len(entries) > 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="multiple_entries"
        )
    coordinator: DlinkR32Coordinator = entries[0].runtime_data
    return coordinator


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration's services."""

    async def _pause_profile(call: ServiceCall) -> None:
        await async_require_admin(hass, call.context)
        coordinator = _coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        await coordinator.async_pause_profile(
            call.data[ATTR_PROFILE], call.data[ATTR_PAUSED]
        )

    async def _get_profiles(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        profiles = await coordinator.async_get_profiles()
        return {
            "profiles": [
                {
                    "name": profile.name,
                    "uuid": profile.uuid,
                    "blocked": profile.blocked,
                    "devices": len(profile.devices),
                }
                for profile in profiles
            ]
        }

    hass.services.async_register(
        DOMAIN, SERVICE_PAUSE_PROFILE, _pause_profile, schema=PAUSE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_PROFILES,
        _get_profiles,
        schema=GET_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
