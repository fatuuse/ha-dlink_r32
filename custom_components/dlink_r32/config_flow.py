"""Config and options flow for the D-Link R32."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import probatio
from homeassistant.config_entries import (
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.ssdp import SsdpServiceInfo

from .api import DlinkR32Api
from .const import (
    CONF_CONSIDER_HOME,
    CONF_SCAN_INTERVAL,
    CONF_TRACK_UNKNOWN,
    DEFAULT_CONSIDER_HOME,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TITLE,
    DEFAULT_TRACK_UNKNOWN,
    DEFAULT_USERNAME,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    MAX_CONSIDER_HOME,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    REQUEST_TIMEOUT,
)
from .coordinator import DlinkR32ConfigEntry
from .hnap import (
    ACTION_DEVICE_SETTINGS,
    Call,
    HnapAuthError,
    HnapConnectionError,
    HnapError,
    HnapInvalidHostError,
    HnapLockedError,
    HnapRedirectError,
    HnapRouterBusyError,
    normalize_host,
    parse_device_settings,
    replace_address,
)
from .models import DeviceSettings

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _user_schema(defaults: Mapping[str, Any]) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
            probatio.Required(
                CONF_USERNAME, default=defaults.get(CONF_USERNAME, DEFAULT_USERNAME)
            ): str,
            probatio.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
            probatio.Required(
                CONF_VERIFY_SSL,
                default=defaults.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
            ): bool,
        }
    )


async def _async_validate(
    hass: HomeAssistant, data: Mapping[str, Any]
) -> tuple[DeviceSettings | None, dict[str, str]]:
    """Sign in and read device settings. Returns (device, errors)."""
    api = DlinkR32Api(
        async_get_clientsession(
            hass, verify_ssl=data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
        ),
        data[CONF_HOST],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        timeout=REQUEST_TIMEOUT,
    )
    try:
        await api.async_login()
        device = parse_device_settings(
            await api.async_call(Call(ACTION_DEVICE_SETTINGS))
        )
    except HnapLockedError:
        return None, {"base": "locked"}
    except HnapAuthError:
        return None, {"base": "invalid_auth"}
    except HnapRedirectError as err:
        return None, {"base": "redirect_https" if err.to_https else "cannot_connect"}
    except HnapRouterBusyError:
        return None, {"base": "router_busy"}
    except HnapConnectionError:
        return None, {"base": "cannot_connect"}
    except HnapError as err:
        _LOGGER.debug("Unsupported response during setup: %s", err)
        return None, {"base": "unsupported_device"}
    except Exception:
        _LOGGER.exception("Unexpected error during setup")
        return None, {"base": "unknown"}
    return device, {}


def _clean(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Strip and validate the host; raises HnapInvalidHostError."""
    host = str(user_input[CONF_HOST]).strip()
    normalize_host(host)
    return {**user_input, CONF_HOST: host}


async def _async_check(
    hass: HomeAssistant, user_input: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, DeviceSettings | None, dict[str, str]]:
    """Validate the host, then sign in. Returns (data, device, errors)."""
    try:
        data = _clean(user_input)
    except HnapInvalidHostError as err:
        return None, None, {CONF_HOST: err.reason}
    device, errors = await _async_validate(hass, data)
    return data, device, errors


class DlinkR32ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1
    MINOR_VERSION = 4

    _discovered_host: str
    _discovered_model: str

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for host and credentials."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data, device, errors = await _async_check(self.hass, user_input)
            if data is not None and device is not None:
                await self.async_set_unique_id(device.mac or data[CONF_HOST].lower())
                self._abort_if_unique_id_configured(
                    updates={CONF_HOST: data[CONF_HOST]}
                )
                title = f"D-Link {device.model}" if device.model else DEFAULT_TITLE
                return self.async_create_entry(title=title, data=data)
        return self.async_show_form(
            step_id="user",
            data_schema=_user_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for new credentials."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **user_input}
            device, errors = await _async_validate(self.hass, data)
            if device is not None:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_USERNAME, default=entry.data[CONF_USERNAME]
                    ): str,
                    probatio.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
                }
            ),
            errors=errors,
        )

    async def async_step_ssdp(
        self, discovery_info: SsdpServiceInfo
    ) -> ConfigFlowResult:
        """A D-Link router announced itself over UPnP; check that it is an R32."""
        address = urlsplit(discovery_info.ssdp_location or "").hostname
        if not address:
            return self.async_abort(reason="not_supported")
        api = DlinkR32Api(
            async_get_clientsession(self.hass), address, "", "", timeout=REQUEST_TIMEOUT
        )
        try:
            device = await api.async_probe_device()
        except HnapError as err:
            _LOGGER.debug("Discovered router did not answer as an R32: %s", err)
            return self.async_abort(reason="not_supported")
        if not device.mac or not (device.model or "").upper().startswith("R32"):
            return self.async_abort(reason="not_supported")
        await self.async_set_unique_id(device.mac)
        for entry in self._async_current_entries(include_ignore=False):
            if entry.unique_id == device.mac:
                # Known router at a new address: keep scheme and port.
                new_host = replace_address(entry.data[CONF_HOST], address)
                if new_host != normalize_host(entry.data[CONF_HOST]):
                    self.hass.config_entries.async_update_entry(
                        entry, data={**entry.data, CONF_HOST: new_host}
                    )
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_abort(reason="already_configured")
        self._abort_if_unique_id_configured()
        self._discovered_host = address
        self._discovered_model = device.model or "R32"
        self.context["title_placeholders"] = {
            "model": self._discovered_model,
            "host": address,
        }
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the credentials of a discovered router."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**user_input, CONF_HOST: self._discovered_host}
            device, errors = await _async_validate(self.hass, data)
            if device is not None:
                title = f"D-Link {device.model}" if device.model else DEFAULT_TITLE
                return self.async_create_entry(title=title, data=data)
        return self.async_show_form(
            step_id="discovery_confirm",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_USERNAME, default=DEFAULT_USERNAME): str,
                    probatio.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
                    probatio.Required(
                        CONF_VERIFY_SSL, default=DEFAULT_VERIFY_SSL
                    ): bool,
                }
            ),
            description_placeholders={
                "model": self._discovered_model,
                "host": self._discovered_host,
            },
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change host or credentials."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data, device, errors = await _async_check(self.hass, user_input)
            if data is not None and device is not None:
                await self.async_set_unique_id(device.mac or data[CONF_HOST].lower())
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_user_schema(user_input or entry.data),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: DlinkR32ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return DlinkR32OptionsFlow()


class DlinkR32OptionsFlow(OptionsFlow):
    """Settings and debug tools."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the menu."""
        return self.async_show_menu(step_id="init", menu_options=["settings", "debug"])

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit polling interval and consider-home time."""
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_CONSIDER_HOME: int(user_input[CONF_CONSIDER_HOME]),
                    CONF_TRACK_UNKNOWN: bool(user_input[CONF_TRACK_UNKNOWN]),
                }
            )
        options = self.config_entry.options
        current = options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        consider_home = options.get(CONF_CONSIDER_HOME, DEFAULT_CONSIDER_HOME)
        track_unknown = options.get(CONF_TRACK_UNKNOWN, DEFAULT_TRACK_UNKNOWN)
        return self.async_show_form(
            step_id="settings",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_SCAN_INTERVAL, default=current
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL,
                            max=MAX_SCAN_INTERVAL,
                            step=5,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    probatio.Required(
                        CONF_CONSIDER_HOME, default=consider_home
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=MAX_CONSIDER_HOME,
                            step=10,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    probatio.Required(CONF_TRACK_UNKNOWN, default=track_unknown): bool,
                }
            ),
        )

    async def async_step_debug(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Write a redacted HNAP debug report to the config folder."""
        if user_input is None:
            return self.async_show_form(step_id="debug")
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        coordinator = self.config_entry.runtime_data
        try:
            path = await coordinator.async_write_debug_dump()
        except OSError:
            _LOGGER.exception("Could not write debug report")
            return self.async_abort(reason="debug_failed")
        return self.async_abort(
            reason="debug_written", description_placeholders={"path": str(path)}
        )
