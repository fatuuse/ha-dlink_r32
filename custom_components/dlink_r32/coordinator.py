"""Data update coordinator for the D-Link R32."""

from __future__ import annotations

import logging
import time
from datetime import timedelta
from pathlib import Path
from typing import Self

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import DlinkR32Api
from .const import (
    CONF_SCAN_INTERVAL,
    DEBUG_FILE_PREFIX,
    DEFAULT_SCAN_INTERVAL,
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
from .models import RouterData
from .summaries import enrich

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

    @classmethod
    def from_entry(cls, hass: HomeAssistant, entry: DlinkR32ConfigEntry) -> Self:
        """Create coordinator and API client from a config entry."""
        api = DlinkR32Api(
            async_get_clientsession(hass),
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
        return enrich(data, self.data, dt_util.now(), elapsed)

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
