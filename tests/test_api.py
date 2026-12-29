"""Tests for the async API client against a fake DHMAPI router (no network)."""

from __future__ import annotations

import asyncio
import contextlib
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from types import TracebackType
from typing import Self

sys.path.insert(0, str(Path(__file__).resolve().parent))

import aiohttp
from helpers import fixture

from dlink_r32 import hnap
from dlink_r32.api import DlinkR32Api

PASSWORD = "testpass"
CHALLENGE = hnap.LoginChallenge("TESTCHALLENGE000", "TESTCOOKIE", "TESTPUBLICKEY000")


class FakeResponse:
    """Minimal aiohttp response."""

    def __init__(
        self, text: str, headers: dict[str, str] | None = None, status: int = 200
    ) -> None:
        self.status = status
        self._body = text.encode()
        self.headers = headers or {}
        self.charset = "utf-8"
        self.content_length = len(self._body)
        self.content = self

    async def read(self, limit: int = -1) -> bytes:
        # Like aiohttp: read(n) may return just the first segment.
        return self._body[:1400] if limit >= 0 else self._body

    async def iter_chunked(self, size: int) -> AsyncIterator[bytes]:
        # Real answers arrive in TCP-segment sized pieces.
        for start in range(0, len(self._body), 1400):
            yield self._body[start : start + 1400]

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
        # Session state: a restart forgets it; an outage refuses connections.
        self.session_valid = False
        self.down = 0
        self.login_pages = 0
        self.actions: list[str] = []
        self.bodies: list[str] = []
        self.private_key = hnap.derive_private_key(CHALLENGE, PASSWORD)

    def _auth_ok(self, key: str, action: str, headers: dict[str, str]) -> bool:
        value, ts = headers["API-AUTH"].split(" ")
        return hnap.build_auth_header(key, action, int(ts)).split(" ")[0] == value

    def restart(self) -> None:
        """Router reboot: the old session is gone."""
        self.session_valid = False

    def post(
        self,
        url: str,
        *,
        data: bytes,
        headers: dict[str, str],
        timeout: object,
        allow_redirects: bool = True,
    ) -> FakeResponse:
        assert url.endswith("/DHMAPI/")
        assert allow_redirects is False
        if self.down:
            self.down -= 1
            raise aiohttp.ClientError("connection refused")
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
            self.session_valid = ok
            return FakeResponse(_result(action, "success" if ok else "FAILED"))
        if action == hnap.ACTION_DEVICE_SETTINGS and not self.session_valid:
            # Like the router: device settings are readable before sign-in.
            assert self._auth_ok(hnap.NO_LOGIN_KEY, action, headers)
            assert headers["API-CONTENT"] == "null"
            return FakeResponse(
                _result(
                    action,
                    "OK",
                    "<ModelName>R32</ModelName>"
                    "<DeviceMACAddress>02:00:00:AA:BB:01</DeviceMACAddress>",
                )
            )
        if self.login_pages:
            self.login_pages -= 1
            self.session_valid = False
            return FakeResponse("<!DOCTYPE html><html><body>Login</body></html>")
        if not self.session_valid or not self._auth_ok(
            self.private_key, action, headers
        ):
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


def test_poll_groups_when_due() -> None:
    """Start-up fetches everything; then uptime every 5 min, device every 72 h."""
    router = FakeRouter()
    api = _api(router)
    asyncio.run(api.async_fetch_data())
    assert "<GetDeviceSettings/>" in router.bodies[-1]
    assert "<GetInternetConnUpTime/>" in router.bodies[-1]
    data = asyncio.run(api.async_fetch_data())
    assert "<GetDeviceSettings/>" not in router.bodies[-1]
    assert "<GetInternetConnUpTime/>" not in router.bodies[-1]
    assert "<GetClientInfov2/>" in router.bodies[-1]
    assert data.device.model == "R32"  # cached
    api._fetched[hnap.PollGroup.UPTIME] -= 301
    asyncio.run(api.async_fetch_data())
    assert "<GetInternetConnUpTime/>" in router.bodies[-1]
    assert "<GetDeviceSettings/>" not in router.bodies[-1]
    api._fetched[hnap.PollGroup.DEVICE] -= 72 * 3600 + 1
    asyncio.run(api.async_fetch_data())
    assert "<GetDeviceSettings/>" in router.bodies[-1]


def test_all_groups_after_reconnect() -> None:
    """After a connection error (possible restart) every group is fetched."""
    router = FakeRouter()
    api = _api(router)

    async def run() -> None:
        await api.async_fetch_data()
        await api.async_fetch_data()
        router.down = 1
        with contextlib.suppress(hnap.HnapConnectionError):
            await api.async_fetch_data()
        await api.async_fetch_data()

    asyncio.run(run())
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


def test_reconnect_after_router_restart() -> None:
    """A restart invalidates the session; the next call signs in again."""
    router = FakeRouter()
    api = _api(router)

    async def run() -> None:
        await api.async_fetch_data()
        router.restart()
        data = await api.async_fetch_data()
        assert data.connected_clients == 3

    asyncio.run(run())
    assert router.actions.count("Login") == 4  # two sign-ins, two steps each


def test_reconnect_after_long_outage() -> None:
    """Connection errors drop the session; recovery signs in fresh."""
    router = FakeRouter()
    api = _api(router)

    async def run() -> None:
        await api.async_fetch_data()
        router.down = 5
        router.restart()  # the router rebooted during the outage
        for _ in range(5):
            try:
                await api.async_fetch_data()
            except hnap.HnapConnectionError:
                pass
            else:
                raise AssertionError("expected HnapConnectionError")
        before = len(router.actions)
        data = await api.async_fetch_data()
        assert data.connected_clients == 3
        # Signed in at once instead of first failing with the old session.
        assert router.actions[before:] == ["Login", "Login", "GetMultipleResults"]

    asyncio.run(run())


def test_login_page_means_new_session() -> None:
    """A web page instead of XML (session gone) leads to a new sign-in."""
    router = FakeRouter()
    api = _api(router)

    async def run() -> None:
        await api.async_fetch_data()
        router.login_pages = 1
        data = await api.async_fetch_data()
        assert data.connected_clients == 3

    asyncio.run(run())


def test_session_rejected_twice_is_not_wrong_password() -> None:
    """If a fresh session is rejected too, it is a session error (no reauth)."""
    router = FakeRouter()
    api = _api(router)

    async def run() -> None:
        await api.async_fetch_data()
        router.login_pages = 2  # a web page even with a fresh session
        try:
            await api.async_call(hnap.Call(hnap.ACTION_CLIENT_INFO))
        except hnap.HnapSessionError:
            return
        raise AssertionError("expected HnapSessionError")

    asyncio.run(run())


def test_http_errors_are_classified() -> None:
    cases: list[tuple[int, str, type[Exception]]] = [
        (302, "https://192.168.0.1/", hnap.HnapRedirectError),
        (401, "", hnap.HnapSessionError),
        (404, "", hnap.HnapUnsupportedError),
        (503, "", hnap.HnapRouterBusyError),
        (500, "", hnap.HnapConnectionError),
    ]
    for status, location, expected in cases:
        try:
            hnap.check_http_status(status, location, "http://192.168.0.1/DHMAPI/")
        except expected as err:
            if status == 302:
                assert isinstance(err, hnap.HnapRedirectError) and err.to_https
            continue
        raise AssertionError(f"HTTP {status}: expected {expected.__name__}")
    hnap.check_http_status(200, "", "http://192.168.0.1/DHMAPI/")


def test_oversized_response_rejected() -> None:
    class BigRouter(FakeRouter):
        def post(self, url: str, **kwargs: object) -> FakeResponse:  # type: ignore[override]
            return FakeResponse("<x>" + "a" * (hnap.MAX_RESPONSE_BYTES + 10) + "</x>")

    api = _api(BigRouter())
    try:
        asyncio.run(api.async_login())
    except hnap.HnapResponseTooLargeError:
        return
    raise AssertionError("expected HnapResponseTooLargeError")


def test_large_answer_read_completely() -> None:
    """Answers larger than one TCP segment are read to the end (0.0.8 bug)."""
    router = FakeRouter()
    api = _api(router)
    data = asyncio.run(api.async_fetch_data())
    assert data.connected_clients == 3
    assert api.multiple_supported


def test_broken_batch_answer_keeps_batching() -> None:
    """A cut-off batch answer is an error, but batching is not turned off."""
    router = FakeRouter()
    api = _api(router)
    asyncio.run(api.async_fetch_data())

    original = router.post

    def cut(url: str, **kwargs: object) -> FakeResponse:
        response = original(url, **kwargs)  # type: ignore[arg-type]
        if "GetMultipleResults" in str(kwargs.get("headers")):
            response._body = response._body[:200]
        return response

    router.post = cut  # type: ignore[method-assign]
    try:
        asyncio.run(api.async_fetch_data())
    except hnap.HnapParseError:
        pass
    else:
        raise AssertionError("expected HnapParseError")
    assert api.multiple_supported


def test_probe_device_without_login() -> None:
    """Discovery reads the model before any sign-in."""
    router = FakeRouter()
    device = asyncio.run(_api(router).async_probe_device())
    assert device.model == "R32"
    assert device.mac == "02:00:00:aa:bb:01"
    assert router.actions == [hnap.ACTION_DEVICE_SETTINGS]
