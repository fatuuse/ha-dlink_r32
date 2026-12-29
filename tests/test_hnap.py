"""Tests for the pure DHMAPI helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import sys
from datetime import UTC
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import fixture

from dlink_r32 import hnap
from dlink_r32.models import ClientConnection, RouterInterface

KEY = "00" * 32


def _raises(exc: type[Exception], func: object, *args: object) -> None:
    try:
        func(*args)  # type: ignore[operator]
    except exc:
        return
    raise AssertionError(f"expected {exc.__name__}")


def test_build_url() -> None:
    assert hnap.build_url("192.168.0.1") == "http://192.168.0.1/DHMAPI/"
    assert hnap.build_url(" http://router.local/ ") == "http://router.local/DHMAPI/"
    assert hnap.build_url("https://10.0.0.1") == "https://10.0.0.1/DHMAPI/"


def test_envelope_single_and_multiple() -> None:
    single = hnap.build_envelope(hnap.Call("GetWanStatus"))
    assert "<soap:Body><GetWanStatus/></soap:Body>" in single
    multi = hnap.build_envelope(hnap.POLL_CALLS, multiple=True)
    root = hnap.parse_xml(multi)
    assert root.find(".//GetMultipleResults/GetClientInfov2") is not None
    assert root.find(".//GetMultipleResults/GetWanSettings/WANID").text == "WAN01"
    names = [e.text for e in root.iter("Interface")]
    assert names == ["WAN", "LAN", "WLAN2.4G", "WLAN5G"]
    assert "purenetworks" not in multi


def test_login_body_escapes_username() -> None:
    assert "<Username>a&amp;b</Username>" in hnap.login_request_call("a&b").body


def test_key_derivation_without_salt() -> None:
    challenge = hnap.parse_login_challenge(
        hnap.parse_xml(fixture("login_challenge.xml"))
    )
    assert challenge.salt_hash is None
    private_key = hnap.derive_private_key(challenge, "testpass")
    expected = (
        hmac.new(b"TESTPUBLICKEY000testpass", b"TESTCHALLENGE000", hashlib.sha256)
        .hexdigest()
        .upper()
    )
    assert private_key == expected
    assert hnap.derive_login_password(private_key, challenge) == hnap.hmac_sha256_hex(
        private_key, "TESTCHALLENGE000"
    )


def test_key_derivation_with_salt() -> None:
    challenge = hnap.LoginChallenge("C", "K", "P", salt_hash="SALT")
    derived = hashlib.pbkdf2_hmac("sha1", b"pw", b"SALT", 5000, 32)
    secret = base64.b64encode(derived).decode()
    assert hnap.derive_private_key(challenge, "pw") == hnap.hmac_sha256_hex(
        "P" + secret, "C"
    )


def test_auth_header_format() -> None:
    header = hnap.build_auth_header("KEY", "GetClientInfov2", 123)
    value, ts = header.split(" ")
    assert ts == "123"
    assert value == hnap.hmac_sha256_hex("KEY", "123GetClientInfov2")


def test_ctr_keystream_fips197_and_cryptojs_counter() -> None:
    key = bytes(range(32))
    iv = bytes.fromhex("00112233445566778899aabbccddeeff")
    stream = hnap._ctr_keystream(key, iv, 1)
    assert stream.hex() == "8ea2b7ca516745bfeafc49904b496089"
    # CryptoJS wraps only the last 32-bit word.
    wrap_iv = bytes(12) + b"\xff\xff\xff\xff"
    two = hnap._ctr_keystream(key, wrap_iv, 2)
    assert two[16:] == hnap._ctr_keystream(key, bytes(16), 1)


def test_content_roundtrip() -> None:
    body = "<xml>body</xml>"
    header = hnap.encrypt_content(KEY, body, iv=bytes(16))
    cipher, iv = header.split(" ")
    assert len(cipher) == 96
    assert iv == "0" * 32
    assert (
        hnap.decrypt_content(KEY, header)
        == hashlib.md5(body.encode()).hexdigest().upper()
    )
    assert hnap.content_matches(KEY, header, body)
    assert not hnap.content_matches(KEY, header, body + " ")
    assert hnap.decrypt_content(KEY, "garbage") is None


def test_parse_router_data() -> None:
    data = hnap.parse_router_data(hnap.parse_xml(fixture("multiple.xml")), UTC)
    assert data.device.model == "R32"
    assert data.device.api_version == "0300"
    assert data.device.mac == "02:00:00:aa:bb:01"
    assert data.wan.connected is True
    assert data.wan.ip == "203.0.113.10"
    assert data.wan.uptime == 3600
    assert len(data.clients) == 4
    phone = data.clients["02:00:00:00:00:01"]
    assert phone.name == "Test Phone A"
    assert phone.connection is ClientConnection.WIFI_5
    assert phone.signal == 62
    assert (phone.tcp_flows, phone.udp_flows) == (3, 1)
    assert phone.last_seen is not None and phone.last_seen.tzinfo is UTC
    sensor = data.clients["02:00:00:00:00:02"]
    assert sensor.name == "test-sensor"
    assert sensor.signal is None  # 0 means unknown
    assert sensor.blocked is True
    assert phone.blocked is False
    assert data.clients["02:00:00:00:00:03"].signal is None
    offline = data.clients["02:00:00:00:00:04"]
    assert offline.connected is False and offline.signal is None
    assert offline.last_seen is None  # 1970 = never
    assert (data.connected_clients, data.wifi_2_4_clients) == (3, 1)
    assert (data.wifi_5_clients, data.lan_clients) == (1, 1)
    wan = data.interfaces[RouterInterface.WAN]
    assert (wan.sent, wan.received, wan.sessions, wan.errors) == (
        1000000,
        5000000,
        12,
        3,
    )
    assert set(data.interfaces) == set(RouterInterface)


def test_legacy_client_info() -> None:
    xml = (
        "<E><GetClientInfoResponse><GetClientInfoResult>OK</GetClientInfoResult>"
        "<ClientInfoLists><ClientInfo><MacAddress>02:00:00:00:00:09</MacAddress>"
        "<Type>LAN</Type></ClientInfo></ClientInfoLists></GetClientInfoResponse>"
        "<GetDeviceSettingsResponse/></E>"
    )
    data = hnap.parse_router_data(hnap.parse_xml(xml), UTC)
    assert list(data.clients) == ["02:00:00:00:00:09"]
    assert data.interfaces == {}


def test_missing_device_uses_cached() -> None:
    xml = (
        "<E><GetClientInfov2Response><GetClientInfov2Result>OK"
        "</GetClientInfov2Result></GetClientInfov2Response></E>"
    )
    previous = hnap.parse_router_data(hnap.parse_xml(fixture("multiple.xml")), UTC)
    data = hnap.parse_router_data(hnap.parse_xml(xml), UTC, previous)
    assert data.device is previous.device
    # Uptime group not fetched: WAN address carried over.
    assert data.wan.ip == previous.wan.ip
    _raises(hnap.HnapParseError, hnap.parse_router_data, hnap.parse_xml(xml), UTC)


def test_pause_call_escapes_uuid() -> None:
    call = hnap.pause_profile_call("a<b", False)
    assert call.body == "<UUID>a&lt;b</UUID><Enabled>false</Enabled>"


def test_missing_client_list_raises() -> None:
    xml = "<E><GetDeviceSettingsResponse/></E>"
    _raises(hnap.HnapParseError, hnap.parse_router_data, hnap.parse_xml(xml), UTC)


def test_results() -> None:
    assert hnap.is_ok_result("OK_CONNECTED")
    assert hnap.is_ok_result("success")
    assert not hnap.is_ok_result("FAILED")
    xml = (
        "<E><GetWanStatusResponse><GetWanStatusResult>ERROR"
        "</GetWanStatusResult></GetWanStatusResponse></E>"
    )
    _raises(
        hnap.HnapActionError, hnap.check_action, hnap.parse_xml(xml), "GetWanStatus"
    )


def test_lock_remaining() -> None:
    xml = "<E><LoginResponse><LockRemaining>60</LockRemaining></LoginResponse></E>"
    assert hnap.lock_remaining(hnap.parse_xml(xml)) == 60


def test_xml_safety() -> None:
    _raises(
        hnap.HnapParseError, hnap.parse_xml, '<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'
    )
    _raises(hnap.HnapParseError, hnap.parse_xml, "<not xml")


def test_redact_text() -> None:
    text = fixture("multiple.xml") + (
        "<LoginPassword>secret</LoginPassword><PublicKey>pk</PublicKey>"
        "<SSID>Home Net</SSID><DNS>8.8.8.8</DNS><Mask>255.255.255.0</Mask>"
        "<Hostname>Phone of Test Person</Hostname><username>u1</username>"
        "<IPv6Address>fe80::1234:56ff:fe78:9abc</IPv6Address>"
        "<IPv6Address>2001:db8::1</IPv6Address><LastSeen>2026-12-19T21:32:41</LastSeen>"
    )
    redacted = hnap.redact_text(text)
    for secret in (
        "secret",
        ">pk<",
        "Home Net",
        "Test Phone A",
        "test-phone",
        "Test Router",
        "test-router.local",
        "8.8.8.8",
        "02:00:00:00:00:01",
        "fe80::",
        "2001:db8",
        "Test Person",
        ">u1<",
    ):
        assert secret not in redacted, secret
    assert "<ModelName>R32</ModelName>" in redacted
    assert "192.168.0.101" in redacted
    assert "255.255.255.0" in redacted
    assert "2026-12-19T21:32:41" in redacted
    assert "**:**:**:**:**:01" in redacted


if __name__ == "__main__":
    for name, func in list(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"ok {name}")


def test_normalize_host_accepts_local_addresses() -> None:
    assert hnap.normalize_host("192.168.0.1") == "http://192.168.0.1"
    assert hnap.normalize_host(" HTTPS://10.0.0.1:8443/ ") == "https://10.0.0.1:8443"
    assert hnap.normalize_host("router.local") == "http://router.local"
    assert hnap.normalize_host("http://[fe80::1]") == "http://[fe80::1]"
    assert hnap.normalize_host("127.0.0.1") == "http://127.0.0.1"
    assert hnap.normalize_host("router.local:8080") == "http://router.local:8080"


def test_normalize_host_rejects() -> None:
    cases = {
        "": "invalid_host",
        "192.168.0.1 x": "invalid_host",
        "ftp://192.168.0.1": "unsupported_scheme",
        "javascript:alert(1)": "unsupported_scheme",
        "http://user:pw@192.168.0.1": "invalid_host",
        "http://192.168.0.1/admin": "invalid_host",
        "http://192.168.0.1/?a=b": "invalid_host",
        "http://192.168.0.1:99999": "invalid_host",
        "bad_name!": "invalid_host",
        "8.8.8.8": "not_local_address",
        "http://224.0.0.1": "not_local_address",
        "0.0.0.0": "not_local_address",  # noqa: S104
    }
    for value, reason in cases.items():
        try:
            hnap.normalize_host(value)
        except hnap.HnapInvalidHostError as err:
            assert err.reason == reason, (value, err.reason)
            continue
        raise AssertionError(f"accepted {value!r}")


def test_check_api_body() -> None:
    hnap.check_api_body('<?xml version="1.0"?><x/>')
    for text in ("", "   ", "<!DOCTYPE html><html></html>", "<HTML>", "plain text"):
        try:
            hnap.check_api_body(text)
        except hnap.HnapParseError:
            continue
        raise AssertionError(f"accepted {text!r}")


def test_parse_soap_actions() -> None:
    xml = (
        "<E><GetDeviceSettingsResponse><GetDeviceSettingsResult>OK"
        "</GetDeviceSettingsResult><ModelName>R32</ModelName><SOAPActions>"
        "<string>http://purenetworks.com/HNAP1/GetClientInfov2</string>"
        "<string>Reboot</string><string> </string>"
        "</SOAPActions></GetDeviceSettingsResponse></E>"
    )
    device = hnap.parse_device_settings(hnap.parse_xml(xml))
    assert device.actions == frozenset({"GetClientInfov2", "Reboot"})


def test_poll_groups_cover_poll_calls() -> None:
    grouped = [call for calls in hnap.POLL_GROUPS.values() for call in calls]
    assert sorted(grouped, key=repr) == sorted(hnap.POLL_CALLS, key=repr)
    assert hnap.POLL_GROUP_INTERVALS[hnap.PollGroup.FAST] == 0
    assert hnap.POLL_GROUP_INTERVALS[hnap.PollGroup.UPTIME] == 300
    assert hnap.POLL_GROUP_INTERVALS[hnap.PollGroup.DEVICE] == 72 * 3600


def test_replace_address_keeps_scheme_and_port() -> None:
    assert hnap.replace_address("192.168.0.1", "192.168.0.2") == "http://192.168.0.2"
    assert (
        hnap.replace_address("https://192.168.0.1:8443", "192.168.0.2")
        == "https://192.168.0.2:8443"
    )
    assert hnap.replace_address("http://router.local", "fe80::1") == "http://[fe80::1]"
