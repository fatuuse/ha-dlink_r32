"""Data update coordinator for the D-Link R32."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Self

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
    HnapAuthError,
    HnapError,
    HnapLockedError,
    HnapParseError,
    redact_text,
)
from .models import ParentalProfile, RouterClient, RouterData
from .summaries import enrich, is_home, merge_client_names, update_last_active

_LOGGER = logging.getLogger(__name__)

type DlinkR32ConfigEntry = ConfigEntry[DlinkR32Coordinator]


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
        self._last_fetch: float | None = None
        # MACs that already have entities, per platform; forgotten on device removal.
        self.tracked_macs: set[str] = set()
        self.sensor_macs: set[str] = set()
        # Last known name per client MAC; kept when the router sends no name.
        self.client_names: dict[str, str] = {}
        # Last time each client was seen connected, for consider_home.
        self.last_active: dict[str, datetime] = {}
        self.track_unknown = bool(
            entry.options.get(CONF_TRACK_UNKNOWN, DEFAULT_TRACK_UNKNOWN)
        )
        self.consider_home = timedelta(
            seconds=int(entry.options.get(CONF_CONSIDER_HOME, DEFAULT_CONSIDER_HOME))
        )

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
        except HnapLockedError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="locked",
                translation_placeholders={"error": str(err)},
            ) from err
        except HnapAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except (HnapActionError, HnapParseError) as err:
            self._set_unsupported_issue(True)
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="unsupported_response",
                translation_placeholders={"error": str(err)},
            ) from err
        except HnapError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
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
        self._sync_device_names(data.clients)
        now = dt_util.now()
        self.last_active = update_last_active(self.last_active, data.clients, now)
        return enrich(data, self.data, now, elapsed)

    def wants_client(self, mac: str, client: RouterClient) -> bool:
        """Whether a new client gets entities (unnamed ones only if tracked)."""
        return self.track_unknown or bool(client.name or self.client_names.get(mac))

    def client_is_home(self, mac: str) -> bool:
        """Connected now, or within the consider-home time."""
        client = self.data.clients.get(mac)
        return is_home(
            client is not None and client.connected,
            self.last_active.get(mac),
            dt_util.now(),
            self.consider_home,
        )

    def _sync_device_names(self, clients: dict[str, RouterClient]) -> None:
        """Rename client devices when the name changes in the router.

        Names set by the user in Home Assistant are left alone.
        """
        self.client_names, changed = merge_client_names(self.client_names, clients)
        if not changed:
            return
        registry = dr.async_get(self.hass)
        entry_id = self.config_entry.entry_id
        for mac in changed:
            device = registry.async_get_device(
                connections={(CONNECTION_NETWORK_MAC, mac)}
            )
            name = self.client_names[mac]
            if (
                device is None
                or entry_id not in device.config_entries
                or device.name_by_user
                or device.name == name
            ):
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
        self.tracked_macs.difference_update(macs)
        self.sensor_macs.difference_update(macs)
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
        _LOGGER.debug("Profile internet pause set to %s", paused)
        await self.async_request_refresh()
        return match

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
        """Reboot the router."""
        try:
            await self.api.async_reboot()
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
