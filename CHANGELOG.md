# Changelog

## [Unreleased]

## [0.1.6] - 2027-01-01

### Added
- Internet switch per parental control profile: on means internet is allowed, off pauses it. Attributes: the profile's UUID and the MAC addresses of its devices. The profiles are read every five minutes and after a change; switching needs an admin or an automation.

### Changed
- Device trackers return an empty `DeviceInfo()` instead of no device info, as newer Home Assistant versions require. The tracker still gets linked to a device another integration registers for its MAC address.
- README is in English. The icon section is removed.
- Pausing or resuming a profile reads the profile back from the router and raises an error if the state did not change.
- Trackers no longer set a device of their own: Home Assistant ignores that for device trackers. A client gets a device from its client sensors (or another integration), and the tracker joins that device.

- Schemas use `probatio` instead of `voluptuous`, as Home Assistant 2026.10 expects. Strict mypy checks the whole integration package, not only some modules.

### Fixed
- Device trackers were disabled by default in newer Home Assistant versions, so they had no state. They are enabled again.
- CI: the Tests HA workflow pins habluetooth below 10, which removed a function the Home Assistant test harness uses; all Tests HA tests failed at setup.

## [0.1.4] - 2026-12-29

### Added
- Discovery over SSDP (UPnP gateway from D-Link). The router is checked with GetDeviceSettings, which needs no sign-in, before the password is asked for; other D-Link routers are ignored. A known router found at a new address gets the new address, keeping https:// and port.
- Home Assistant tests for router, traffic and client sensors, tracker attributes and discovery; the Tests HA workflow reports coverage.

### Changed
- CI actions on Node 24: actions/setup-python v6, github/codeql-action v4, softprops/action-gh-release v3 (actions/checkout was already v6).
- README troubleshooting: router clock offset and the short unavailability when entities are enabled. The presence example waits 5 instead of 10 minutes, as "Consider home" already waits first.

### Fixed
- Restart showed "restart failed" when the router dropped the connection before answering (it was restarting). A connection error or timeout after the request now counts as done; a real refusal from the router is still an error.
- "Internet connected since" became unknown after the first refresh: since 0.0.8 uptime is fetched every 5 minutes, and the refreshes in between dropped the value. It is now kept while the WAN is connected.

## [0.1.3] - 2026-12-28

### Changed
- CI: mypy runs in the Home Assistant test workflow, so Home Assistant is installed once per push instead of twice; the quality workflow only runs ruff.

## [0.1.2] - 2026-12-28

### Fixed
- Device registry calls deprecated in Home Assistant 2026.8 (`async_get_device` with connections, `DeviceEntry.config_entries`) replaced by `async_get_device_by_connection` scoped to the config entry. Stops the warnings; they would have stopped working in 2027.8 and 2027.10.

### Changed
- Requires Home Assistant 2026.8 or later (hacs.json).
- CI: quality, tests, Home Assistant tests and hassfest run on pushes to main and on pull requests only (no double runs for pull-request branches or tags), newer runs cancel older ones on the same branch, and pip downloads are cached.
- README: badges (Home Assistant version, release, HACS, tests, installations), an "Add to HACS" button under Installation, and the refresh intervals of 0.0.8.

## [0.1.1] - 2026-12-27

### Added
- After each automatic release, tags and releases older than the newest five are removed (`prune` job in `tag.yml`), so HACS does not list versions without a release zip.

### Fixed
- `delete-tag.yml` replaced by `cleanup.yml`: a release deleted on GitHub takes its tag and its workflow runs with it. Run by hand it deletes a release (optionally its tag) and workflow runs (for a release, failed and cancelled, or all but the latest per workflow).
- "Last seen" could lie in the future (e.g. "in 55 minutes") when the router's time zone differs from Home Assistant's: LastSeen has no time zone. The gap is measured on connected clients (whose LastSeen is the router's "now"), rounded to 15-minute steps, and subtracted. A debug line names the offset.

### Changed
- Device trackers and the client IP address sensor are shown with the sensors on the device page instead of under diagnostics.

## [0.1.0] - 2026-12-27

### Fixed
- Answers larger than one network packet were cut off (0.0.8 read only the first part), so every refresh failed with "Invalid XML". The answer is now read to the end, still within the 1 MiB limit.
- A broken or cut-off batch answer no longer turns batching off; only a router that rejects GetMultipleResults falls back to single calls.

## [0.0.8] - 2026-12-27

### Added
- Poll groups in the same batched request: WAN status, clients and traffic every refresh (30 s by default); internet uptime and WAN address every 5 minutes; model, firmware and supported actions every 72 hours, at start-up and after a reconnect.
- The router's list of supported actions (SOAPActions in GetDeviceSettings) is read. Reboot and the parental-control calls are only sent if the router lists them; diagnostics show the list.

### Security
- The host is validated in the config flow: only http:// and https://, no user info, paths, queries or fragments, valid host names, and no public, multicast or unspecified IP addresses. Errors are shown on the host field.
- API answers are limited to 1 MiB, redirects are not followed (a redirect to https:// gives a clear error), and web pages or empty answers count as errors.
- The host description and README explain what unencrypted HTTP exposes.

### Changed
- Finer error classes: timeout, router busy (429/503), login rejected, session rejected, no API at the address (404/405/501), response too large, web page instead of API answer. Each has its own translated message.
- Session recovery: a connection error drops the session, so the first call after a router restart or a long outage signs in fresh; a web page or ERROR answer leads to one new sign-in. A rejected session no longer starts reauthentication; only a rejected sign-in does.
- The unsupported-firmware repair is raised after three unsupported answers in a row, not after one, and cleared on the next good answer.
- Client bookkeeping (names, last seen, entity MACs, options) moved from the coordinator to its own `ClientTracker`. It forgets clients the router no longer lists unless they have entities, and keeps at most 512.
- Python 3.14 or later, as Home Assistant itself requires (`requires-python`, mypy target, CI matrices). Ruff keeps the 3.13 syntax target so local tools on 3.13 can still read the code.
- Signal strength icon follows the value (`mdi:wifi-strength-1` to `-4`) and shows `mdi:wifi-strength-alert-outline` without a value; the sensor has no value while the client is disconnected.
- Connection icon: Wi-Fi, Ethernet, `mdi:wifi-off` when offline and a question mark when unknown.
- Saving the options (update interval, consider home, clients without a name) applies them at once, without reloading the integration or signing in to the router again. The router has no logout call (its web page only forgets the key in the browser), so every reload left a session behind.

### Added
- Release workflow can be run by hand (Actions → Release → Run workflow) for an existing tag.

### Fixed
- Device trackers use the MAC address as unique id again, as Home Assistant's ScannerEntity expects. With the router prefix (0.0.6–0.0.7) trackers could end up without device and without state. Config entry version 1.4 moves tracker ids back; entity ids and history are kept. Client sensors keep the prefixed ids.

## [0.0.7] - 2026-12-25

### Fixed
- Device trackers are enabled by default again: newer Home Assistant versions disable ScannerEntity by default, but trackers are only created for clients seen connected.
- Device trackers ignored the prefixed unique id (ScannerEntity uses the bare MAC by default), so 0.0.6 created a second tracker next to each migrated one. Trackers now report the prefixed id; config entry version 1.3 removes the duplicates, and the original trackers (with their entity ids and history) take over.

## [0.0.6] - 2026-12-24

### Added
- Option "Consider home" (default 180 s): a client still counts as home for that long after it disconnected, so phones that drop Wi-Fi while asleep do not flap between home and away.
- Option "Add clients without a name" (default on). Off: new clients the router lists without a name get no tracker or sensors; existing entities are kept.

### Changed
- Client devices are renamed when the name changes in the router (names set in Home Assistant are kept). A client reported without a name keeps its last known name.
- Release workflow runs when `tag.yml` creates a tag (called directly, since a tag pushed with `GITHUB_TOKEN` starts no workflows) or when a release is published by hand. It attaches `dlink_r32.zip` and sets the release notes from the version's CHANGELOG section; it fails if the section is missing.
- HACS installs from the release zip (`zip_release` in `hacs.json`).
- Client entity unique ids include the router id (`{router}_{mac}` and `{router}_{mac}_{key}`), so two routers can track the same client. Existing entities are migrated (config entry version 1.2); entity ids and history are kept.
- Restoring client entities parses unique ids with a regular expression instead of slicing.
- Active flows is unknown unless both TCP and UDP counts are present.
- Login rejection logs a hint to check the Home Assistant clock (the router sends no Date header, so a clock problem looks like a wrong password).
- mypy strict also covers `api.py`, `coordinator.py`, `summaries.py` and `ids.py`; the quality workflow installs Home Assistant for real types.
- Rates after a router restart (counter lower than before) use the traffic since the restart instead of unknown; counters are 64-bit, so no wrap handling is added.
- Router device name is fixed ("D-Link" + model) instead of following the config entry title.
- `hacs.json`: removed `country: SE` (the router is sold worldwide).
- `cryptography` dependency documented in README (provided by Home Assistant core); tests and CI require `cryptography>=42`.
- AES keystream uses CTR mode per block instead of ECB (CodeQL: weak block mode). Output is identical.
- Login requests use their own send path and never reach the API-CONTENT MD5; MD5 is marked `usedforsecurity=False` (CodeQL: weak hash on sensitive data). Same change in the probe script.

## [0.0.5] - 2026-12-24

### Added
- Button "Refresh" (under Controls) that fetches clients and statistics now.
- Service `dlink_r32.pause_profile` (pause/resume internet for a parental control profile, by name or UUID; admin only for users) and `dlink_r32.get_profiles` (response). Pause call is taken from the router's web code and not yet tested on a real router.
- Option "Verify SSL certificate" for `https://` hosts (off for the router's self-signed certificate).
- Client devices that are not connected can be removed in Home Assistant.
- Restart button: only admins (or automations/scripts without a user) may press it; shared permission check with the pause service.
- Debug log per request (action, HTTP status, bytes, ms) and one summary line per refresh.
- Anonymized fixture with the real R32 response structure, tests for profiles, pause, device cache and the real structure.
- `tests_ha`: setup/unload, reauth, retry, new clients, device removal, diagnostics, services, reauth/reconfigure/options flows, locked error.
- Examples: new device notification (only this integration's trackers), profile pause, presence, offline device, weak signal, high WAN traffic, weekly restart, data usage, dashboard.

### Changed
- Device trackers provide device info with the client MAC (HA warning, required from 2027.11) and share the device with the client sensors; the tracker takes the device name.
- `GetDeviceSettings` (~10 kB) is fetched once per hour instead of every refresh.
- Examples use the entity ids created with Home Assistant in Swedish.
- Repository URL is github.com/fatuuse/ha-dlink_r32 (manifest, README).
- Per-client connection and signal strength sensors are disabled by default (the tracker has both as attributes).
- Trackers are created when a client is first seen connected (as client sensors), not for every client in the router history.
- CI: `tests_ha` runs on Python 3.13 and 3.14; `actions/checkout@v6` in all workflows.

## [0.0.4] - 2026-12-20

### Changed
- Version bump only; no functional changes since 0.0.3.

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
