"""Schema 1 ESPNetLink vehicle reports. Only retain fields we use."""

import math
import re
from datetime import UTC, datetime, timedelta

DOMAIN = "espnetlink"
BANDS = ["parked", "stopping", "moving", "driving", "high_speed"]
WAKES = ["boot", "timer", "motion"]
LINKS = ["waiting", "online", "expected_sleep", "overdue"]


class WrongDevice(ValueError):
    """Report does not belong to this webhook."""


def number(value, low, high):
    if (
        type(value) not in (float, int)
        or not low <= value <= high
        or not math.isfinite(value)
    ):
        raise ValueError
    return value


def parse_trail(rows):
    """Decode compact GPS history independently of the current fix."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= 32:
        raise ValueError
    points = []
    last = 0
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != 3
            or any(type(n) is not int for n in row)
        ):
            raise ValueError
        stamp, lat, lon = row
        if not 1577836800 <= stamp < 4102444800 or stamp <= last:
            raise ValueError
        last = stamp
        points.append(
            {
                "timestamp": datetime.fromtimestamp(stamp, UTC).isoformat(),
                "latitude": number(lat, -90000000, 90000000) / 1e6,
                "longitude": number(lon, -180000000, 180000000) / 1e6,
            }
        )
    return points


def parse_report(payload, device_id, fallback):
    if (
        not isinstance(payload, dict)
        or type(payload.get("schema")) is not int
        or payload["schema"] != 1
    ):
        raise ValueError
    status = payload.get("status")
    if not isinstance(status, dict):
        raise ValueError
    # Firmware beta 1 always overlays device_id but omits an unchanged
    # device_type after the initial snapshot, even if that snapshot was lost.
    if status.get("device_id") != device_id or (
        "device_type" in status and status["device_type"] != "espnetlink"
    ):
        raise WrongDevice
    report = {"report_interval_s": fallback}
    if "trail" in payload:
        report["trail"] = parse_trail(payload["trail"])
    tracking = (
        "tracking_state",
        "wake_reason",
        "motion_detected",
        "sleep_enabled",
        "report_interval_s",
    )
    if any(k in status for k in tracking):
        if (
            status.get("tracking_state") not in BANDS
            or status.get("wake_reason") not in WAKES
        ):
            raise ValueError
        for key in ("motion_detected", "sleep_enabled"):
            if not isinstance(status.get(key), bool):
                raise ValueError
        interval = status.get("report_interval_s")
        if type(interval) is not int or not 5 <= interval <= 86400:
            raise ValueError
        report.update({k: status[k] for k in tracking})
    if "uptime" in status:
        uptime = status["uptime"]
        match = isinstance(uptime, str) and re.fullmatch(
            r"(?:(\d{1,6})d )?([01]\d|2[0-3]):([0-5]\d):([0-5]\d)", uptime
        )
        if not match:
            raise ValueError
        days, h, m, s = map(int, match.groups("0"))
        report["uptime_s"] = ((days * 24 + h) * 60 + m) * 60 + s
    if "gps" in payload:
        gps = payload["gps"]
        if not isinstance(gps, dict):
            raise ValueError
        report["latitude"] = number(gps.get("latitude"), -90, 90)
        report["longitude"] = number(gps.get("longitude"), -180, 180)
        for key, low, high in (
            ("accuracy", 0, 100000),
            ("speed", 0, 1000),
            ("altitude", -1500, 100000),
            ("heading", 0, 360),
        ):
            if key in gps:
                report[key] = number(gps[key], low, high)
    return report


def merge(previous, report, now):
    """Keep the last fix, never carry forward a stale driving speed."""
    data = dict(report)
    if "trail" not in report and "trail" in previous:
        data["trail"] = previous["trail"]
    data["last_seen"] = now.isoformat()
    data["gps_fix"] = "latitude" in report
    if data["gps_fix"]:
        data["last_fix"] = data["last_seen"]
    else:
        for key in ("latitude", "longitude", "accuracy", "last_fix"):
            if key in previous:
                data[key] = previous[key]
    reason = data.get("wake_reason")
    # Wake reason is repeated on every post until the next boot.
    new_boot = reason != previous.get("wake_reason")
    if "uptime_s" in previous and "uptime_s" in data:
        elapsed = (now - datetime.fromisoformat(previous["last_seen"])).total_seconds()
        uptime_delta = data["uptime_s"] - previous["uptime_s"]
        new_boot |= uptime_delta < 0 or elapsed - uptime_delta > 30
    # Measure observed trips from the first moving report through the last
    # moving sample. The stationary debounce must not inflate trip duration.
    for key in ("trip_started", "last_moving", "last_trip_s", "parked_since"):
        if key in previous:
            data[key] = previous[key]
    if data.get("motion_detected"):
        data.pop("parked_since", None)
        data.setdefault("trip_started", data["last_seen"])
        data["last_moving"] = data["last_seen"]
    elif data.get("tracking_state") == "parked":
        if "trip_started" in data:
            start = datetime.fromisoformat(data.pop("trip_started"))
            end = datetime.fromisoformat(data.pop("last_moving"))
            data["last_trip_s"] = max(0, round((end - start).total_seconds()))
        data["parked_since"] = previous.get("parked_since", data["last_seen"])
    elif not data.get("tracking_state"):
        for key in ("parked_since", "trip_started", "last_moving"):
            data.pop(key, None)
    return data, reason if new_boot else None


def expected(data):
    if not data:
        return None
    return datetime.fromisoformat(data["last_seen"]) + timedelta(
        seconds=data["report_interval_s"]
    )


def connectivity(data, now, grace):
    due = expected(data)
    if due is None:
        return "waiting"
    if now >= due + timedelta(seconds=grace):
        return "overdue"
    if (
        data.get("sleep_enabled")
        and data.get("tracking_state") == "parked"
        and data["gps_fix"]
    ):
        return "expected_sleep"
    return "online"
