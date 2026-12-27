"""The standalone probe script must speak the same protocol as the integration."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import helpers  # noqa: F401  (registers the dlink_r32 package)

from dlink_r32 import hnap

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "hnap_probe.py"
_SPEC = importlib.util.spec_from_file_location("hnap_probe", _PATH)
assert _SPEC and _SPEC.loader
probe = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(probe)


def test_pure_aes_matches_cryptography() -> None:
    for _ in range(20):
        key = os.urandom(32)
        iv = os.urandom(12) + b"\xff\xff\xff\xfe"
        assert probe.ctr_keystream(key, iv, 3) == hnap._ctr_keystream(key, iv, 3)


def test_content_header_is_valid() -> None:
    key = os.urandom(32).hex().upper()
    body = b"<x/>"
    header = probe.encrypt_content(key, body)
    assert hnap.content_matches(key, header, body.decode())


def test_poll_calls_in_sync() -> None:
    assert sorted((c.action, c.body) for c in hnap.POLL_CALLS) == sorted(
        probe.POLL_CALLS
    )


def test_redaction_in_sync() -> None:
    text = "<NickName>Test A</NickName><IP>fe80::1</IP><M>02:00:00:00:00:01</M>"
    assert probe.redact(text) == hnap.redact_text(text)


if __name__ == "__main__":
    for name, func in list(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"ok {name}")
