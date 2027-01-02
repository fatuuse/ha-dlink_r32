"""Internet switches per parental control profile of the D-Link R32."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import DlinkR32ConfigEntry, DlinkR32Coordinator
from .entity import DlinkR32Entity
from .models import ParentalProfile
from .permissions import async_require_admin

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DlinkR32ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a switch for each profile, now and when the router lists a new one."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _check() -> None:
        new = [
            profile
            for profile in coordinator.data.profiles
            if profile.uuid not in known
        ]
        if new:
            known.update(profile.uuid for profile in new)
            async_add_entities(
                [DlinkR32ProfileSwitch(coordinator, profile) for profile in new]
            )

    _check()
    entry.async_on_unload(coordinator.async_add_listener(_check))


class DlinkR32ProfileSwitch(DlinkR32Entity, SwitchEntity):
    """Internet access for one profile. On means not paused."""

    _attr_translation_key = "profile_internet"

    def __init__(
        self, coordinator: DlinkR32Coordinator, profile: ParentalProfile
    ) -> None:
        """Initialize the switch."""
        super().__init__(coordinator, f"profile_{profile.uuid}")
        self._uuid = profile.uuid
        self._attr_translation_placeholders = {"profile": profile.name}

    @property
    def _profile(self) -> ParentalProfile | None:
        """The profile as last read from the router."""
        return next(
            (
                item
                for item in self.coordinator.data.profiles
                if item.uuid == self._uuid
            ),
            None,
        )

    @property
    def available(self) -> bool:
        """Unavailable when the router no longer lists the profile."""
        return super().available and self._profile is not None

    @property
    def is_on(self) -> bool | None:
        """True when internet access is not paused."""
        profile = self._profile
        return None if profile is None else not profile.blocked

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Profile UUID and the MAC addresses of its devices."""
        profile = self._profile
        return {
            "uuid": self._uuid,
            "devices": list(profile.devices) if profile else [],
        }

    async def async_turn_on(self, **kwargs: object) -> None:
        """Resume internet access (admins and automations only)."""
        await self._async_set_internet(True)

    async def async_turn_off(self, **kwargs: object) -> None:
        """Pause internet access (admins and automations only)."""
        await self._async_set_internet(False)

    async def _async_set_internet(self, on: bool) -> None:
        await async_require_admin(self.hass, self._context)
        await self.coordinator.async_pause_profile(self._uuid, paused=not on)
