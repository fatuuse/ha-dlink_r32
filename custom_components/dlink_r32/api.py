"""Async client for the D-Link R32 DHMAPI."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from datetime import UTC, tzinfo
from xml.etree import ElementTree as ET

import aiohttp

from .hnap import (
    ACTION_DEVICE_SETTINGS,
    ACTION_LOGIN,
    ACTION_MULTIPLE,
    ACTION_PROFILES,
    ACTION_REBOOT,
    DEVICE_CALL,
    MAX_RESPONSE_BYTES,
    NO_CONTENT_ACTIONS,
    NO_LOGIN_KEY,
    NULL_CONTENT,
    POLL_GROUP_INTERVALS,
    POLL_GROUPS,
    REQUIRED_ACTIONS,
    Call,
    HnapActionError,
    HnapConnectionError,
    HnapError,
    HnapLockedError,
    HnapLoginRejectedError,
    HnapParseError,
    HnapResponseTooLargeError,
    HnapSessionError,
    HnapTimeoutError,
    HnapUnexpectedPageError,
    HnapUnsupportedError,
    PollGroup,
    build_auth_header,
    build_envelope,
    build_url,
    check_action,
    check_api_body,
    check_http_status,
    content_matches,
    derive_login_password,
    derive_private_key,
    encrypt_content,
    lock_remaining,
    login_call,
    login_request_call,
    parse_device_settings,
    parse_login_challenge,
    parse_profiles,
    parse_router_data,
    parse_xml,
    pause_profile_call,
)
from .models import DeviceSettings, ParentalProfile, RouterData

_LOGGER = logging.getLogger(__name__)


def _session_rejected(err: HnapError) -> bool:
    """Whether an error means the session is gone (sign in again)."""
    if isinstance(err, HnapActionError):
        return err.result.upper() == "ERROR"
    return isinstance(err, (HnapSessionError, HnapUnexpectedPageError))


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
        # Last data and when each poll group was last fetched (monotonic).
        self._last: RouterData | None = None
        self._fetched: dict[PollGroup, float] = {}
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
                allow_redirects=False,
            ) as response:
                status = response.status
                response_content = response.headers.get("API-Content")
                location = response.headers.get("Location", "")
                if (response.content_length or 0) > MAX_RESPONSE_BYTES:
                    raise HnapResponseTooLargeError("Response larger than allowed")
                # read(n) returns as soon as *some* data has arrived (often
                # one TCP segment), so read chunks until the end.
                buffer = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    buffer += chunk
                    if len(buffer) > MAX_RESPONSE_BYTES:
                        break
                body = bytes(buffer)
                charset = response.charset or "utf-8"
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug(
                "%s failed after %.0f ms: %s",
                action,
                (time.monotonic() - started) * 1000,
                type(err).__name__,
            )
            if isinstance(err, TimeoutError):
                raise HnapTimeoutError("No answer in time") from err
            raise HnapConnectionError(str(err) or type(err).__name__) from err
        _LOGGER.debug(
            "%s -> HTTP %s, %d bytes, %.0f ms",
            action,
            status,
            len(body),
            (time.monotonic() - started) * 1000,
        )
        if len(body) > MAX_RESPONSE_BYTES:
            raise HnapResponseTooLargeError("Response larger than allowed")
        check_http_status(status, location, self._url)
        try:
            text = body.decode(charset, errors="replace")
        except LookupError:  # unknown charset in the header
            text = body.decode("utf-8", errors="replace")
        check_api_body(text)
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
            raise HnapLoginRejectedError("Login rejected") from err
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
            raise HnapSessionError("Not signed in")
        text, response_content = await self._post(
            action, envelope, self._content_header(action, envelope)
        )
        self._check_response_content(action, text, response_content)
        root = parse_xml(text)
        check_action(root, action)
        return root

    async def _call(self, action: str, envelope: str) -> ET.Element:
        """Run an action; sign in first if needed and once more if rejected.

        A connection error drops the session: after a router restart or a
        long outage the old cookie is gone, so the next call signs in anew.
        A web page again right after a fresh sign-in is reported as a session
        error, not as wrong credentials, so it does not start reauth. ERROR
        again with a fresh session means the action itself is not supported.
        """
        async with self._lock:
            try:
                if self._private_key is None:
                    await self._login()
                try:
                    return await self._call_once(action, envelope)
                except (
                    HnapSessionError,
                    HnapUnexpectedPageError,
                    HnapActionError,
                ) as err:
                    if not _session_rejected(err):
                        raise
                    _LOGGER.debug("Session rejected for %s, signing in again", action)
                    await self._login()
                    try:
                        return await self._call_once(action, envelope)
                    except HnapUnexpectedPageError as again:
                        # Still no API answer with a brand-new session.
                        raise HnapSessionError(str(again)) from again
            except HnapConnectionError:
                self._private_key = None
                self._cookie = None
                # The router may have restarted (or been updated): fetch all
                # groups again on the next refresh.
                self._fetched.clear()
                raise

    async def async_probe_device(self) -> DeviceSettings:
        """GetDeviceSettings without signing in (the router allows it).

        Used by discovery to check that a router is an R32 before asking for
        the password.
        """
        envelope = build_envelope(DEVICE_CALL)
        text, _ = await self._post(ACTION_DEVICE_SETTINGS, envelope, NULL_CONTENT)
        root = parse_xml(text)
        check_action(root, ACTION_DEVICE_SETTINGS)
        return parse_device_settings(root)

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

    @property
    def supported_actions(self) -> frozenset[str]:
        """Actions the router lists in GetDeviceSettings (empty until known)."""
        return self._last.device.actions if self._last else frozenset()

    def supports(self, action: str) -> bool:
        """Whether the router lists an action; True while the list is unknown."""
        actions = self.supported_actions
        return not actions or action in actions

    def _due_groups(self, now: float) -> list[PollGroup]:
        if self._last is None:
            return list(PollGroup)  # start-up: everything
        return [
            group
            for group, interval in POLL_GROUP_INTERVALS.items()
            if group not in self._fetched or now - self._fetched[group] >= interval
        ]

    def _remember(
        self, data: RouterData, groups: list[PollGroup], now: float
    ) -> RouterData:
        self._last = data
        for group in groups:
            self._fetched[group] = now
        return data

    async def async_fetch_data(self, tz: tzinfo = UTC) -> RouterData:
        """Fetch one refresh: the fast group always, slower groups when due."""
        now = time.monotonic()
        groups = self._due_groups(now)
        calls = [call for group in groups for call in POLL_GROUPS[group]]
        if self._multiple_supported:
            try:
                root = await self.async_call_multiple(calls)
                return self._remember(
                    parse_router_data(root, tz, self._last), groups, now
                )
            except (HnapActionError, HnapUnsupportedError) as err:
                # Only when the router says it cannot batch; a broken or cut-off
                # answer is reported as such and the next refresh batches again.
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
        return self._remember(parse_router_data(merged, tz, self._last), groups, now)

    async def async_device_settings_raw(self) -> str:
        """GetDeviceSettings (lists the supported actions)."""
        return await self.async_raw(Call(ACTION_DEVICE_SETTINGS))

    def _require(self, action: str) -> None:
        if not self.supports(action):
            raise HnapUnsupportedError(f"{action} is not offered by this router")

    async def async_reboot(self) -> None:
        """Reboot the router."""
        self._require(ACTION_REBOOT)
        await self.async_call(Call(ACTION_REBOOT))

    async def async_get_profiles(self) -> list[ParentalProfile]:
        """Parental control profiles."""
        self._require(ACTION_PROFILES)
        return parse_profiles(await self.async_call(Call(ACTION_PROFILES)))

    async def async_set_profile_pause(self, uuid: str, paused: bool) -> None:
        """Pause or resume internet for a profile."""
        call = pause_profile_call(uuid, paused)
        self._require(call.action)
        await self.async_call(call)
