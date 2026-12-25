"""Async client for the D-Link R32 DHMAPI."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from datetime import UTC, tzinfo
from typing import Final
from xml.etree import ElementTree as ET

import aiohttp

from .hnap import (
    ACTION_DEVICE_SETTINGS,
    ACTION_LOGIN,
    ACTION_MULTIPLE,
    ACTION_PROFILES,
    ACTION_REBOOT,
    BASE_POLL_CALLS,
    DEVICE_CALL,
    NO_CONTENT_ACTIONS,
    NO_LOGIN_KEY,
    NULL_CONTENT,
    REQUIRED_ACTIONS,
    Call,
    HnapActionError,
    HnapAuthError,
    HnapConnectionError,
    HnapLockedError,
    HnapParseError,
    build_auth_header,
    build_envelope,
    build_url,
    check_action,
    content_matches,
    derive_login_password,
    derive_private_key,
    encrypt_content,
    lock_remaining,
    login_call,
    login_request_call,
    parse_login_challenge,
    parse_profiles,
    parse_router_data,
    parse_xml,
    pause_profile_call,
)
from .models import DeviceSettings, ParentalProfile, RouterData

_LOGGER = logging.getLogger(__name__)

# GetDeviceSettings returns ~10 kB (every supported action); refresh it hourly.
DEVICE_REFRESH_SECONDS: Final = 3600


class DlinkR32Api:
    """Talk to the router over DHMAPI."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        username: str,
        password: str,
        timeout: float = 15,
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._url = build_url(host)
        self._origin = self._url.removesuffix("/DHMAPI/")
        self._username = username
        self._password = password
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._private_key: str | None = None
        self._cookie: str | None = None
        self._multiple_supported = True
        self._unsupported: set[str] = set()
        self._content_mismatches = 0
        self._device: DeviceSettings | None = None
        self._device_fetched = 0.0
        self._lock = asyncio.Lock()

    @property
    def configuration_url(self) -> str:
        """Router web interface URL."""
        return self._url.removesuffix("DHMAPI/")

    @property
    def multiple_supported(self) -> bool:
        """Whether GetMultipleResults works."""
        return self._multiple_supported

    @property
    def unsupported_actions(self) -> frozenset[str]:
        """Optional actions the firmware rejected."""
        return frozenset(self._unsupported)

    @property
    def content_mismatches(self) -> int:
        """Responses whose API-CONTENT did not match the body."""
        return self._content_mismatches

    def _content_header(self, action: str, envelope: str) -> str:
        """API-CONTENT for a signed-in, non-login request."""
        if self._private_key is None or action in NO_CONTENT_ACTIONS:
            return NULL_CONTENT
        return encrypt_content(self._private_key, envelope)

    async def _post(
        self, action: str, envelope: str, content: str
    ) -> tuple[str, str | None]:
        """Send a request; returns the body and the API-Content response header.

        ``content`` is computed by the caller, so login requests (which carry
        the hashed password) never pass through the API-CONTENT hashing.
        """
        key = self._private_key or NO_LOGIN_KEY
        headers = {
            "Content-Type": "text/xml; charset=utf-8",
            "API-ACTION": action,
            "API-AUTH": build_auth_header(key, action),
            "API-CONTENT": content,
            "X-Requested-With": "XMLHttpRequest",
            "Origin": self._origin,
            "Referer": f"{self._origin}/info/Login.html",
        }
        if self._cookie:
            headers["Cookie"] = f"uid={self._cookie}"
        started = time.monotonic()
        try:
            async with self._session.post(
                self._url,
                data=envelope.encode(),
                headers=headers,
                timeout=self._timeout,
            ) as response:
                text = await response.text()
                status = response.status
                response_content = response.headers.get("API-Content")
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug(
                "%s failed after %.0f ms: %s",
                action,
                (time.monotonic() - started) * 1000,
                type(err).__name__,
            )
            raise HnapConnectionError(str(err) or type(err).__name__) from err
        _LOGGER.debug(
            "%s -> HTTP %s, %d bytes, %.0f ms",
            action,
            status,
            len(text),
            (time.monotonic() - started) * 1000,
        )
        if status in (401, 403):
            raise HnapAuthError(f"HTTP {status}")
        if status >= 400:
            raise HnapConnectionError(f"HTTP {status}")
        return text, response_content

    async def _login(self) -> None:
        self._private_key = None
        self._cookie = None
        text, _ = await self._post(
            ACTION_LOGIN,
            build_envelope(login_request_call(self._username)),
            NULL_CONTENT,
        )
        root = parse_xml(text)
        if (locked := lock_remaining(root)) > 0:
            raise HnapLockedError(f"Sign-in blocked for {locked} s")
        challenge = parse_login_challenge(root)
        private_key = derive_private_key(challenge, self._password)
        self._cookie = challenge.cookie
        self._private_key = private_key
        text, _ = await self._post(
            ACTION_LOGIN,
            build_envelope(
                login_call(
                    self._username, derive_login_password(private_key, challenge)
                )
            ),
            NULL_CONTENT,
        )
        root = parse_xml(text)
        try:
            check_action(root, ACTION_LOGIN)
        except HnapActionError as err:
            self._private_key = None
            self._cookie = None
            if (locked := lock_remaining(root)) > 0:
                raise HnapLockedError(f"Sign-in blocked for {locked} s") from err
            # The router sends no Date header, so a clock problem cannot be told
            # apart from a wrong password; the timestamp is part of API-AUTH.
            _LOGGER.debug(
                "Login rejected. If the password is right, check that the Home "
                "Assistant clock is correct (now %s UTC)",
                time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
            )
            raise HnapAuthError("Login rejected") from err
        _LOGGER.debug("Signed in")

    def _check_response_content(
        self, action: str, text: str, response_content: str | None
    ) -> None:
        """Count responses whose API-Content does not match (debug only)."""
        if (
            self._private_key
            and action not in NO_CONTENT_ACTIONS
            and response_content
            and not content_matches(self._private_key, response_content, text)
        ):
            self._content_mismatches += 1
            _LOGGER.debug("API-CONTENT did not match the %s response", action)

    async def _call_once(self, action: str, envelope: str) -> ET.Element:
        if self._private_key is None:
            raise HnapAuthError("Not signed in")
        text, response_content = await self._post(
            action, envelope, self._content_header(action, envelope)
        )
        self._check_response_content(action, text, response_content)
        root = parse_xml(text)
        check_action(root, action)
        return root

    async def _call(self, action: str, envelope: str) -> ET.Element:
        async with self._lock:
            if self._private_key is None:
                await self._login()
            try:
                return await self._call_once(action, envelope)
            except (HnapAuthError, HnapActionError) as err:
                if isinstance(err, HnapActionError) and err.result.upper() != "ERROR":
                    raise
                _LOGGER.debug("Session rejected for %s, signing in again", action)
                await self._login()
                return await self._call_once(action, envelope)

    async def async_login(self) -> None:
        """Sign in (validates credentials)."""
        async with self._lock:
            await self._login()

    async def async_call(self, call: Call) -> ET.Element:
        """Run one action."""
        return await self._call(call.action, build_envelope(call))

    async def async_call_multiple(self, calls: Sequence[Call]) -> ET.Element:
        """Run several actions in one GetMultipleResults request."""
        return await self._call(ACTION_MULTIPLE, build_envelope(calls, multiple=True))

    async def async_raw(self, call: Call) -> str:
        """Return the raw response of an action (debug)."""
        async with self._lock:
            if self._private_key is None:
                await self._login()
            envelope = build_envelope(call)
            text, _ = await self._post(
                call.action, envelope, self._content_header(call.action, envelope)
            )
            return text

    def _device_due(self) -> bool:
        return (
            self._device is None
            or time.monotonic() - self._device_fetched > DEVICE_REFRESH_SECONDS
        )

    def _remember_device(self, data: RouterData, included: bool) -> RouterData:
        if included:
            self._device = data.device
            self._device_fetched = time.monotonic()
        return data

    async def async_fetch_data(self, tz: tzinfo = UTC) -> RouterData:
        """Fetch everything for one refresh, batched when possible."""
        include_device = self._device_due()
        calls = (DEVICE_CALL, *BASE_POLL_CALLS) if include_device else BASE_POLL_CALLS
        if self._multiple_supported:
            try:
                root = await self.async_call_multiple(calls)
                return self._remember_device(
                    parse_router_data(root, tz, self._device), include_device
                )
            except (HnapActionError, HnapParseError) as err:
                _LOGGER.debug("Batch request not usable (%s), using single calls", err)
                self._multiple_supported = False

        merged = ET.Element("Merged")
        for call in calls:
            if call.action in self._unsupported:
                continue
            try:
                merged.append(await self.async_call(call))
            except (HnapActionError, HnapParseError):
                if call.action in REQUIRED_ACTIONS:
                    raise
                _LOGGER.debug("Optional action %s not supported", call.action)
                self._unsupported.add(call.action)
        return self._remember_device(
            parse_router_data(merged, tz, self._device), include_device
        )

    async def async_device_settings_raw(self) -> str:
        """GetDeviceSettings (lists the supported actions)."""
        return await self.async_raw(Call(ACTION_DEVICE_SETTINGS))

    async def async_reboot(self) -> None:
        """Reboot the router."""
        await self.async_call(Call(ACTION_REBOOT))

    async def async_get_profiles(self) -> list[ParentalProfile]:
        """Parental control profiles."""
        return parse_profiles(await self.async_call(Call(ACTION_PROFILES)))

    async def async_set_profile_pause(self, uuid: str, paused: bool) -> None:
        """Pause or resume internet for a profile."""
        await self.async_call(pause_profile_call(uuid, paused))
