"""Tests for the async API client against a fake DHMAPI router (no network)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import TracebackType
from typing import Self

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import fixture

from dlink_r32 import hnap
from dlink_r32.api import DlinkR32Api

PASSWORD = "testpass"
CHALLENGE = hnap.LoginChallenge("TESTCHALLENGE000", "TESTCOOKIE", "TESTPUBLICKEY000")


class FakeResponse:
    """Minimal aiohttp response."""

    def __init__(self, text: str, headers: dict[str, str] | None = None) -> None:
        self.status = 200
        self._text = text
        self.headers = headers or {}

    async def text(self) -> str:
        return self._text

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None


def _result(action: str, result: str, extra: str = "") -> str:
    return (
        f"<Envelope><Body><{action}Response><{action}Result>{result}"
        f"</{action}Result>{extra}</{action}Response></Body></Envelope>"
    )


class FakeRouter:
    """Fake DHMAPI router that checks API-AUTH and API-CONTENT."""

    def __init__(self, *, batch: bool = True, locked: int = 0) -> None:
        self.batch = batch
        self.locked = locked
        self.actions: list[str] = []
        self.bodies: list[str] = []
        self.private_key = hnap.derive_private_key(CHALLENGE, PASSWORD)

    def _auth_ok(self, key: str, action: str, headers: dict[str, str]) -> bool:
        value, ts = headers["API-AUTH"].split(" ")
        return hnap.build_auth_header(key, action, int(ts)).split(" ")[0] == value

    def post(
        self, url: str, *, data: bytes, headers: dict[str, str], timeout: object
    ) -> FakeResponse:
        assert url.endswith("/DHMAPI/")
        action = headers["API-ACTION"]
        self.actions.append(action)
        body = data.decode()
        self.bodies.append(body)
        if action == hnap.ACTION_LOGIN:
            if "<Action>request</Action>" in body:
                assert self._auth_ok(hnap.NO_LOGIN_KEY, action, headers)
                if self.locked:
                    return FakeResponse(
                        _result(
                            action,
                            "OK",
                            f"<LockRemaining>{self.locked}</LockRemaining>",
                        )
                    )
                return FakeResponse(fixture("login_challenge.xml"))
            assert headers["API-CONTENT"] == "null"
            assert headers["Cookie"] == "uid=TESTCOOKIE"
            expected = hnap.derive_login_password(self.private_key, CHALLENGE)
            ok = self._auth_ok(self.private_key, action, headers) and (
                f"<LoginPassword>{expected}</LoginPassword>" in body
            )
            return FakeResponse(_result(action, "success" if ok else "FAILED"))
        if not self._auth_ok(self.private_key, action, headers):
            return FakeResponse(_result(action, "ERROR"))
        if action != hnap.ACTION_DEVICE_SETTINGS:
            assert hnap.content_matches(self.private_key, headers["API-CONTENT"], body)
        if action == hnap.ACTION_MULTIPLE:
            if not self.batch:
                return FakeResponse(_result(action, "ERROR"))
            text = fixture("multiple.xml")
            return FakeResponse(
                text, {"API-Content": hnap.encrypt_content(self.private_key, text)}
            )
        if action == hnap.ACTION_CLIENT_INFO:
            return FakeResponse(
                _result(
                    action,
                    "OK",
                    "<ClientInfoLists><ClientInfov2><MacAddress>02:00:00:00:00:09"
                    "</MacAddress><Type>LAN</Type></ClientInfov2></ClientInfoLists>",
                )
            )
        if action == hnap.ACTION_DEVICE_SETTINGS:
            return FakeResponse(_result(action, "OK", "<ModelName>R32</ModelName>"))
        if action == hnap.ACTION_PROFILES:
            return FakeResponse(fixture("profiles.xml"))
        if action == hnap.ACTION_PAUSE_PROFILE:
            return FakeResponse(_result(action, "OK"))
        return FakeResponse(_result(action, "ERROR"))


def _api(router: FakeRouter, password: str = PASSWORD) -> DlinkR32Api:
    return DlinkR32Api(router, "192.168.0.1", "Admin", password)  # type: ignore[arg-type]


def test_login_and_batch_fetch() -> None:
    router = FakeRouter()
    api = _api(router)
    data = asyncio.run(api.async_fetch_data())
    assert data.connected_clients == 3
    assert len(data.interfaces) == 4
    assert router.actions == ["Login", "Login", "GetMultipleResults"]
    assert api.content_mismatches == 0


def test_device_settings_only_when_due() -> None:
    router = FakeRouter()
    api = _api(router)
    asyncio.run(api.async_fetch_data())
    assert "<GetDeviceSettings/>" in router.bodies[-1]
    data = asyncio.run(api.async_fetch_data())
    assert "<GetDeviceSettings/>" not in router.bodies[-1]
    assert data.device.model == "R32"  # cached
    api._device_fetched -= 3601
    asyncio.run(api.async_fetch_data())
    assert "<GetDeviceSettings/>" in router.bodies[-1]


def test_profiles_and_pause() -> None:
    router = FakeRouter()
    api = _api(router)
    profiles = asyncio.run(api.async_get_profiles())
    assert [p.name for p in profiles] == ["Test Kids", "Test Guests"]
    assert profiles[0].blocked is True
    assert profiles[0].devices == ("02:00:00:00:01:01", "02:00:00:00:02:02")
    asyncio.run(api.async_set_profile_pause(profiles[0].uuid, True))
    body = router.bodies[-1]
    assert "<SetParentalControlv2ProfileInternetPause>" in body
    assert f"<UUID>{profiles[0].uuid}</UUID><Enabled>true</Enabled>" in body


def test_fallback_to_single_calls() -> None:
    router = FakeRouter(batch=False)
    api = _api(router)
    data = asyncio.run(api.async_fetch_data())
    assert api.multiple_supported is False
    assert list(data.clients) == ["02:00:00:00:00:09"]
    assert data.device.model == "R32"
    assert hnap.ACTION_WAN_STATUS in api.unsupported_actions
    router.actions.clear()
    asyncio.run(api.async_fetch_data())
    assert hnap.ACTION_MULTIPLE not in router.actions
    assert hnap.ACTION_WAN_STATUS not in router.actions


def test_wrong_password_raises_auth_error_once() -> None:
    router = FakeRouter()
    api = _api(router, "wrong")
    try:
        asyncio.run(api.async_login())
    except hnap.HnapAuthError:
        assert router.actions.count("Login") == 2  # one attempt, no retries
        return
    raise AssertionError("expected HnapAuthError")


def test_locked_router() -> None:
    api = _api(FakeRouter(locked=60))
    try:
        asyncio.run(api.async_login())
    except hnap.HnapLockedError:
        return
    raise AssertionError("expected HnapLockedError")


if __name__ == "__main__":
    for name, func in list(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"ok {name}")
