# Changelog

## [Unreleased]

## [0.0.3] - 2026-12-20

### Changed
- Verified against a real R32 (firmware 1.11.02): sign-in, batch request and parsing work.
- Router MAC read from `DeviceMACAddress` (stable unique id).
- Signal strength 0 and wired clients report unknown; `LastSeen` 1970 means never.
- Per-client sensors are created the first time a client is connected (trackers for all).
- Tracker attribute `blocked` (parental control state).
- Redaction now case-insensitive (`Hostname` was not removed).
- pytest `asyncio_mode = auto` so `tests_ha` runs with pytest-homeassistant-custom-component.
- Brand icon in `brand/` (`icon.png` 256 px, `icon@2x.png` 512 px); shown from Home Assistant 2026.3.
- Hassfest and the Home Assistant tests also run monthly (cron) to catch breaking changes in new Home Assistant versions.
- HACS validation moved to its own workflow (`hacs.yml`); `validate.yml` runs hassfest only.

## [0.0.2] - 2026-12-19

### Added
- First version for the D-Link R32 DHMAPI (`/DHMAPI/`, HMAC-SHA256 sign-in, AES-256-CTR `API-CONTENT`), protocol taken from the router's web interface.
- One batched request per refresh (`GetMultipleResults`) with single-call fallback.
- Per-client device trackers and sensors: signal strength, connection type, last seen, IP address, active flows.
- Traffic per interface (WAN, LAN, 2.4 GHz, 5 GHz): Mbit/s, total sent/received, errors and WAN sessions.
- Router sensors: client counts, WAN status, internet connected since, WAN IP, firmware. Internet binary sensor and restart button.
- Config flow with reauth and reconfigure, single sign-in attempt (the router blocks after failed attempts).
- Options: update interval and a redacted debug report. Diagnostics, Repairs issue, translations (sv/en).
- Standalone test script `scripts/hnap_probe.py` (no packages, Python 3.7+).

## [0.0.1] - 2026-12-19

### Added
- First structure using classic HNAP (`/HNAP1/`). Did not work on the R32, replaced in 0.0.2.
