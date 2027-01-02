"""Data update coordinator for the D-Link R32."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Final, Self

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceEntry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import DlinkR32Api
from .clients import ClientTracker
from .const import (
    CONF_CONSIDER_HOME,
    CONF_SCAN_INTERVAL,
    CONF_TRACK_UNKNOWN,
    DEBUG_FILE_PREFIX,
    DEFAULT_CONSIDER_HOME,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TRACK_UNKNOWN,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    ISSUE_UNSUPPORTED_FIRMWARE,
    REQUEST_TIMEOUT,
)
from .hnap import (
    DEBUG_CALLS,
    HnapActionError,
    HnapConnectionError,
    HnapError,
    HnapLockedError,
    HnapLoginRejectedError,
    HnapParseError,
    HnapRouterBusyError,
    HnapSessionError,
    HnapTimeoutError,
    redact_text,
)
from .models import ParentalProfile, RouterClient, RouterData
from .summaries import correct_last_seen, enrich, router_clock_offset

_LOGGER = logging.getLogger(__name__)

# Refreshes in a row with an unsupported answer before a repair issue is raised.
UNSUPPORTED_ISSUE_AFTER: Final = 3
# A pause change is read back from the router this many times, this far apart.
PAUSE_VERIFY_ATTEMPTS: Final = 3
PAUSE_VERIFY_DELAY: Final = 2.0
# Parental profiles are read this often, and after a pause change.
PROFILE_INTERVAL: Final = 300.0

type DlinkR32ConfigEntry = ConfigEntry[DlinkR32Coordinator]


def _error_key(err: HnapError) -> str:
    """Translation key for a failed refresh."""
    if isinstance(err, HnapLockedError):
        return "locked"
    if isinstance(err, HnapSessionError):
        return "session_failed"
    if isinstance(err, HnapRouterBusyError):
        return "router_busy"
    if isinstance(err, HnapTimeoutError):
        return "timeout"
    return "cannot_connect"


def _update_failed(key: str, err: HnapError) -> UpdateFailed:
    return UpdateFailed(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders={"error": str(err)},
    )


class DlinkR32Coordinator(DataUpdateCoordinator[RouterData]):
    """Poll the router through one batched request per refresh."""

    config_entry: DlinkR32ConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: DlinkR32ConfigEntry, api: DlinkR32Api
    ) -> None:
        """Initialize the coordinator."""
        interval = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=interval),
        )
        self.api = api
        # Connection data the coordinator was built with; see async_options_updated.
        self.entry_data = dict(entry.data)
        self._last_fetch: float | None = None
        # Consecutive refreshes with an answer the integration does not understand.
        self._unsupported_streak = 0
        self._clock_offset = timedelta(0)
        self.clients = ClientTracker()
        self._profiles_checked: float | None = None
        self._profiles_stale = False
        self.apply_options()

    @classmethod
    def from_entry(cls, hass: HomeAssistant, entry: DlinkR32ConfigEntry) -> Self:
        """Create coordinator and API client from a config entry."""
        verify_ssl = entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
        api = DlinkR32Api(
            async_get_clientsession(hass, verify_ssl=verify_ssl),
            entry.data[CONF_HOST],
            entry.data[CONF_USERNAME],
            entry.data[CONF_PASSWORD],
            timeout=REQUEST_TIMEOUT,
        )
        return cls(hass, entry, api)

    async def _async_update_data(self) -> RouterData:
        try:
            data = await self.api.async_fetch_data(dt_util.get_default_time_zone())
        except HnapLoginRejectedError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except (HnapActionError, HnapParseError) as err:
            self._note_unsupported(err)
            raise _update_failed("unsupported_response", err) from err
        except HnapError as err:
            raise _update_failed(_error_key(err), err) from err
        if self._unsupported_streak:
            self._unsupported_streak = 0
            self._set_unsupported_issue(False)
        monotonic = time.monotonic()
        elapsed = monotonic - self._last_fetch if self._last_fetch else 0.0
        self._last_fetch = monotonic
        _LOGGER.debug(
            "Refresh: %d clients (%d connected: %d on 2.4 GHz, %d on 5 GHz, %d wired),"
            " WAN %s, %d interfaces, batch %s",
            len(data.clients),
            data.connected_clients,
            data.wifi_2_4_clients,
            data.wifi_5_clients,
            data.lan_clients,
            data.wan.status,
            len(data.interfaces),
            self.api.multiple_supported,
        )
        now = dt_util.now()
        offset = router_clock_offset(data.clients, now)
        if offset != self._clock_offset:
            self._clock_offset = offset
            _LOGGER.debug(
                "Router LastSeen times are %s ahead; corrected "
                "(check the time zone in the router and in Home Assistant)",
                offset,
            )
        if offset:
            data = replace(data, clients=correct_last_seen(data.clients, offset))
        self._rename_devices(data.clients, self.clients.update(data.clients, now))
        data = replace(data, profiles=await self._async_refresh_profiles())
        return enrich(data, self.data, now, elapsed)

    async def _async_refresh_profiles(self) -> tuple[ParentalProfile, ...]:
        """Parental profiles, read at most every PROFILE_INTERVAL or after a change.

        A failed read keeps the last known profiles, so the switches do not flicker.
        """
        previous = self.data.profiles if self.data else ()
        monotonic = time.monotonic()
        due = (
            self._profiles_stale
            or self._profiles_checked is None
            or monotonic - self._profiles_checked >= PROFILE_INTERVAL
        )
        if not due:
            return previous
        self._profiles_checked = monotonic
        self._profiles_stale = False
        try:
            return tuple(await self.api.async_get_profiles())
        except HnapError as err:
            _LOGGER.debug("Parental profiles not read this refresh: %s", err)
            return previous

    def _note_unsupported(self, err: HnapError) -> None:
        """Raise a repair only after several unsupported answers in a row.

        One odd answer (a router mid-restart, a cut-off response) is not a
        firmware problem; three in a row most likely are.
        """
        self._unsupported_streak += 1
        _LOGGER.debug(
            "Unsupported router answer %d/%d: %s",
            self._unsupported_streak,
            UNSUPPORTED_ISSUE_AFTER,
            err,
        )
        if self._unsupported_streak == UNSUPPORTED_ISSUE_AFTER:
            self._set_unsupported_issue(True)

    def apply_options(self) -> None:
        """Read the options; used at start and when they change (no reload)."""
        options = self.config_entry.options
        self.update_interval = timedelta(
            seconds=int(options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        )
        self.clients.track_unknown = bool(
            options.get(CONF_TRACK_UNKNOWN, DEFAULT_TRACK_UNKNOWN)
        )
        self.clients.consider_home = timedelta(
            seconds=int(options.get(CONF_CONSIDER_HOME, DEFAULT_CONSIDER_HOME))
        )

    def client_is_home(self, mac: str) -> bool:
        """Connected now, or within the consider-home time."""
        return self.clients.is_home(mac, self.data.clients.get(mac), dt_util.now())

    def _rename_devices(
        self, clients: dict[str, RouterClient], changed: set[str]
    ) -> None:
        """Rename client devices when the name changes in the router.

        Names set by the user in Home Assistant are left alone.
        """
        if not changed:
            return
        registry = dr.async_get(self.hass)
        entry_id = self.config_entry.entry_id
        for mac in changed:
            # Scoped to this entry: connections are unique per config entry only.
            device = registry.async_get_device_by_connection(
                (CONNECTION_NETWORK_MAC, mac), entry_id
            )
            name = self.clients.names[mac]
            if device is None or device.name_by_user or device.name == name:
                continue
            registry.async_update_device(device.id, name=name)
            _LOGGER.debug("Client device renamed after a name change in the router")

    def can_remove_device(self, device: DeviceEntry) -> bool:
        """Allow removing client devices that are not connected right now."""
        if any(identifier[0] == DOMAIN for identifier in device.identifiers):
            return False
        macs = {
            value
            for kind, value in device.connections
            if kind == CONNECTION_NETWORK_MAC
        }
        clients = self.data.clients if self.data else {}
        if any(mac in clients and clients[mac].connected for mac in macs):
            return False
        self.clients.forget(macs)
        return True

    async def async_get_profiles(self) -> list[ParentalProfile]:
        """Parental control profiles from the router."""
        try:
            return await self.api.async_get_profiles()
        except HnapError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="profiles_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def async_pause_profile(self, profile: str, paused: bool) -> ParentalProfile:
        """Pause or resume internet for a profile given by name or UUID."""
        wanted = profile.strip().casefold()
        match = next(
            (
                item
                for item in await self.async_get_profiles()
                if wanted in (item.uuid.casefold(), item.name.casefold())
            ),
            None,
        )
        if match is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="profile_not_found",
                translation_placeholders={"profile": profile},
            )
        try:
            await self.api.async_set_profile_pause(match.uuid, paused)
        except HnapError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="pause_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        _LOGGER.debug("Profile internet pause requested: %s", paused)
        applied = await self._async_verify_pause(match.uuid, paused)
        if applied is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="pause_not_applied",
                translation_placeholders={"profile": match.name},
            )
        self._profiles_stale = True
        await self.async_request_refresh()
        return applied

    async def _async_verify_pause(
        self, uuid: str, paused: bool
    ) -> ParentalProfile | None:
        """Read the profile back until the router reports the requested state."""
        for _ in range(PAUSE_VERIFY_ATTEMPTS):
            await asyncio.sleep(PAUSE_VERIFY_DELAY)
            current = next(
                (item for item in await self.async_get_profiles() if item.uuid == uuid),
                None,
            )
            if current is not None and current.blocked == paused:
                return current
        _LOGGER.debug("Router did not report the requested pause state")
        return None

    def _set_unsupported_issue(self, active: bool) -> None:
        issue_id = f"{ISSUE_UNSUPPORTED_FIRMWARE}_{self.config_entry.entry_id}"
        if not active:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_UNSUPPORTED_FIRMWARE,
            translation_placeholders={"title": self.config_entry.title},
        )

    async def async_reboot(self) -> None:
        """Reboot the router.

        The router often drops the connection before it has answered, so a
        connection error or timeout after the request was sent counts as done.
        """
        try:
            await self.api.async_reboot()
        except HnapConnectionError:
            _LOGGER.debug("No answer to Reboot; the router is most likely restarting")
        except HnapError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="reboot_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def async_write_debug_dump(self) -> Path:
        """Probe known actions and write a redacted report to the config folder."""
        lines = [
            f"{DOMAIN} debug report {dt_util.now().isoformat()}",
            f"batch supported: {self.api.multiple_supported}",
            f"unsupported optional actions: {sorted(self.api.unsupported_actions)}",
            f"API-CONTENT mismatches: {self.api.content_mismatches}",
        ]
        for call in DEBUG_CALLS:
            lines.append(f"\n== {call.action} {call.body} ==")
            try:
                lines.append(await self.api.async_raw(call))
            except HnapError as err:
                lines.append(f"error: {type(err).__name__}: {err}")
        path = Path(
            self.hass.config.path(
                f"{DEBUG_FILE_PREFIX}_{dt_util.now():%Y%m%d_%H%M%S}.txt"
            )
        )
        content = redact_text("\n".join(lines))
        await self.hass.async_add_executor_job(path.write_text, content, "utf-8")
        _LOGGER.debug("Debug report written to %s", path)
        return path
