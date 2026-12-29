"""Parental control profile services."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.auth.models import User
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dlink_r32.const import (
    DOMAIN,
    SERVICE_GET_PROFILES,
    SERVICE_PAUSE_PROFILE,
)
from custom_components.dlink_r32.hnap import HnapActionError, HnapConnectionError

from .conftest import ROUTER_MAC, setup_integration


async def test_pause_profile_by_name(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    await hass.services.async_call(
        DOMAIN,
        SERVICE_PAUSE_PROFILE,
        {"profile": "test kids", "paused": True},
        blocking=True,
    )
    mock_api.async_set_profile_pause.assert_awaited_once_with("uuid-kids", True)


async def test_resume_profile_by_uuid(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    await hass.services.async_call(
        DOMAIN,
        SERVICE_PAUSE_PROFILE,
        {"profile": "uuid-guests", "paused": False},
        blocking=True,
    )
    mock_api.async_set_profile_pause.assert_awaited_once_with("uuid-guests", False)


async def test_unknown_profile(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN, SERVICE_PAUSE_PROFILE, {"profile": "nobody"}, blocking=True
        )
    mock_api.async_set_profile_pause.assert_not_awaited()


async def test_pause_requires_admin(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api: MagicMock,
    hass_read_only_user: User,
) -> None:
    await setup_integration(hass, mock_entry)
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PAUSE_PROFILE,
            {"profile": "Test Kids"},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    mock_api.async_set_profile_pause.assert_not_awaited()


async def test_get_profiles(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    response = await hass.services.async_call(
        DOMAIN, SERVICE_GET_PROFILES, {}, blocking=True, return_response=True
    )
    assert response == {
        "profiles": [
            {"name": "Test Kids", "uuid": "uuid-kids", "blocked": False, "devices": 1},
            {
                "name": "Test Guests",
                "uuid": "uuid-guests",
                "blocked": True,
                "devices": 0,
            },
        ]
    }


async def test_restart_button_requires_admin(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api: MagicMock,
    hass_read_only_user: User,
    hass_admin_user: User,
) -> None:
    await setup_integration(hass, mock_entry)
    button = er.async_get(hass).async_get_entity_id(
        "button", DOMAIN, f"{ROUTER_MAC}_reboot"
    )
    assert button is not None
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": button},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    mock_api.async_reboot.assert_not_awaited()

    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": button},
        blocking=True,
        context=Context(user_id=hass_admin_user.id),
    )
    await hass.services.async_call(
        "button", "press", {"entity_id": button}, blocking=True
    )  # automation: no user
    assert mock_api.async_reboot.await_count == 2


async def test_restart_without_answer_is_not_an_error(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    """The router drops the connection while restarting: no error shown."""
    await setup_integration(hass, mock_entry)
    button = er.async_get(hass).async_get_entity_id(
        "button", DOMAIN, f"{ROUTER_MAC}_reboot"
    )
    assert button is not None
    mock_api.async_reboot.side_effect = HnapConnectionError("connection reset")
    await hass.services.async_call(
        "button", "press", {"entity_id": button}, blocking=True
    )
    mock_api.async_reboot.side_effect = HnapActionError("Reboot", "FAILED")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "button", "press", {"entity_id": button}, blocking=True
        )
