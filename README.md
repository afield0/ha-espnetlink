# ESPNetLink Tracker

A standalone Home Assistant custom integration for vehicles that report over LTE. Each tracker pushes GPS and vehicle status to its own Home Assistant webhook. The integration never contacts the vehicle, manages its firmware, or needs access to its local network.

Pair this integration with the [ESPNetLink vehicle tracking firmware](https://github.com/afield0/espnetlink-fw). The integration has received live LTE reports from [tracker beta 1](https://github.com/afield0/espnetlink-fw/releases/tag/v1.23.1-tracker-beta.1). Each vehicle has its own webhook and device ID. No WiCAN installation, MQTT broker or VPN is required.

## How the two projects work together

| [Firmware settings](https://github.com/afield0/espnetlink-fw#27-power--sleep) | Home Assistant |
| --- | --- |
| GPS speed bands and reporting intervals | See the current interval, speed and vehicle state. Graph speed history and map the device tracker. |
| Quiet period, parked timer and automatic sleep | Track parking time and the next expected report. Set a grace period for late reports. |
| Accelerometer wake threshold | Trigger an [automation](#automations) on a motion wake, even before the first GPS fix. |
| HTTPS webhook with optional gzip and client certificates | Accept full or changed reports. If using mutual TLS, validate the client certificate at the HTTPS endpoint. |

Change the wake threshold and reporting schedule on the device. The integration uses the interval in each report to calculate the next deadline. Changing the grace period in Home Assistant only changes when a report is considered overdue.

## What appears in Home Assistant

- A GPS device tracker with zone support. A report without GPS keeps the last location and fix timestamp, and clears speed, altitude and heading. Use **GPS fix in last report** and **Last GPS fix** to judge freshness.
- Vehicle state, motion, wake reason, automatic sleep setting and reporting interval. The firmware chooses the reporting interval. The integration reads it from each report.
- Speed, heading in degrees, altitude and estimated accuracy. Native units are m/s and meters. Home Assistant can convert sensor units for display.
- **Last seen**, **Next expected report**, **Reporting status** and **Report overdue**. The deadline is the last receipt time plus the reported interval and a configurable grace period. The next expected report timestamp excludes the grace period.
- **Parked since**, **Trip started** and **Last observed trip duration**. A trip spans the first to last observed moving reports and closes on a parked report. Gaps can skew the estimate. Use Home Assistant history for previous trips.

| Reporting status | Meaning |
| --- | --- |
| waiting | No accepted report yet |
| online | Within the reporting window |
| expected_sleep | Last report was parked with GPS and automatic sleep enabled |
| overdue | The deadline passed without a new report |

Expected sleep is inferred. A maintenance hold or failed sleep attempt can leave the device awake. The default 180-second grace allows for modem recovery. With a 30-minute parked interval, an overdue alert fires after 33 minutes of silence. The same grace applies while driving. Adjust it under **Configure** to trade off faster alerts against false alarms. A 300-second fallback applies only when adaptive fields are absent.

## Setup and cutover

1. Copy `custom_components/espnetlink` into the Home Assistant `config/custom_components` directory, then restart Home Assistant. The repository also includes HACS metadata for custom repository installs where repository access is available.
2. Under **Settings → Devices & services → Add integration**, select **ESPNetLink Tracker**. Enter a vehicle name and the 12 hexadecimal digits from the device's `/api/info` field `device_id`. Repeat for each vehicle.
3. Append the generated secret path to your external Home Assistant HTTPS origin. Finish setup before sending reports. Reopen **Configure** to retrieve the path. Treat the entire URL as a credential. The device ID is an identity check, not a secret.
4. Save the device's existing webhook settings privately for rollback. On the ESPNetLink, enable Home Assistant posting and manual override. Use the new URL, retain the existing TLS certificate set and keep mTLS enforcement at the edge. Plain and gzip JSON, full and changed mode are supported. Set the fallback to match the fixed interval if using fixed mode.
5. Check that **Last seen** advances, the device tracker has a current fix, and **Reporting interval** follows the vehicle. Home Assistant may return HTTP 200 for an unregistered webhook, so a device-side success counter alone cannot verify the URL.
6. Keep the previous integration until the new one has been verified. To roll back, restore the old device URL and settings, verify the old last-seen entity updates, then remove the new entry. Removing and recreating an entry generates a new webhook secret.

The webhook accepts external POST requests. Keep the endpoint behind HTTPS and restrict access at your edge. Webhook secrets are stored in Home Assistant config entries. The last observation, including coordinates, is cached in private Home Assistant storage and restored after restart. Removing the entry clears that cache. Recorder history and backups have their own retention policies.

## Automations

Use the **Report overdue** binary sensor for missed check-ins, motion for movement and the tracker for zone departures. To catch a bump before GPS lock, listen for the `espnetlink_wake` event. The firmware repeats its wake reason. The integration uses reason changes and uptime to infer new wakes, including the first observed report. A boot report alone cannot distinguish a power interruption from a planned restart.

```yaml
alias: Vehicle motion wake
triggers:
  - trigger: event
    event_type: espnetlink_wake
    event_data:
      device_id: "001122aabbcc"
      reason: motion
actions:
  - action: persistent_notification.create
    data:
      title: Vehicle tracker
      message: The tracker woke on motion. Check the latest GPS fix.
```

## Development

Use Python 3.13 with [uv](https://github.com/astral-sh/uv).

```sh
uv venv --python 3.13
uv pip install --exclude-newer 2026-02-28 -r requirements-test.txt
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m pytest -q
```

Tests use a temporary Home Assistant configuration and an ephemeral loopback HTTP server. They require no vehicle, credentials or live Home Assistant instance.
