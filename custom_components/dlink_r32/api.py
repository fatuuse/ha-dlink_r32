"""Async client for the D-Link R32 DHMAPI."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, tzinfo
from xml.etree import ElementTree as ET

import aiohttp

from .hnap import (
    ACTION_DEVICE_SETTINGS,
    ACTION_LOGIN,
    ACTION_MULTIPLE,
    ACTION_REBOOT,
    NO_CONTENT_ACTIONS,
    NO_LOGIN_KEY,
    NULL_CONTENT,
    POLL_CALLS,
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
    parse_router_data,
    parse_xml,
)
from .models import RouterData

_LOGGER = logging.getLogger(__name__)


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

    async def _post(self, action: str, envelope: str) -> str:
        key = self._private_key or NO_LOGIN_KEY
        content = NULL_CONTENT
        if self._private_key and action not in NO_CONTENT_ACTIONS:
            content = encrypt_content(self._private_key, envelope)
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
        _LOGGER.debug("Request %s", action)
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
            raise HnapConnectionError(str(err) or type(err).__name__) from err
        if status in (401, 403):
            raise HnapAuthError(f"HTTP {status}")
        if status >= 400:
            raise HnapConnectionError(f"HTTP {status}")
        if (
            self._private_key
            and action not in NO_CONTENT_ACTIONS
            and response_content
            and not content_matches(self._private_key, response_content, text)
        ):
            self._content_mismatches += 1
            _LOGGER.debug("API-CONTENT did not match the %s response", action)
        return text

    async def _login(self) -> None:
        self._private_key = None
        self._cookie = None
        text = await self._post(
            ACTION_LOGIN, build_envelope(login_request_call(self._username))
        )
        root = parse_xml(text)
        if (locked := lock_remaining(root)) > 0:
            raise HnapLockedError(f"Sign-in blocked for {locked} s")
        challenge = parse_login_challenge(root)
        private_key = derive_private_key(challenge, self._password)
        self._cookie = challenge.cookie
        self._private_key = private_key
        text = await self._post(
            ACTION_LOGIN,
            build_envelope(
                login_call(
                    self._username, derive_login_password(private_key, challenge)
                )
            ),
        )
        root = parse_xml(text)
        try:
            check_action(root, ACTION_LOGIN)
        except HnapActionError as err:
            self._private_key = None
            self._cookie = None
            if (locked := lock_remaining(root)) > 0:
                raise HnapLockedError(f"Sign-in blocked for {locked} s") from err
            raise HnapAuthError("Login rejected") from err
        _LOGGER.debug("Signed in")

    async def _call_once(self, action: str, envelope: str) -> ET.Element:
        if self._private_key is None:
            raise HnapAuthError("Not signed in")
        root = parse_xml(await self._post(action, envelope))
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
            return await self._post(call.action, build_envelope(call))

    async def async_fetch_data(self, tz: tzinfo = UTC) -> RouterData:
        """Fetch everything for one refresh, batched when possible."""
        if self._multiple_supported:
            try:
                return parse_router_data(await self.async_call_multiple(POLL_CALLS), tz)
            except (HnapActionError, HnapParseError) as err:
                _LOGGER.debug("Batch request not usable (%s), using single calls", err)
                self._multiple_supported = False

        merged = ET.Element("Merged")
        for call in POLL_CALLS:
            if call.action in self._unsupported:
                continue
            try:
                merged.append(await self.async_call(call))
            except (HnapActionError, HnapParseError):
                if call.action in REQUIRED_ACTIONS:
                    raise
                _LOGGER.debug("Optional action %s not supported", call.action)
                self._unsupported.add(call.action)
        return parse_router_data(merged, tz)

    async def async_device_settings_raw(self) -> str:
        """GetDeviceSettings (lists the supported actions)."""
        return await self.async_raw(Call(ACTION_DEVICE_SETTINGS))

    async def async_reboot(self) -> None:
        """Reboot the router."""
        await self.async_call(Call(ACTION_REBOOT))
