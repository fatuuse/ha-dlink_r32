"""Constants for the D-Link R32 integration."""

from __future__ import annotations

from typing import Final

from homeassistant.const import Platform

DOMAIN: Final = "dlink_r32"
MANUFACTURER: Final = "D-Link"
DEFAULT_TITLE: Final = "D-Link R32"
DEFAULT_USERNAME: Final = "Admin"

CONF_SCAN_INTERVAL: Final = "scan_interval"
DEFAULT_SCAN_INTERVAL: Final = 30
MIN_SCAN_INTERVAL: Final = 10
MAX_SCAN_INTERVAL: Final = 600
CONF_CONSIDER_HOME: Final = "consider_home"
DEFAULT_CONSIDER_HOME: Final = 180
MAX_CONSIDER_HOME: Final = 1800
CONF_TRACK_UNKNOWN: Final = "track_unknown"
DEFAULT_TRACK_UNKNOWN: Final = True
REQUEST_TIMEOUT: Final = 15

DEFAULT_VERIFY_SSL: Final = True

SERVICE_PAUSE_PROFILE: Final = "pause_profile"
SERVICE_GET_PROFILES: Final = "get_profiles"
ATTR_PROFILE: Final = "profile"
ATTR_PAUSED: Final = "paused"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"

DEBUG_FILE_PREFIX: Final = "dlink_r32_debug"
ISSUE_UNSUPPORTED_FIRMWARE: Final = "unsupported_firmware"

PLATFORMS: Final = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.DEVICE_TRACKER,
    Platform.SENSOR,
    Platform.SWITCH,
]
