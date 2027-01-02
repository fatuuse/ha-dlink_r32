"""Internet switches per parental control profile."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.auth.models import User
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import Context, HomeAssistant, State
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dlink_r32 import coordinator
from custom_components.dlink_r32.const import DOMAIN

from .conftest import PROFILES, ROUTER_MAC, setup_integration
from .test_services import _router_pauses


@pytest.fixture(autouse=True)
def _fast_profile_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(coordinator, "PAUSE_VERIFY_DELAY", 0)
    monkeypatch.setattr(coordinator, "PROFILE_INTERVAL", 0)


def _switch_id(hass: HomeAssistant, uuid: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        "switch", DOMAIN, f"{ROUTER_MAC}_profile_{uuid}"
    )
    assert entity_id is not None
    return entity_id


def _state(hass: HomeAssistant, entity_id: str) -> State:
    state = hass.states.get(entity_id)
    assert state is not None
    return state


async def test_one_switch_per_profile_shows_pause_state(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    kids = _switch_id(hass, "uuid-kids")
    guests = _switch_id(hass, "uuid-guests")
    assert _state(hass, kids).state == STATE_ON
    assert _state(hass, guests).state == STATE_OFF
    attributes = _state(hass, kids).attributes
    assert attributes["uuid"] == "uuid-kids"
    assert attributes["devices"] == list(PROFILES[0].devices)


async def test_turn_off_pauses_profile(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    _router_pauses(mock_api)
    kids = _switch_id(hass, "uuid-kids")
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": kids}, blocking=True
    )
    await hass.async_block_till_done()
    mock_api.async_set_profile_pause.assert_awaited_with("uuid-kids", True)
    assert _state(hass, kids).state == STATE_OFF


async def test_turn_on_resumes_profile(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    _router_pauses(mock_api)
    guests = _switch_id(hass, "uuid-guests")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": guests}, blocking=True
    )
    await hass.async_block_till_done()
    mock_api.async_set_profile_pause.assert_awaited_with("uuid-guests", False)
    assert _state(hass, guests).state == STATE_ON


async def test_switch_requires_admin(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    mock_api: MagicMock,
    hass_read_only_user: User,
) -> None:
    await setup_integration(hass, mock_entry)
    kids = _switch_id(hass, "uuid-kids")
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "switch",
            "turn_off",
            {"entity_id": kids},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    mock_api.async_set_profile_pause.assert_not_awaited()


async def test_switch_unavailable_when_profile_is_removed(
    hass: HomeAssistant, mock_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, mock_entry)
    guests = _switch_id(hass, "uuid-guests")
    mock_api.async_get_profiles.return_value = [PROFILES[0]]
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, guests).state == STATE_UNAVAILABLE
