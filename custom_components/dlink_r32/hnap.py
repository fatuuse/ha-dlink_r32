"""Pure protocol helpers for the D-Link DHMAPI (HNAP-style) API.

The R32 web interface posts SOAP-like XML to ``/DHMAPI/`` with three headers:

* ``API-ACTION``: the action name.
* ``API-AUTH``: HMAC-SHA256(key=private key, msg=timestamp + action) + timestamp.
* ``API-CONTENT``: AES-256-CTR(MD5(body)) with the private key, or ``null``.

No Home Assistant or network imports, so the module can be tested standalone.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, tzinfo
from enum import StrEnum
from typing import Final
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .models import (
    ClientConnection,
    DeviceSettings,
    InterfaceStats,
    ParentalProfile,
    RouterClient,
    RouterData,
    RouterInterface,
    WanInfo,
)

ENDPOINT: Final = "DHMAPI/"
NO_LOGIN_KEY: Final = "withoutloginkey"
NULL_CONTENT: Final = "null"
TIMESTAMP_MODULO: Final = 2_000_000_000_000
PBKDF2_ITERATIONS: Final = 5000
WAN_ID: Final = "WAN01"

ACTION_LOGIN: Final = "Login"
ACTION_MULTIPLE: Final = "GetMultipleResults"
ACTION_DEVICE_SETTINGS: Final = "GetDeviceSettings"
ACTION_CLIENT_INFO: Final = "GetClientInfov2"
ACTION_CLIENT_INFO_LEGACY: Final = "GetClientInfo"
ACTION_WAN_STATUS: Final = "GetWanStatus"
ACTION_WAN_SETTINGS: Final = "GetWanSettings"
ACTION_INTERNET_UPTIME: Final = "GetInternetConnUpTime"
ACTION_INTERFACE_STATS: Final = "GetInterfaceStatistics"
ACTION_REBOOT: Final = "Reboot"
ACTION_PROFILES: Final = "GetProfileListSettingsv1Lite"
ACTION_PAUSE_PROFILE: Final = "SetParentalControlv2ProfileInternetPause"

# Actions that never carry an API-CONTENT hash (as in the web interface).
NO_CONTENT_ACTIONS: Final = frozenset({ACTION_LOGIN, ACTION_DEVICE_SETTINGS})

INTERFACE_NAMES: Final = {
    "WAN": RouterInterface.WAN,
    "LAN": RouterInterface.LAN,
    "WLAN2.4G": RouterInterface.WLAN_2_4,
    "WLAN5G": RouterInterface.WLAN_5,
}

OK_RESULTS: Final = frozenset({"SUCCESS", "REBOOT", "RESTART"})
WAN_CONNECTED_VALUES: Final = frozenset({"CONNECTED", "CONNECT", "UP"})
MAC_CANDIDATE_TAGS: Final = (
    "DeviceMACAddress",
    "DeviceMacAddress",
    "LanMacAddress",
    "MacAddress",
)


@dataclass(frozen=True, slots=True)
class Call:
    """One action with its (already XML) body."""

    action: str
    body: str = ""

    def to_xml(self) -> str:
        """Return the action element."""
        if not self.body:
            return f"<{self.action}/>"
        return f"<{self.action}>{self.body}</{self.action}>"


DEVICE_CALL: Final = Call(ACTION_DEVICE_SETTINGS)


# Polled every refresh. GetDeviceSettings (large: lists every action) is added
# only when the cached device info is old, see DlinkR32Api.
class PollGroup(StrEnum):
    """Calls fetched together, each group at its own pace."""

    FAST = "fast"  # WAN status, clients, traffic: every refresh
    UPTIME = "uptime"  # internet uptime and WAN address
    DEVICE = "device"  # model, firmware, supported actions


POLL_GROUPS: Final[dict[PollGroup, tuple[Call, ...]]] = {
    PollGroup.FAST: (
        Call(ACTION_CLIENT_INFO),
        Call(ACTION_WAN_STATUS),
        *(
            Call(ACTION_INTERFACE_STATS, f"<Interface>{name}</Interface>")
            for name in INTERFACE_NAMES
        ),
    ),
    PollGroup.UPTIME: (
        Call(ACTION_WAN_SETTINGS, f"<WANID>{WAN_ID}</WANID>"),
        Call(ACTION_INTERNET_UPTIME),
    ),
    PollGroup.DEVICE: (DEVICE_CALL,),
}
# Seconds between fetches of a group; 0 = every refresh. The device group is
# also fetched at start-up and after a reconnect (the router may have been
# updated and restarted).
POLL_GROUP_INTERVALS: Final[dict[PollGroup, int]] = {
    PollGroup.FAST: 0,
    PollGroup.UPTIME: 5 * 60,
    PollGroup.DEVICE: 72 * 3600,
}
BASE_POLL_CALLS: Final = (*POLL_GROUPS[PollGroup.FAST], *POLL_GROUPS[PollGroup.UPTIME])
POLL_CALLS: Final = (DEVICE_CALL, *BASE_POLL_CALLS)
REQUIRED_ACTIONS: Final = frozenset({ACTION_DEVICE_SETTINGS, ACTION_CLIENT_INFO})

# Read-only actions probed by the debug report.
DEBUG_CALLS: Final = (
    *POLL_CALLS,
    Call(ACTION_CLIENT_INFO_LEGACY),
    Call(ACTION_PROFILES),
    Call("GetClientStatistics"),
    Call("GetClientTrafficHistory"),
    Call("GetQoSHeavyFlow"),
    Call("GetQoSSettingsv2"),
    Call("GetFirmwareStatus"),
    Call("GetWLanRadios"),
    Call("GetMeshSettings"),
    Call("GetLEDStatus"),
    Call("GetIPv6Status"),
    Call("GetScheduleReboot"),
)

_SENSITIVE_TAG_RE: Final = re.compile(
    r"<(?P<tag>[A-Za-z0-9_]*"
    r"(?i:password|passwd|key|challenge|cookie|captcha|pin|ssid|user|name|serial"
    r"|url|uuid|salt)"
    r"[A-Za-z0-9_]*)>(?P<value>[^<]*)</(?P=tag)>"
)
_KEEP_TAGS: Final = frozenset({"ModelName", "VendorName", "ModelDescription"})
_MAC_RE: Final = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})\b")
_IPV4_RE: Final = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6_RE: Final = re.compile(r"(?<![\w:.])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}")
ALLOWED_SCHEMES: Final = ("http", "https")
_HOST_LABEL_RE: Final = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_SCHEME_ONLY_RE: Final = re.compile(r"^([a-z][a-z0-9+.-]*):([^/]*)", re.IGNORECASE)
# Largest API answer accepted; a full batch from the R32 is about 35 kB.
MAX_RESPONSE_BYTES: Final = 1_048_576


class HnapError(Exception):
    """Base error for router communication."""


class HnapConnectionError(HnapError):
    """The router could not be reached."""


class HnapTimeoutError(HnapConnectionError):
    """The router did not answer in time."""


class HnapRouterBusyError(HnapConnectionError):
    """The router answered 429 or 503 (busy or still starting)."""


class HnapAuthError(HnapError):
    """The router rejected the credentials or session."""


class HnapLoginRejectedError(HnapAuthError):
    """Sign-in was rejected: wrong credentials (or a wrong clock)."""


class HnapSessionError(HnapAuthError):
    """The session is no longer accepted (router restart, expired session)."""


class HnapLockedError(HnapError):
    """The router temporarily blocks sign-in after failed attempts."""


class HnapInvalidHostError(HnapError):
    """The host is not an accepted router address; ``reason`` is a translation key."""

    def __init__(self, reason: str) -> None:
        """Store the reason."""
        super().__init__(reason)
        self.reason = reason


class HnapRedirectError(HnapConnectionError):
    """The router answered with a redirect, e.g. from http:// to https://."""

    def __init__(self, to_https: bool) -> None:
        """Store whether the redirect points to https."""
        super().__init__("redirect to https" if to_https else "redirect")
        self.to_https = to_https


class HnapParseError(HnapError):
    """The response could not be understood."""


class HnapUnsupportedError(HnapParseError):
    """No API at the address (HTTP 404/405/501): not a supported router."""


class HnapResponseTooLargeError(HnapParseError):
    """The response is larger than MAX_RESPONSE_BYTES."""


class HnapUnexpectedPageError(HnapParseError):
    """A web page instead of an API answer, e.g. the sign-in page."""


class HnapActionError(HnapError):
    """The router answered with a non-OK result."""

    def __init__(self, action: str, result: str) -> None:
        """Store action and result."""
        super().__init__(f"{action} returned {result}")
        self.action = action
        self.result = result


@dataclass(frozen=True, slots=True)
class LoginChallenge:
    """First login step answer."""

    challenge: str
    cookie: str
    public_key: str
    salt_hash: str | None = None


# --- request building -------------------------------------------------------


def normalize_host(value: str) -> str:
    """Return ``scheme://host[:port]`` for a router address, or raise.

    Accepts an IP address or host name, optionally with http:// or https://
    and a port. Other schemes, user info, paths, queries and public IP
    addresses are rejected: the router is a device on the local network.
    """
    text = value.strip()
    if not text or any(char.isspace() for char in text):
        raise HnapInvalidHostError("invalid_host")
    if "://" not in text:
        # "javascript:x" is a scheme; "router.local:8080" is a host and port.
        if (match := _SCHEME_ONLY_RE.match(text)) and not match.group(2).isdigit():
            raise HnapInvalidHostError("unsupported_scheme")
        text = f"http://{text}"
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as err:
        raise HnapInvalidHostError("invalid_host") from err
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise HnapInvalidHostError("unsupported_scheme")
    if (
        parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or parts.path not in ("", "/")
        or not parts.hostname
    ):
        raise HnapInvalidHostError("invalid_host")
    host = parts.hostname
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        labels = host.rstrip(".").split(".")
        if len(host) > 253 or not all(_HOST_LABEL_RE.match(label) for label in labels):
            raise HnapInvalidHostError("invalid_host") from None
        netloc = host
    else:
        if (
            address.is_multicast
            or address.is_unspecified
            or not (address.is_private or address.is_link_local or address.is_loopback)
        ):
            raise HnapInvalidHostError("not_local_address")
        netloc = f"[{host}]" if address.version == 6 else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    return f"{parts.scheme.lower()}://{netloc}"


def check_http_status(status: int, location: str, url: str) -> None:
    """Raise the matching error for an HTTP status the API should not return."""
    if 300 <= status < 400:
        raise HnapRedirectError(
            location.lower().startswith("https://") and url.startswith("http://")
        )
    if status in (401, 403):
        raise HnapSessionError(f"HTTP {status}")
    if status in (404, 405, 501):
        # No DHMAPI endpoint: not an R32 (or a different firmware family).
        raise HnapUnsupportedError(f"HTTP {status}: API endpoint not found")
    if status in (429, 503):
        raise HnapRouterBusyError(f"HTTP {status}")
    if status >= 400 or status < 200:
        raise HnapConnectionError(f"HTTP {status}")


def check_api_body(text: str) -> None:
    """Raise if a 2xx answer is not an XML API response (e.g. a web page)."""
    start = text.lstrip()[:256].lower()
    if not start:
        raise HnapUnexpectedPageError("Empty response")
    if start.startswith(("<!doctype html", "<html")):
        raise HnapUnexpectedPageError("Web page instead of an API response")
    if not start.startswith("<"):
        raise HnapParseError("Response is not XML")


def replace_address(host: str, address: str) -> str:
    """``host`` with its address swapped for ``address`` (scheme and port kept).

    Used when discovery finds a configured router at a new IP address, so an
    https:// setup is not downgraded to plain http.
    """
    parts = urlsplit(normalize_host(host))
    try:
        new = str(ipaddress.ip_address(address))  # bare IPv4 or IPv6
    except ValueError:
        new = urlsplit(normalize_host(address)).hostname or address
    netloc = f"[{new}]" if ":" in new else new
    if parts.port is not None:
        netloc = f"{netloc}:{parts.port}"
    return f"{parts.scheme}://{netloc}"


def build_url(host: str) -> str:
    """Return the API endpoint for a host or URL (validated)."""
    return f"{normalize_host(host)}/{ENDPOINT}"


def hmac_sha256_hex(key: str, message: str) -> str:
    """Return an uppercase hex HMAC-SHA256."""
    return hmac.new(key.encode(), message.encode(), hashlib.sha256).hexdigest().upper()


def build_envelope(calls: Iterable[Call] | Call, multiple: bool = False) -> str:
    """Wrap one call, or several in GetMultipleResults, in a SOAP envelope."""
    if isinstance(calls, Call):
        inner = calls.to_xml()
    else:
        items = "".join(call.to_xml() for call in calls)
        inner = f"<{ACTION_MULTIPLE}>{items}</{ACTION_MULTIPLE}>" if multiple else items
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
        'xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
        f"<soap:Body>{inner}</soap:Body></soap:Envelope>"
    )


def pause_profile_call(uuid: str, paused: bool) -> Call:
    """Pause or resume internet for a parental control profile."""
    return Call(
        ACTION_PAUSE_PROFILE,
        f"<UUID>{escape(uuid)}</UUID><Enabled>{'true' if paused else 'false'}"
        "</Enabled>",
    )


def login_request_call(username: str) -> Call:
    """First login step."""
    return Call(
        ACTION_LOGIN,
        "<Action>request</Action>"
        f"<Username>{escape(username)}</Username>"
        "<LoginPassword></LoginPassword><Captcha></Captcha>",
    )


def login_call(username: str, login_password: str) -> Call:
    """Second login step."""
    return Call(
        ACTION_LOGIN,
        "<Action>login</Action>"
        f"<Username>{escape(username)}</Username>"
        f"<LoginPassword>{login_password}</LoginPassword><Captcha></Captcha>",
    )


def derive_private_key(challenge: LoginChallenge, password: str) -> str:
    """Derive the session private key (PBKDF2 first when the router sends a salt)."""
    secret = password
    if challenge.salt_hash:
        derived = hashlib.pbkdf2_hmac(
            "sha1",
            password.encode(),
            challenge.salt_hash.encode(),
            PBKDF2_ITERATIONS,
            32,
        )
        secret = base64.b64encode(derived).decode()
    return hmac_sha256_hex(challenge.public_key + secret, challenge.challenge)


def derive_login_password(private_key: str, challenge: LoginChallenge) -> str:
    """Derive the hashed login password."""
    return hmac_sha256_hex(private_key, challenge.challenge)


def build_auth_header(key: str, action: str, timestamp: int | None = None) -> str:
    """Return the API-AUTH header value."""
    ts = (
        timestamp
        if timestamp is not None
        else int(time.time() * 1000) % TIMESTAMP_MODULO
    )
    return f"{hmac_sha256_hex(key, f'{ts}{action}')} {ts}"


def _key_bytes(private_key: str) -> bytes:
    try:
        key = bytes.fromhex(private_key)
    except ValueError as err:
        raise HnapParseError("Private key is not hex") from err
    if len(key) not in (16, 24, 32):
        raise HnapParseError("Private key has unexpected length")
    return key


_ZERO_BLOCK: Final = bytes(16)


def _ctr_keystream(key: bytes, iv: bytes, blocks: int) -> bytes:
    """AES-CTR keystream with CryptoJS counter rules.

    CryptoJS increments only the last 32-bit word of the counter (it wraps
    without carrying), while standard CTR carries into the whole block. Each
    block therefore gets its own CTR counter: encrypting zeros yields exactly
    AES(counter block).
    """
    algorithm = algorithms.AES(key)
    prefix, counter = iv[:12], int.from_bytes(iv[12:], "big")
    return b"".join(
        Cipher(
            algorithm,
            modes.CTR(prefix + ((counter + i) & 0xFFFFFFFF).to_bytes(4, "big")),
        )
        .encryptor()
        .update(_ZERO_BLOCK)
        for i in range(blocks)
    )


def _xor(data: bytes, stream: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(data, stream, strict=False))


def encrypt_content(private_key: str, body: str, iv: bytes | None = None) -> str:
    """Return the API-CONTENT header value for a request body."""
    key = _key_bytes(private_key)
    iv = iv if iv is not None else os.urandom(16)
    # MD5 is the router's integrity check of the request body, not a password
    # hash; login requests never get an API-CONTENT header.
    digest = hashlib.md5(body.encode(), usedforsecurity=False).hexdigest()
    plain = digest.upper().encode()
    pad = 16 - len(plain) % 16
    plain += bytes([pad]) * pad
    cipher = _xor(plain, _ctr_keystream(key, iv, len(plain) // 16))
    return f"{cipher.hex().upper()} {iv.hex().upper()}"


def decrypt_content(private_key: str, header: str) -> str | None:
    """Decrypt an API-CONTENT header to the MD5 it carries, or None."""
    parts = header.strip().split(" ")
    if len(parts) != 2:
        return None
    try:
        cipher, iv = bytes.fromhex(parts[0]), bytes.fromhex(parts[1])
    except ValueError:
        return None
    if len(iv) != 16 or not cipher or len(cipher) % 16:
        return None
    plain = _xor(cipher, _ctr_keystream(_key_bytes(private_key), iv, len(cipher) // 16))
    pad = plain[-1]
    if not 1 <= pad <= 16:
        return None
    return plain[:-pad].decode("ascii", "replace")


def content_matches(private_key: str, header: str | None, body: str) -> bool:
    """Whether a response API-CONTENT header matches the body."""
    if not header:
        return False
    expected = hashlib.md5(body.encode(), usedforsecurity=False).hexdigest().upper()
    return decrypt_content(private_key, header) == expected


# --- response parsing -------------------------------------------------------


def parse_xml(text: str) -> ET.Element:
    """Parse XML and strip namespaces. DTDs and entities are rejected."""
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise HnapParseError("XML with DTD or entities is not accepted")
    try:
        root = ET.fromstring(text)  # noqa: S314 - DTD/entities rejected above
    except ET.ParseError as err:
        raise HnapParseError("Invalid XML in response") from err
    for element in root.iter():
        if isinstance(element.tag, str) and "}" in element.tag:
            element.tag = element.tag.split("}", 1)[1]
    return root


def _find(root: ET.Element, tag: str) -> ET.Element | None:
    return next(root.iter(tag), None)


def _text(root: ET.Element, tag: str) -> str | None:
    node = _find(root, tag)
    if node is None or node.text is None:
        return None
    value = node.text.strip()
    return value or None


def _int(root: ET.Element, tag: str) -> int | None:
    value = _text(root, tag)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def is_ok_result(result: str) -> bool:
    """OK, OK_CONNECTED, success, ... count as OK."""
    upper = result.upper()
    return upper.startswith("OK") or upper in OK_RESULTS


def check_action(root: ET.Element, action: str) -> ET.Element:
    """Return the action response element or raise."""
    response = _find(root, f"{action}Response")
    if response is None:
        raise HnapParseError(f"Missing {action}Response")
    result = _text(response, f"{action}Result")
    if result is not None and not is_ok_result(result):
        raise HnapActionError(action, result)
    return response


def lock_remaining(root: ET.Element) -> int:
    """Seconds the router blocks sign-in (0 when not locked)."""
    return _int(root, "LockRemaining") or 0


def parse_login_challenge(root: ET.Element) -> LoginChallenge:
    """Parse the first login step."""
    response = check_action(root, ACTION_LOGIN)
    challenge = _text(response, "Challenge")
    cookie = _text(response, "Cookie")
    public_key = _text(response, "PublicKey")
    if not (challenge and cookie and public_key):
        raise HnapParseError("Login challenge incomplete")
    return LoginChallenge(
        challenge=challenge,
        cookie=cookie,
        public_key=public_key,
        salt_hash=_text(response, "SaltHash"),
    )


def normalize_mac(value: str | None) -> str | None:
    """Return a lowercase colon separated MAC, or None."""
    if not value:
        return None
    digits = re.sub(r"[^0-9a-fA-F]", "", value)
    if len(digits) != 12:
        return None
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2)).lower()


def parse_connection(value: str | None) -> ClientConnection:
    """Map the router Type field to a connection kind."""
    if not value:
        return ClientConnection.UNKNOWN
    upper = value.upper()
    if upper == "OFFLINE":
        return ClientConnection.OFFLINE
    if upper.startswith("LAN"):
        return ClientConnection.LAN
    if upper.startswith("WIFI_2"):
        return ClientConnection.WIFI_2_4
    if upper.startswith("WIFI_5"):
        return ClientConnection.WIFI_5
    return ClientConnection.UNKNOWN


def parse_router_time(value: str | None, tz: tzinfo) -> datetime | None:
    """Parse router local time (no zone) as an aware datetime.

    1970-01-01 means "never" on the router.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.year < 2000:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=tz)


def _signal(item: ET.Element, connection: ClientConnection) -> int | None:
    """Wi-Fi signal in percent; 0 or wired means unknown."""
    if connection not in (ClientConnection.WIFI_2_4, ClientConnection.WIFI_5):
        return None
    value = _int(item, "SignalStrength")
    return value or None


def parse_clients(root: ET.Element, tz: tzinfo) -> dict[str, RouterClient]:
    """Parse GetClientInfov2 (or GetClientInfo). Raises if both are missing."""
    try:
        response = check_action(root, ACTION_CLIENT_INFO)
        item_tag = "ClientInfov2"
    except HnapParseError:
        response = check_action(root, ACTION_CLIENT_INFO_LEGACY)
        item_tag = "ClientInfo"
    clients: dict[str, RouterClient] = {}
    for item in response.iter(item_tag):
        mac = normalize_mac(_text(item, "MacAddress"))
        if mac is None:
            continue
        connection = parse_connection(_text(item, "Type"))
        connected = connection is not ClientConnection.OFFLINE
        clients[mac] = RouterClient(
            mac=mac,
            ip=_text(item, "IPv4Address"),
            name=_text(item, "NickName") or _text(item, "DeviceName"),
            connection=connection,
            connected=connected,
            signal=_signal(item, connection),
            blocked=(_text(item, "State") or "").upper() == "BLOCKED",
            last_seen=parse_router_time(_text(item, "LastSeen"), tz),
            tcp_flows=_int(item, "TCPFlows"),
            udp_flows=_int(item, "UDPFlows"),
        )
    return clients


def parse_device_settings(root: ET.Element) -> DeviceSettings:
    """Parse GetDeviceSettings."""
    response = check_action(root, ACTION_DEVICE_SETTINGS)
    mac = next(
        (
            normalized
            for tag in MAC_CANDIDATE_TAGS
            if (normalized := normalize_mac(_text(response, tag)))
        ),
        None,
    )
    return DeviceSettings(
        model=_text(response, "ModelName"),
        firmware=_text(response, "FirmwareVersion"),
        hardware=_text(response, "HardwareVersion"),
        name=_text(response, "DeviceName"),
        mac=mac,
        api_version=_text(response, "Version"),
        actions=parse_soap_actions(response),
    )


def parse_soap_actions(response: ET.Element) -> frozenset[str]:
    """Bare action names from SOAPActions (entries may be full URIs)."""
    container = _find(response, "SOAPActions")
    if container is None:
        return frozenset()
    return frozenset(
        text.rsplit("/", 1)[-1]
        for item in container
        if (text := (item.text or "").strip().strip('"'))
    )


def _optional_response(root: ET.Element, action: str) -> ET.Element | None:
    try:
        return check_action(root, action)
    except HnapError:
        return None


def parse_wan(root: ET.Element) -> WanInfo:
    """Parse optional WAN responses."""
    status_response = _optional_response(root, ACTION_WAN_STATUS)
    settings_response = _optional_response(root, ACTION_WAN_SETTINGS)
    uptime_response = _optional_response(root, ACTION_INTERNET_UPTIME)
    status = None if status_response is None else _text(status_response, "Status")
    connected = None if status is None else status.upper() in WAN_CONNECTED_VALUES
    return WanInfo(
        status=status,
        connected=connected,
        ip=None if settings_response is None else _text(settings_response, "IPAddress"),
        uptime=None if uptime_response is None else _int(uptime_response, "UpTime"),
    )


def parse_interfaces(root: ET.Element) -> dict[RouterInterface, InterfaceStats]:
    """Parse every GetInterfaceStatisticsResponse present."""
    result: dict[RouterInterface, InterfaceStats] = {}
    for response in root.iter(f"{ACTION_INTERFACE_STATS}Response"):
        status = _text(response, f"{ACTION_INTERFACE_STATS}Result")
        interface = INTERFACE_NAMES.get(_text(response, "Interface") or "")
        if interface is None or (status is not None and not is_ok_result(status)):
            continue
        sent = _int(response, "Sent")
        received = _int(response, "Received")
        if sent is None or received is None:
            continue
        result[interface] = InterfaceStats(
            sent=sent,
            received=received,
            tx_packets=_int(response, "TXPackets"),
            rx_packets=_int(response, "RXPackets"),
            errors=_int(response, "Errors"),
            sessions=_int(response, "Session"),
        )
    return result


def parse_profiles(root: ET.Element) -> list[ParentalProfile]:
    """Parse GetProfileListSettingsv1Lite."""
    response = check_action(root, ACTION_PROFILES)
    profiles: list[ParentalProfile] = []
    for item in response.iter("ParentalProfile"):
        uuid = _text(item, "UUID")
        if not uuid:
            continue
        devices_node = _find(item, "Devices")
        devices = (
            ()
            if devices_node is None
            else tuple(
                mac
                for node in devices_node.iter("string")
                if (mac := normalize_mac(node.text))
            )
        )
        profiles.append(
            ParentalProfile(
                uuid=uuid,
                name=_text(item, "Name") or uuid,
                blocked=(_text(item, "State") or "").upper() == "BLOCKED",
                devices=devices,
            )
        )
    return profiles


def parse_router_data(
    root: ET.Element, tz: tzinfo, previous: RouterData | None = None
) -> RouterData:
    """Parse a refresh (batched or merged single responses).

    Groups not fetched this time (device, uptime) are taken from ``previous``.
    """
    clients = parse_clients(root, tz)
    online = [client for client in clients.values() if client.connected]
    if _find(root, f"{ACTION_DEVICE_SETTINGS}Response") is not None:
        device = parse_device_settings(root)
    elif previous is not None:
        device = previous.device
    else:
        raise HnapParseError(f"Missing {ACTION_DEVICE_SETTINGS}Response")
    wan = parse_wan(root)
    if (
        previous is not None
        and _find(root, f"{ACTION_INTERNET_UPTIME}Response") is None
    ):
        # Uptime not fetched this time: keep the address; connected-since is
        # carried over in enrich() (it is computed there, not parsed).
        wan = replace(wan, ip=previous.wan.ip, uptime_fetched=False)
    return RouterData(
        device=device,
        clients=clients,
        wan=wan,
        connected_clients=len(online),
        wifi_2_4_clients=sum(c.connection is ClientConnection.WIFI_2_4 for c in online),
        wifi_5_clients=sum(c.connection is ClientConnection.WIFI_5 for c in online),
        lan_clients=sum(c.connection is ClientConnection.LAN for c in online),
        interfaces=parse_interfaces(root),
    )


# --- redaction ----------------------------------------------------------------


def _redact_tag(match: re.Match[str]) -> str:
    tag = match.group("tag")
    if tag in _KEEP_TAGS or not match.group("value"):
        return match.group(0)
    return f"<{tag}>**REDACTED**</{tag}>"


def _redact_ipv4(match: re.Match[str]) -> str:
    value = match.group(0)
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        return value
    return "<public-ip>" if address.is_global else value


def _redact_ipv6(match: re.Match[str]) -> str:
    value = match.group(0)
    try:
        ipaddress.IPv6Address(value)
    except ValueError:
        return value
    return "<ipv6>"


def redact_text(text: str) -> str:
    """Remove secrets, names, MAC prefixes, IPv6 and public IPv4 from text."""
    text = _SENSITIVE_TAG_RE.sub(_redact_tag, text)
    text = _MAC_RE.sub(lambda m: f"**:**:**:**:**:{m.group(1).lower()}", text)
    text = _IPV6_RE.sub(_redact_ipv6, text)
    return _IPV4_RE.sub(_redact_ipv4, text)
