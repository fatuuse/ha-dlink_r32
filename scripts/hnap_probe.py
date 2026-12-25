"""Standalone DHMAPI test against a D-Link EAGLE PRO AI router (R32 and similar).

Self-contained (pure Python AES, no packages) and compatible with Python 3.7+.
Usage, on a computer in the same network:

    python scripts/hnap_probe.py 192.168.0.1
    python scripts/hnap_probe.py 192.168.0.1 --user Admin --out probe.txt

The password is asked for and never printed. Sign-in is tried once, because
the router blocks sign-in after failed attempts. Output is redacted
(passwords, keys, names, MAC prefixes, IPv6, public IPs); check it before
sharing.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import ipaddress
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

TIMEOUT = 20
NO_LOGIN_KEY = "withoutloginkey"
NO_CONTENT_ACTIONS = {"Login", "GetDeviceSettings"}

# Keep in sync with POLL_CALLS / DEBUG_CALLS in custom_components/dlink_r32/hnap.py
INTERFACES = ("WAN", "LAN", "WLAN2.4G", "WLAN5G")
POLL_CALLS = [
    ("GetDeviceSettings", ""),
    ("GetClientInfov2", ""),
    ("GetWanStatus", ""),
    ("GetWanSettings", "<WANID>WAN01</WANID>"),
    ("GetInternetConnUpTime", ""),
] + [("GetInterfaceStatistics", "<Interface>%s</Interface>" % i) for i in INTERFACES]
DEBUG_CALLS = POLL_CALLS + [
    ("GetClientInfo", ""),
    ("GetClientStatistics", ""),
    ("GetClientTrafficHistory", ""),
    ("GetQoSHeavyFlow", ""),
    ("GetQoSSettingsv2", ""),
    ("GetFirmwareStatus", ""),
    ("GetWLanRadios", ""),
    ("GetMeshSettings", ""),
    ("GetLEDStatus", ""),
    ("GetIPv6Status", ""),
    ("GetScheduleReboot", ""),
]

SENSITIVE_TAG_RE = re.compile(
    r"<(?P<tag>[A-Za-z0-9_]*"
    r"(?i:password|passwd|key|challenge|cookie|captcha|pin|ssid|user|name|serial"
    r"|url|uuid|salt)"
    r"[A-Za-z0-9_]*)>(?P<value>[^<]*)</(?P=tag)>"
)
KEEP_TAGS = {"ModelName", "VendorName", "ModelDescription"}
MAC_RE = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})\b")
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
IPV6_RE = re.compile(r"(?<![\w:.])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}")

# --- minimal AES (encryption only, enough for CTR) -------------------------

SBOX = (
    99, 124, 119, 123, 242, 107, 111, 197, 48, 1, 103, 43, 254, 215, 171, 118,
    202, 130, 201, 125, 250, 89, 71, 240, 173, 212, 162, 175, 156, 164, 114, 192,
    183, 253, 147, 38, 54, 63, 247, 204, 52, 165, 229, 241, 113, 216, 49, 21,
    4, 199, 35, 195, 24, 150, 5, 154, 7, 18, 128, 226, 235, 39, 178, 117,
    9, 131, 44, 26, 27, 110, 90, 160, 82, 59, 214, 179, 41, 227, 47, 132,
    83, 209, 0, 237, 32, 252, 177, 91, 106, 203, 190, 57, 74, 76, 88, 207,
    208, 239, 170, 251, 67, 77, 51, 133, 69, 249, 2, 127, 80, 60, 159, 168,
    81, 163, 64, 143, 146, 157, 56, 245, 188, 182, 218, 33, 16, 255, 243, 210,
    205, 12, 19, 236, 95, 151, 68, 23, 196, 167, 126, 61, 100, 93, 25, 115,
    96, 129, 79, 220, 34, 42, 144, 136, 70, 238, 184, 20, 222, 94, 11, 219,
    224, 50, 58, 10, 73, 6, 36, 92, 194, 211, 172, 98, 145, 149, 228, 121,
    231, 200, 55, 109, 141, 213, 78, 169, 108, 86, 244, 234, 101, 122, 174, 8,
    186, 120, 37, 46, 28, 166, 180, 198, 232, 221, 116, 31, 75, 189, 139, 138,
    112, 62, 181, 102, 72, 3, 246, 14, 97, 53, 87, 185, 134, 193, 29, 158,
    225, 248, 152, 17, 105, 217, 142, 148, 155, 30, 135, 233, 206, 85, 40, 223,
    140, 161, 137, 13, 191, 230, 66, 104, 65, 153, 45, 15, 176, 84, 187, 22,
)  # fmt: skip
RCON = (1, 2, 4, 8, 16, 32, 64, 128, 27, 54)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else a << 1


def expand_key(key: bytes) -> list:
    """AES key schedule as a list of 16-byte round keys."""
    nk = len(key) // 4
    rounds = nk + 6
    words = [list(key[4 * i : 4 * i + 4]) for i in range(nk)]
    for i in range(nk, 4 * (rounds + 1)):
        temp = list(words[i - 1])
        if i % nk == 0:
            temp = [SBOX[b] for b in temp[1:] + temp[:1]]
            temp[0] ^= RCON[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            temp = [SBOX[b] for b in temp]
        words.append([words[i - nk][j] ^ temp[j] for j in range(4)])
    return [sum(words[4 * r : 4 * r + 4], []) for r in range(rounds + 1)]


def encrypt_block(round_keys: list, block: bytes) -> bytes:
    """Encrypt one 16-byte block."""
    state = [b ^ k for b, k in zip(block, round_keys[0])]
    last = len(round_keys) - 1
    for rnd in range(1, last + 1):
        state = [SBOX[b] for b in state]
        state = [state[(i + 4 * (i % 4)) % 16] for i in range(16)]
        if rnd != last:
            mixed = []
            for c in range(4):
                col = state[4 * c : 4 * c + 4]
                total = col[0] ^ col[1] ^ col[2] ^ col[3]
                mixed += [
                    col[i] ^ total ^ _xtime(col[i] ^ col[(i + 1) % 4]) for i in range(4)
                ]
            state = mixed
        state = [b ^ k for b, k in zip(state, round_keys[rnd])]
    return bytes(state)


def ctr_keystream(key: bytes, iv: bytes, blocks: int) -> bytes:
    """CryptoJS CTR: only the last 32-bit word of the counter is incremented."""
    round_keys = expand_key(key)
    counter = int.from_bytes(iv[12:], "big")
    return b"".join(
        encrypt_block(
            round_keys, iv[:12] + ((counter + i) & 0xFFFFFFFF).to_bytes(4, "big")
        )
        for i in range(blocks)
    )


def md5_hex(data: bytes) -> str:
    """MD5 as the router's body integrity check (not a password hash)."""
    try:
        digest = hashlib.md5(data, usedforsecurity=False)
    except TypeError:  # Python < 3.9
        digest = hashlib.md5(data)  # noqa: S324
    return digest.hexdigest().upper()


def encrypt_content(private_key: str, body: bytes) -> str:
    """API-CONTENT header: AES-256-CTR(MD5(body)) with PKCS7 padding."""
    iv = os.urandom(16)
    plain = md5_hex(body).encode()
    pad = 16 - len(plain) % 16
    plain += bytes([pad]) * pad
    stream = ctr_keystream(bytes.fromhex(private_key), iv, len(plain) // 16)
    cipher = bytes(a ^ b for a, b in zip(plain, stream))
    return cipher.hex().upper() + " " + iv.hex().upper()


# --- protocol ----------------------------------------------------------------


def redact(text: str) -> str:
    """Remove secrets, names, MAC prefixes, IPv6 and public IPv4."""

    def tag(match: re.Match) -> str:
        name = match.group("tag")
        if name in KEEP_TAGS or not match.group("value"):
            return match.group(0)
        return "<{0}>**REDACTED**</{0}>".format(name)

    def ipv6(match: re.Match) -> str:
        try:
            ipaddress.IPv6Address(match.group(0))
        except ValueError:
            return match.group(0)
        return "<ipv6>"

    def ipv4(match: re.Match) -> str:
        try:
            address = ipaddress.IPv4Address(match.group(0))
        except ValueError:
            return match.group(0)
        return "<public-ip>" if address.is_global else match.group(0)

    text = SENSITIVE_TAG_RE.sub(tag, text)
    text = MAC_RE.sub(lambda m: "**:**:**:**:**:" + m.group(1).lower(), text)
    text = IPV6_RE.sub(ipv6, text)
    return IPV4_RE.sub(ipv4, text)


def hmac_hex(key: str, message: str) -> str:
    """Uppercase hex HMAC-SHA256."""
    return hmac.new(key.encode(), message.encode(), hashlib.sha256).hexdigest().upper()


def call_xml(action: str, body: str) -> str:
    """One action element."""
    return "<{0}>{1}</{0}>".format(action, body) if body else "<{}/>".format(action)


def envelope(inner: str) -> bytes:
    """SOAP envelope."""
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
        'xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
        "<soap:Body>" + inner + "</soap:Body></soap:Envelope>"
    ).encode()


def field(text: str, tag: str) -> str | None:
    """First element text with the given local name, or None."""
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        return None
    try:
        root = ET.fromstring(text)  # noqa: S314 - DTD/entities rejected above
    except ET.ParseError:
        return None
    for element in root.iter():
        if isinstance(element.tag, str) and element.tag.split("}")[-1] == tag:
            return (element.text or "").strip() or None
    return None


class Session:
    """Signed-in DHMAPI session."""

    def __init__(self, host: str) -> None:
        host = host.strip().rstrip("/")
        if not re.match(r"^https?://", host, re.IGNORECASE):
            host = "http://" + host
        self.origin = host
        self.url = host + "/DHMAPI/"
        self.private_key = None  # type: str | None
        self.cookie = None  # type: str | None

    def post(self, action: str, inner: str) -> str:
        """Send a signed-in request (with API-CONTENT) and return the text."""
        body = envelope(inner)
        content = "null"
        if self.private_key and action not in NO_CONTENT_ACTIONS:
            content = encrypt_content(self.private_key, body)
        return self._send(action, body, content)

    def post_login(self, inner: str) -> str:
        """Send a login step; never hashed into API-CONTENT."""
        return self._send("Login", envelope(inner), "null")

    def _send(self, action: str, body: bytes, content: str) -> str:
        """Send one request with the given API-CONTENT and return the text."""
        key = self.private_key or NO_LOGIN_KEY
        ts = str(int(time.time() * 1000) % 2000000000000)
        headers = {
            "Content-Type": "text/xml; charset=utf-8",
            "API-ACTION": action,
            "API-AUTH": hmac_hex(key, ts + action) + " " + ts,
            "API-CONTENT": content,
            "X-Requested-With": "XMLHttpRequest",
            "Origin": self.origin,
            "Referer": self.origin + "/info/Login.html",
        }
        if self.cookie:
            headers["Cookie"] = "uid=" + self.cookie
        request = urllib.request.Request(  # noqa: S310
            self.url, data=body, headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
                return response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            return "HTTP {}: {}".format(err.code, err.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError) as err:
            return "request failed: {}".format(err)

    def login(self, username: str, password: str, log: object) -> bool:
        """Sign in once."""
        user = escape(username)
        text = self.post_login(
            call_xml(
                "Login",
                "<Action>request</Action><Username>" + user + "</Username>"
                "<LoginPassword></LoginPassword><Captcha></Captcha>",
            ),
        )
        challenge = field(text, "Challenge")
        cookie = field(text, "Cookie")
        public_key = field(text, "PublicKey")
        salt = field(text, "SaltHash")
        locked = field(text, "LockRemaining")
        if locked and locked != "0":
            log("[login] router blocks sign-in for {} s".format(locked))
            return False
        if not (challenge and cookie and public_key):
            log("[login] no challenge in answer:")
            log(redact(text)[:2000])
            return False
        secret = password
        if salt:
            derived = hashlib.pbkdf2_hmac(
                "sha1", password.encode(), salt.encode(), 5000, 32
            )
            secret = base64.b64encode(derived).decode()
        log("[login] challenge OK (salt: {})".format("yes" if salt else "no"))
        self.private_key = hmac_hex(public_key + secret, challenge)
        self.cookie = cookie
        login_password = hmac_hex(self.private_key, challenge)
        text = self.post_login(
            call_xml(
                "Login",
                "<Action>login</Action><Username>" + user + "</Username>"
                "<LoginPassword>"
                + login_password
                + "</LoginPassword><Captcha></Captcha>",
            ),
        )
        result = (field(text, "LoginResult") or "").lower()
        if result == "success":
            log("[login] OK")
            return True
        log("[login] rejected: " + redact(text)[:500])
        self.private_key = None
        return False


def derive(public_key: str, challenge: str, salt: str | None, password: str) -> str:
    """LoginPassword the web interface would send."""
    secret = password
    if salt:
        derived = hashlib.pbkdf2_hmac(
            "sha1", password.encode(), salt.encode(), 5000, 32
        )
        secret = base64.b64encode(derived).decode()
    private_key = hmac_hex(public_key + secret, challenge)
    return hmac_hex(private_key, challenge)


def verify_har(path: Path) -> int:
    """Offline check: does the password reproduce the browser's login in a HAR?"""
    import json

    entries = json.loads(path.read_text(encoding="utf-8"))["log"]["entries"]
    pairs = []
    pending = None
    for entry in entries:
        if not entry["request"]["url"].rstrip("/").endswith("/DHMAPI"):
            continue
        body = entry["request"].get("postData", {}).get("text", "")
        answer = entry["response"]["content"].get("text") or ""
        if "<Action>request</Action>" in body and field(answer, "Challenge"):
            pending = (
                field(answer, "PublicKey"),
                field(answer, "Challenge"),
                field(answer, "SaltHash"),
            )
        elif "<Action>login</Action>" in body and pending:
            pairs.append(
                (pending, field(body, "LoginPassword"), field(answer, "LoginResult"))
            )
            pending = None
    if not pairs:
        print("No login found in the HAR file.")
        return 1
    password = getpass.getpass("Router password (used locally only): ")
    for (public_key, challenge, salt), sent, result in pairs:
        ok = derive(public_key or "", challenge or "", salt, password) == sent
        print(
            "login in HAR (result {}): {}".format(result, "MATCH" if ok else "no match")
        )
    return 0


def main() -> int:
    """Run the probe."""
    parser = argparse.ArgumentParser(description="DHMAPI test for D-Link routers")
    parser.add_argument("host", nargs="?")
    parser.add_argument("--user", default="Admin")
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--verify-har",
        type=Path,
        help="offline: check the password against a browser login in a HAR file",
    )
    args = parser.parse_args()
    if args.verify_har:
        return verify_har(args.verify_har)
    if not args.host:
        parser.error("host is required")

    session = Session(args.host)
    lines = ["python " + sys.version.split()[0], "url: " + session.url]
    print(lines[1])

    def log(text: str) -> None:
        print(text)
        lines.append(text)

    def save() -> None:
        if args.out:
            args.out.write_text("\n".join(lines), encoding="utf-8")
            print("\nSaved to " + str(args.out))

    password = getpass.getpass("Router password: ")
    if not session.login(args.user, password, log):
        save()
        return 2

    for action, body in DEBUG_CALLS:
        log("\n== {} {} ==".format(action, body))
        log(redact(session.post(action, call_xml(action, body))))

    multi = "".join(call_xml(a, b) for a, b in POLL_CALLS)
    log("\n== GetMultipleResults (integration batch) ==")
    log(
        redact(
            session.post("GetMultipleResults", call_xml("GetMultipleResults", multi))
        )
    )

    save()
    return 0


if __name__ == "__main__":
    sys.exit(main())
