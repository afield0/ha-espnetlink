"""Exercise tracker policy changes with a synthetic paired device."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.espnetlink import remote

BASE = [0, 0, 1, 1, 80, 10, 45, 90, 15, 30, 45, 15, 0, 0, 0, 0]


@pytest_asyncio.fixture
async def paired():
    with patch.object(remote, "key_store", return_value=AsyncMock()) as store:
        store.return_value.async_load.return_value = None
        tracker = remote.Remote(
            None, SimpleNamespace(data={"device_id": "001122aabbcc"})
        )
        await tracker.load()
    rc = [tracker.key_id, "cd" * 16, *BASE]
    await tracker.receive(rc, dt_util.utcnow())
    return tracker, rc


@pytest.mark.asyncio
async def test_modes_and_expiry(paired):
    tracker, rc = paired
    now = dt_util.utcnow()
    await tracker.queue("recovery_minutes", 15)
    assert tracker.pending is None
    await tracker.queue("mode", "recovery")
    assert tracker.pending["temporary"] == 4
    assert abs(tracker.pending["until"] - now.timestamp() - 900) < 2
    assert await tracker.receive(rc, now + timedelta(minutes=16)) is None
    assert tracker.pending is None and "applied" not in tracker.state
    await tracker.queue("mode", "battery_saver")
    assert tracker.pending["parked_minutes"] == 360
    await tracker.queue("mode", "maintenance")
    assert tracker.pending["temporary"] == 5
    assert await tracker.receive(rc, now + timedelta(minutes=31))
    assert tracker.pending["temporary"] == 0
    assert tracker.pending["parked_minutes"] == 360
    await tracker.queue("mode", "custom")
    assert tracker.pending["parked_minutes"] == 45
    assert tracker.pending["moving_seconds"] == 90


@pytest.mark.asyncio
async def test_newer_device_revision(paired):
    tracker, rc = paired
    await tracker.queue("mode", "normal")
    rc[2] = 91
    assert await tracker.receive(rc, dt_util.utcnow()) is None
    await tracker.queue("wake_on_bump", 0)
    assert tracker.pending["revision"] == 92
    assert tracker.pending["parked_minutes"] == 45
    await tracker.queue("wake_on_bump", 0)
    assert tracker.pending["revision"] == 92


@pytest.mark.asyncio
async def test_reject_invalid(paired):
    tracker, rc = paired
    for key, value in [
        ("bump_mg", 1000),
        ("bump_mg", 4.5),
        ("high_speed", 15),
        ("medium_seconds", 91),
        ("url", 1),
        ("recovery_minutes", 1441),
    ]:
        with pytest.raises(HomeAssistantError):
            await tracker.queue(key, value)
    await tracker.queue("mode", "normal")
    for bad in ([], rc[:-1], [rc[0], "bad", *BASE], rc + [0], rc[:-1] + [True]):
        assert await tracker.receive(bad, dt_util.utcnow()) is None
        assert tracker.reported is None
    with pytest.raises(HomeAssistantError):
        await tracker.queue("hold", 1)


@pytest.mark.asyncio
async def test_offline_settings(paired):
    tracker, rc = paired
    with pytest.raises(HomeAssistantError):
        await tracker.queue("offline_minutes", 2)
    await tracker.receive([*rc, 2, 15, 120], dt_util.utcnow())
    for key, value in [
        ("max_retry_minutes", 10),
        ("first_retry_minutes", 1441),
        ("offline_minutes", 0),
    ]:
        with pytest.raises(HomeAssistantError):
            await tracker.queue(key, value)
    await tracker.queue("first_retry_minutes", 10)
    assert tracker.pending["first_retry_minutes"] == 10
    assert await tracker.receive(rc, dt_util.utcnow()) is None
    assert tracker.pending is not None
