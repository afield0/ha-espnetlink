"""Synthetic firmware observations, independent of any real vehicle."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.espnetlink.protocol import (
    WrongDevice,
    connectivity,
    expected,
    merge,
    parse_report,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)
DEVICE = "001122aabbcc"


def push(**changes):
    status = dict(
        device_id=DEVICE,
        device_type="espnetlink",
        tracking_state="parked",
        report_interval_s=1800,
        wake_reason="timer",
        sleep_enabled=True,
        motion_detected=False,
        uptime="00:00:15",
    )
    status.update(changes)
    return dict(
        schema=1,
        status=status,
        gps=dict(latitude=10, longitude=0, accuracy=4, speed=0, altitude=1, heading=45),
    )


def ingest(payload, old=None, seconds=0):
    return merge(
        old or {}, parse_report(payload, DEVICE, 300), NOW + timedelta(seconds=seconds)
    )


def test_parked_deadline():
    data, wake = ingest(push())
    assert wake == "timer"
    assert connectivity({}, NOW, 180) == "waiting"
    assert expected(data) == NOW + timedelta(minutes=30)
    assert connectivity(data, NOW + timedelta(minutes=32), 180) == "expected_sleep"
    assert connectivity(data, NOW + timedelta(minutes=33), 180) == "overdue"
    assert connectivity(ingest(push(sleep_enabled=False))[0], NOW, 180) == "online"


@pytest.mark.parametrize(
    "band,interval",
    [("moving", 60), ("driving", 30), ("high_speed", 15), ("stopping", 60)],
)
def test_dynamic(band, interval):
    old, _ = ingest(push())
    data, _ = ingest(
        push(
            tracking_state=band,
            motion_detected=band != "stopping",
            report_interval_s=interval,
        ),
        old,
        10,
    )
    assert expected(data) == NOW + timedelta(seconds=10 + interval)
    assert ("parked_since" in data) == (band == "stopping")
    assert connectivity(data, NOW + timedelta(seconds=interval + 191), 180) == "overdue"


def test_bump_without_fix():
    old, _ = ingest(push())
    bump = push(wake_reason="motion", tracking_state="stopping", report_interval_s=60)
    del bump["gps"]
    data, wake = ingest(bump, old, 70)
    assert wake == "motion" and not data["gps_fix"]
    assert data["longitude"] == 0 and data["last_fix"] == old["last_fix"]
    assert "speed" not in data and "heading" not in data
    bump["status"]["uptime"] = "00:01:15"
    assert ingest(bump, data, 130)[1] is None
    assert ingest(bump, data, 400)[1] == "motion"


def test_fixed_mode_and_identity():
    fixed = dict(
        schema=1,
        status=dict(device_type="espnetlink", device_id=DEVICE, uptime="1d 13:00:02"),
    )
    data, _ = ingest(fixed)
    assert data["report_interval_s"] == 300 and data["uptime_s"] == 133202
    with pytest.raises(WrongDevice):
        ingest(push(device_id="112233445566"))


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        [],
        {},
        {"schema": True},
        {"schema": 2},
        push(report_interval_s=True),
        push(report_interval_s=-1),
        push(sleep_enabled=1),
        push(tracking_state="bad"),
        push(wake_reason="bad"),
        push(uptime="invalid"),
    ],
)
def test_bad_report(invalid):
    with pytest.raises(ValueError):
        ingest(invalid)


@pytest.mark.parametrize(
    "field,value",
    [
        ("speed", True),
        ("longitude", 181),
        ("latitude", float("nan")),
        ("heading", 361),
        ("accuracy", -1),
    ],
)
def test_bad_gps(field, value):
    bad = push()
    bad["gps"][field] = value
    with pytest.raises(ValueError):
        ingest(bad)


def test_trip_excludes_quiet_window():
    moving = push(tracking_state="moving", motion_detected=True)
    start, _ = ingest(moving)
    end, _ = ingest(moving, start, 90)
    stopping, _ = ingest(push(tracking_state="stopping"), end, 120)
    parked, _ = ingest(push(), stopping, 390)
    assert parked["last_trip_s"] == 90
    assert "trip_started" not in parked
    next_parked, _ = ingest(push(), parked, 2190)
    assert next_parked["parked_since"] == parked["parked_since"]


def test_changed_report_before_full_snapshot():
    packet = push()
    del packet["status"]["device_type"]
    assert ingest(packet)[0]["tracking_state"] == "parked"
    del packet["status"]["device_id"]
    with pytest.raises(WrongDevice):
        ingest(packet)


@pytest.mark.parametrize("kind", ["wican", None, ""])
def test_reject_explicit_wrong_type(kind):
    with pytest.raises(WrongDevice):
        ingest(push(device_type=kind))


@pytest.mark.parametrize(
    "rows",
    [
        [],
        None,
        [[1709164800, 0, 0]] * 33,
        [[0, 1, 1]],
        [[1709164800, True, 1]],
        [[1709164800, 90000001, 0]],
        [[1709164800, 1, 1], [1709164799, 1, 1]],
    ],
)
def test_bad_history(rows):
    with pytest.raises(ValueError):
        parse_report(
            {"schema": 1, "status": {"device_id": DEVICE}, "trail": rows}, DEVICE, 300
        )
