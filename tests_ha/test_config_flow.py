"""Config flow tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.dlink_r32.const import DOMAIN
from custom_components.dlink_r32.hnap import HnapAuthError, HnapConnectionError
from custom_components.dlink_r32.models import DeviceSettings

USER_INPUT = {
    CONF_HOST: "192.168.0.1",
    CONF_USERNAME: "Admin",
    CONF_PASSWORD: "testpass",
}
DEVICE = DeviceSettings("R32", "1.00", "A1", "Test Router", "02:00:00:aa:bb:01")


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    with (
        patch("custom_components.dlink_r32.config_flow.DlinkR32Api") as api_cls,
        patch(
            "custom_components.dlink_r32.config_flow.parse_device_settings",
            return_value=DEVICE,
        ),
        patch("custom_components.dlink_r32.async_setup_entry", return_value=True),
    ):
        api_cls.return_value.async_login = AsyncMock()
        api_cls.return_value.async_call = AsyncMock()
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "D-Link R32"
    assert result["result"].unique_id == DEVICE.mac


async def test_user_flow_errors(hass: HomeAssistant) -> None:
    for error, key in (
        (HnapAuthError(), "invalid_auth"),
        (HnapConnectionError(), "cannot_connect"),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        with patch("custom_components.dlink_r32.config_flow.DlinkR32Api") as api_cls:
            api_cls.return_value.async_login = AsyncMock(side_effect=error)
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], USER_INPUT
            )
        assert result["errors"] == {"base": key}
