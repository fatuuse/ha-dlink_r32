# D-Link R32 for Home Assistant

[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.8+-blue?logo=home-assistant)](https://www.home-assistant.io/)
[![Release](https://img.shields.io/github/v/release/fatuuse/ha-dlink_r32)](https://github.com/fatuuse/ha-dlink_r32/releases)
[![HACS](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz)
[![Tests and checks](https://img.shields.io/github/check-runs/fatuuse/ha-dlink_r32/main?label=tests)](https://github.com/fatuuse/ha-dlink_r32/actions)
[![Installations](https://img.shields.io/badge/dynamic/json?label=installations&query=%24.dlink_r32.total&url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json)](https://analytics.home-assistant.io/custom_integrations.json)

> **Unofficial integration.** It uses the router's local API (`/DHMAPI/`), the same one as the web interface. D-Link has not documented it, so support is not verified on all firmware versions.

Local integration (no cloud) for the D-Link EAGLE PRO AI R32.

## What you get
- **Per client:** device tracker (home/away), signal strength, connection (2.4 GHz, 5 GHz, wired, disconnected), last seen, IP address and active flows. All per-client sensors are disabled by default; enable the ones you want under the device. Signal strength is also an attribute on the tracker.
- **Traffic** for WAN, LAN, 2.4 GHz and 5 GHz: Mbit/s sent and received, total sent and received, errors (disabled) and WAN sessions (disabled). Counters reset when the router restarts.
- **Router:** connected clients, clients per band, WAN status, internet connected since, WAN IP (disabled) and firmware.
- **Binary sensor:** Internet.
- **Buttons:** *Refresh* (under Controls) fetches clients and statistics immediately; *Restart* (under Configuration) restarts the router and requires admin.
- **Services:** pause or resume internet for a profile in parental control, and list the profiles.
- **Diagnostics** and a **debug report** without passwords, names or public IP addresses.

## Installation
Requires Home Assistant 2026.8 or later.

[![Add to HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=fatuuse&repository=ha-dlink_r32&category=integration)

1. HACS → Integrations → ⋮ → Custom repositories → `https://github.com/fatuuse/ha-dlink_r32` (Integration).
2. Install **D-Link R32** and restart Home Assistant.
3. Settings → Devices & services. The router is often found automatically (UPnP) and shown under *Discovered*; otherwise, Add integration → **D-Link R32**.
4. Enter the router's IP (for example `192.168.0.1`), username (usually `Admin`) and password.
   If you use `https://`, turn off **Verify SSL certificate**, because the router has a self-signed certificate.

### Manual installation
Each GitHub release has an attached `dlink_r32.zip` (the same file HACS installs). Create the folder `custom_components/dlink_r32/` in your Home Assistant config folder, unzip the file there and restart.

## Updates
Everything is fetched in one call (`GetMultipleResults`) every 30 seconds. Speed in Mbit/s is calculated from the difference between two updates. The interval is changed under **Configure → Settings** (10–600 s). If the router does not support batched calls, single calls are made instead.

Under the same settings: **Consider home** (default 180 s, 0–1800) keeps a client counted as home for this long after it disconnects, so phones that sleep do not flip between home and away. **Add clients without a name** (on by default) can be turned off, so that unnamed clients, for example guest devices with random MAC addresses, get no entities.

Not everything is fetched every time: WAN status, clients and traffic on every update; uptime and WAN address every 5 minutes; and router information (model, firmware, which calls it supports) every 72 hours, at startup and after an outage. Everything is in the same call.

Trackers and sensors per device are created the first time a client connects. Clients that only exist in the router's history get no entities. Disconnected devices can be removed from the device menu (⋮ → Delete); they come back if they connect again.

## Services
- `dlink_r32.pause_profile`: `profile` (name as in the router, or UUID) and `paused` (true pauses, false resumes). Requires admin if a user calls it; automations and scripts can always call it.
- `dlink_r32.get_profiles`: returns the profiles (name, UUID, blocked, number of devices).

The pause uses the same call as the router's web interface. It was tested on a D-Link R32 (firmware 1.11.02): the profile changed state in the router. After the change, the integration reads the profile again, and the service fails if the router does not show the requested state.

## Examples
In the `examples/` folder:
- `notis_internet_nere.yaml`, `notis_ny_klient.yaml`, `narvaro_mobil.yaml`, `enhet_offline.yaml`, `svag_signal.yaml`, `hog_trafik_wan.yaml`: notifications.
- `pausa_profil_kvall.yaml`, `pausa_profil_knapp.yaml`, `hamta_profiler_script.yaml`: parental control.
- `omstart_veckovis.yaml`: restart every week.
- `dataanvandning_utility_meter.yaml`: data usage per day and month.
- `dashboard_router.yaml`: dashboard view.

The entity IDs in the examples are the ones created when Home Assistant is set to Swedish (for example `button.d_link_r32_starta_om`). Replace them, and the profile names, with your own.

## Test the API without Home Assistant
From a computer on the same network, in the repository root folder (Python 3.7 or later, no packages needed):

```bash
python scripts/hnap_probe.py 192.168.0.1 --out probe.txt
```

The script asks for the password, logs in once and calls the router's read functions. The output is cleaned of passwords, names, MAC prefixes, IPv6 and public IP addresses. Check the file before you share it.

The router blocks logins for a while after several failed attempts.

## Security

- **Address:** only `http://` and `https://` are accepted, with an IP address or host name and an optional port. Paths, user names in the address and public IP addresses are rejected, because the router should be reached on the local network.
- **Unencrypted HTTP:** the password is never sent in plain text (the router uses challenge–response with HMAC). But the session cookie and all data, such as client names and MAC and IP addresses, travel unencrypted. Anyone who can intercept the network can read them and, in principle, take over the session. Use `https://` if the router supports it (then turn off certificate checking for the router's self-signed certificate).
- **Responses from the router:** at most 1 MiB per response, redirects are not followed, and web pages or empty responses instead of API responses count as errors.

## Dependencies
The integration uses the `cryptography` package for the AES encryption the router requires. It is part of Home Assistant core and is therefore not listed in `manifest.json`. If Home Assistant ever stops shipping the package, it must be added under `requirements` in the manifest. The CI tests install `cryptography>=42`.

## Troubleshooting
- **Login is refused even though the password is right:** check that Home Assistant's clock is correct. The time is part of the login signature, and the router sends no time that the integration can compare with.
- **"Last seen" is one hour off:** the router's clock is wrong (some firmware versions apply summer time in Europe/Stockholm even in winter). The integration measures the difference and corrects it; the debug log shows `Router LastSeen times are … ahead`. Fix the time in the router if you can.
- **All entities become unavailable for a second:** the integration reloads, for example about 30 seconds after you turn on an entity that was disabled. This is normal.
- **Debug report:** Configure → Create debug report. The file is saved in the config folder.
- **Debug logging:**
  ```yaml
  logger:
    logs:
      custom_components.dlink_r32: debug
  ```

## Remove
Settings → Devices & services → D-Link R32 → ⋮ → Delete. Then remove it in HACS.
