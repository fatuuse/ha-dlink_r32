"""Unique id helpers for client entities. No Home Assistant imports.

Client entity ids are ``{router}_{mac}`` (tracker) and ``{router}_{mac}_{key}``
(sensors), where ``router`` is the config entry unique id (router MAC) and
``mac`` is lowercase and colon separated. Before config entry version 1.2 the
router prefix was missing.
"""

from __future__ import annotations

import re
from typing import Final

MAC_PATTERN: Final = r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}"
_LEGACY_RE: Final = re.compile(rf"({MAC_PATTERN})(?:_(\w+))?")


def client_unique_id(router: str, mac: str, key: str | None = None) -> str:
    """Unique id of a client entity."""
    return f"{router}_{mac}" if key is None else f"{router}_{mac}_{key}"


def parse_client_unique_id(
    router: str, unique_id: str
) -> tuple[str, str | None] | None:
    """(mac, key) of a client entity id for this router, or None.

    Router entities (``{router}_{key}``) never match, since their key is not a MAC.
    """
    match = re.fullmatch(rf"{re.escape(router)}_({MAC_PATTERN})(?:_(\w+))?", unique_id)
    return (match.group(1), match.group(2)) if match else None


def parse_legacy_client_unique_id(unique_id: str) -> tuple[str, str | None] | None:
    """(mac, key) of a pre-1.2 client entity id (no router prefix), or None."""
    match = _LEGACY_RE.fullmatch(unique_id)
    return (match.group(1), match.group(2)) if match else None
