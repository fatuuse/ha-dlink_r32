"""Config, reauth, reconfigure and options flow tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.ssdp import SsdpServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dlink_r32.const import CONF_SCAN_INTERVAL, DOMAIN
from custom_components.dlink_r32.hnap import (
    HnapAuthError,
    HnapConnectionError,
    HnapLockedError,
    HnapLoginRejectedError,
    HnapRedirectError,
    HnapRouterBusyError,
    HnapUnsupportedError,
)
from custom_components.dlink_r32.models import DeviceSettings

from .conftest import ENTRY_DATA, ROUTER_MAC, setup_integration

DEVICE = DeviceSettings("R32", "1.00", "A1", "Test Router", ROUTER_MAC)
FLOW_API = "custom_components.dlink_r32.config_flow.DlinkR32Api"
FLOW_PARSE = "custom_components.dlink_r32.config_flow.parse_device_settings"
SETUP = "custom_components.dlink_r32.async_setup_entry"


def _ok_api(api_cls: MagicMock) -> None:
    api_cls.return_value.async_login = AsyncMock()
    api_cls.return_value.async_call = AsyncMock()


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    with (
        patch(FLOW_API) as api_cls,
        patch(FLOW_PARSE, return_value=DEVICE),
        patch(SETUP, return_value=True),
    ):
        _ok_api(api_cls)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], ENTRY_DATA
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "D-Link R32"
    assert result["result"].unique_id == ROUTER_MAC


async def test_user_flow_errors(hass: HomeAssistant) -> None:
    cases = (
        (HnapAuthError(), "invalid_auth"),
        (HnapLoginRejectedError(), "invalid_auth"),
        (HnapConnectionError(), "cannot_connect"),
        (HnapLockedError(), "locked"),
        (HnapRedirectError(to_https=True), "redirect_https"),
        (HnapRouterBusyError(), "router_busy"),
        (HnapUnsupportedError(), "unsupported_device"),
    )
    for error, key in cases:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        with patch(FLOW_API) as api_cls:
            api_cls.return_value.async_login = AsyncMock(side_effect=error)
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], ENTRY_DATA
            )
        assert result["errors"] == {"base": key}


async def test_user_flow_invalid_host(hass: HomeAssistant) -> None:
    """Bad addresses are refused before anything is sent to them."""
    cases = {
        "ftp://192.168.0.1": "unsupported_scheme",
        "http://user@192.168.0.1": "invalid_host",
        "192.168.0.1/admin": "invalid_host",
        "8.8.8.8": "not_local_address",
    }
    for host, key in cases.items():
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        with patch(FLOW_API) as api_cls:
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {**ENTRY_DATA, "host": host}
            )
        assert result["errors"] == {"host": key}, host
        api_cls.assert_not_called()


async def test_reauth(hass: HomeAssistant, mock_entry: MockConfigEntry) -> None:
    result = await mock_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    with (
        patch(FLOW_API) as api_cls,
        patch(FLOW_PARSE, return_value=DEVICE),
        patch(SETUP, return_value=True),
    ):
        _ok_api(api_cls)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"username": "Admin", CONF_PASSWORD: "newpass"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_PASSWORD] == "newpass"


async def test_reconfigure(hass: HomeAssistant, mock_entry: MockConfigEntry) -> None:
    result = await mock_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    with (
        patch(FLOW_API) as api_cls,
        patch(FLOW_PARSE, return_value=DEVICE),
        patch(SETUP, return_value=True),
    ):
        _ok_api(api_cls)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**ENTRY_DATA, "host": "192.168.0.2"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_entry.data["host"] == "192.168.0.2"


async def test_options_settings(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "settings"}
    )
    assert result["step_id"] == "settings"
    with patch(SETUP, return_value=True):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_SCAN_INTERVAL: 60, "consider_home": 300, "track_unknown": False},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options[CONF_SCAN_INTERVAL] == 60
    assert mock_entry.options["consider_home"] == 300
    assert mock_entry.options["track_unknown"] is False


async def test_options_debug_report(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "debug"}
    )
    assert result["step_id"] == "debug"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "debug_written"
    assert mock_api.async_raw.await_count > 0


def _ssdp(location: str = "http://192.168.0.1:5000/rootDesc.xml") -> SsdpServiceInfo:
    return SsdpServiceInfo(
        ssdp_usn="uuid:test::urn:schemas-upnp-org:device:InternetGatewayDevice:1",
        ssdp_st="urn:schemas-upnp-org:device:InternetGatewayDevice:1",
        ssdp_location=location,
        upnp={"manufacturer": "D-Link", "modelName": "R32"},
    )


async def test_ssdp_discovery_creates_entry(hass: HomeAssistant) -> None:
    with patch(FLOW_API) as api_cls:
        api_cls.return_value.async_probe_device = AsyncMock(return_value=DEVICE)
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_SSDP}, data=_ssdp()
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    with (
        patch(FLOW_API) as api_cls,
        patch(FLOW_PARSE, return_value=DEVICE),
        patch(SETUP, return_value=True),
    ):
        _ok_api(api_cls)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"username": "Admin", "password": "testpass", "verify_ssl": True},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["host"] == "192.168.0.1"
    assert result["result"].unique_id == ROUTER_MAC


async def test_ssdp_other_router_aborts(hass: HomeAssistant) -> None:
    other = DeviceSettings("DIR-X1860", "1.00", "A1", "Other", "02:00:00:aa:bb:99")
    with patch(FLOW_API) as api_cls:
        api_cls.return_value.async_probe_device = AsyncMock(return_value=other)
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_SSDP}, data=_ssdp()
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"
    with patch(FLOW_API) as api_cls:
        api_cls.return_value.async_probe_device = AsyncMock(
            side_effect=HnapConnectionError("refused")
        )
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_SSDP}, data=_ssdp()
        )
    assert result["reason"] == "not_supported"


async def test_ssdp_updates_address_of_known_router(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        mock_entry, data={**mock_entry.data, "host": "https://192.168.0.1:8443"}
    )
    with (
        patch(FLOW_API) as api_cls,
        patch("homeassistant.config_entries.ConfigEntries.async_schedule_reload"),
    ):
        api_cls.return_value.async_probe_device = AsyncMock(return_value=DEVICE)
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_SSDP},
            data=_ssdp("http://192.168.0.7:5000/rootDesc.xml"),
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert mock_entry.data["host"] == "https://192.168.0.7:8443"
