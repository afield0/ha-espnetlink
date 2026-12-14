"""Per-entry signing key and durable desired state for ET3 and ET4."""

import asyncio
import re

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .protocol import DOMAIN

MODES = ["custom", "normal", "battery_saver", "armed", "recovery", "maintenance"]
FIELDS = (
    "revision",
    "base",
    "automatic_sleep",
    "wake_on_bump",
    "bump_mg",
    "stationary_minutes",
    "parked_minutes",
    "moving_seconds",
    "medium_speed",
    "medium_seconds",
    "high_speed",
    "high_seconds",
    "temporary",
    "until",
    "hold",
    "metric",
)
OFFLINE = ("offline_minutes", "first_retry_minutes", "max_retry_minutes")
LIMITS = {
    "offline_minutes": (1, 30),
    "first_retry_minutes": (5, 1440),
    "max_retry_minutes": (5, 1440),
    "revision": (0, 2**32 - 1),
    "base": (0, 3),
    "automatic_sleep": (0, 1),
    "wake_on_bump": (0, 1),
    "bump_mg": (4, 995),
    "stationary_minutes": (1, 120),
    "parked_minutes": (5, 1440),
    "moving_seconds": (5, 3600),
    "medium_speed": (4, 500),
    "medium_seconds": (5, 3600),
    "high_speed": (5, 600),
    "high_seconds": (5, 3600),
    "temporary": (0, 5),
    "until": (0, 2**32 - 1),
    "hold": (0, 1),
    "metric": (0, 1),
    "recovery_minutes": (1, 1440),
}


def valid(p):
    extended = any(k in p for k in OFFLINE)
    for field in FIELDS + OFFLINE if extended else FIELDS:
        lo, hi = LIMITS[field]
        if type(p.get(field)) is not int or not lo <= p[field] <= hi:
            return False
    if extended and p["first_retry_minutes"] > p["max_retry_minutes"]:
        return False
    return (
        p["moving_seconds"] >= p["medium_seconds"] >= p["high_seconds"]
        and 3 + p["metric"] < p["medium_speed"] < p["high_speed"]
        and p["temporary"] in (0, 4, 5)
        and bool(p["temporary"]) == bool(p["until"])
    )


def observation(rc, key_id):
    """A malformed or unpaired extension cannot request a signed reply."""
    if (
        not isinstance(rc, list)
        or len(rc) not in (len(FIELDS) + 2, len(FIELDS) + len(OFFLINE) + 2)
        or rc[0] != key_id
    ):
        return None
    if not isinstance(rc[1], str) or not re.fullmatch("[0-9a-f]{32}", rc[1]):
        return None
    fields = FIELDS if len(rc) == len(FIELDS) + 2 else FIELDS + OFFLINE
    policy = dict(zip(fields, rc[2:], strict=True))
    return policy if valid(policy) and not policy["hold"] else None


def change(policy, key, value, now, duration):
    p = policy.copy()
    if key == "mode" and value in MODES:
        mode = MODES.index(value)
        if mode >= 4:
            p.update(temporary=mode, until=now + 60 * (duration if mode == 4 else 30))
        else:
            p.update(base=mode, temporary=0, until=0)
            if mode:
                park, moving, medium, high = {
                    1: (30, 60, 30, 15),
                    2: (360, 60, 60, 60),
                    3: (15, 15, 15, 15),
                }[mode]
                p.update(
                    automatic_sleep=1,
                    wake_on_bump=1,
                    parked_minutes=park,
                    moving_seconds=moving,
                    medium_seconds=medium,
                    high_seconds=high,
                )
    elif key == "hold":
        p["hold"] = 1
    elif key in FIELDS[2:12] or (key in OFFLINE and key in p):
        if not isinstance(value, (int, float)) or not float(value).is_integer():
            raise HomeAssistantError("Enter a whole number")
        if key not in OFFLINE:
            p.update(base=0)
        p[key] = int(value)
    else:
        raise HomeAssistantError("Unsupported tracker setting")
    if not valid(p):
        if key in OFFLINE:
            raise HomeAssistantError(
                "Choose a valid retry range with first retry no greater than maximum"
            )
        raise HomeAssistantError(
            "Check the speed thresholds and use equal or shorter intervals at higher speeds"
        )
    return p


def key_store(hass, entry):
    return Store(hass, 1, f"{DOMAIN}.remote.{entry.entry_id}", private=True)


class Remote:
    """Keep keys and commands out of the observation cache and state attributes."""

    def __init__(self, hass, entry):
        self.store = key_store(hass, entry)
        self.device = entry.data["device_id"]
        self.lock = asyncio.Lock()
        self.state = {}
        self.reported = None

    async def load(self):
        data = await self.store.async_load()
        if data is None:
            key = ec.generate_private_key(ec.SECP256R1())
            data = {
                "secret": format(key.private_numbers().private_value, "064x"),
                "recovery_minutes": 240,
            }
            await self.store.async_save(data)
        self.state = data
        self.key = ec.derive_private_key(int(data["secret"], 16), ec.SECP256R1())
        self.public = (
            self.key.public_key()
            .public_bytes(
                serialization.Encoding.X962,
                serialization.PublicFormat.UncompressedPoint,
            )
            .hex()
        )
        self.key_id = self.public[2:18]

    @property
    def pending(self):
        return self.state.get("pending")

    @property
    def desired(self):
        return self.pending or self.reported

    async def save(self, **changes):
        updated = {**self.state, **changes}
        await self.store.async_save(updated)
        self.state = updated

    async def queue(self, key, value):
        async with self.lock:
            if self.reported is None:
                raise HomeAssistantError(
                    "Pair the device and wait for its first signed-control check-in"
                )
            if key == "recovery_minutes":
                if not 1 <= value <= 1440 or not float(value).is_integer():
                    raise HomeAssistantError("Choose 1–1440 minutes")
                await self.save(recovery_minutes=int(value))
                return
            now = int(dt_util.utcnow().timestamp())
            desired = self.desired
            conflict = self.pending and self.reported["revision"] >= desired["revision"]
            if conflict:
                # A restored HA backup must never silently roll the tracker back.
                desired = self.reported
            custom = self.state.get("custom")
            if desired["base"] == 0:
                custom = {k: desired[k] for k in FIELDS[2:12]}
                custom["metric"] = desired["metric"]
            p = change(desired, key, value, now, self.state["recovery_minutes"])
            if key == "mode" and value == "custom" and custom:
                p.update(custom)
            if p == desired and key != "hold" and not conflict:
                return
            p["revision"] = max(desired["revision"], self.state.get("sequence", 0)) + 1
            if not valid(p):
                raise HomeAssistantError("Tracker revision exhausted")
            await self.save(pending=p, sequence=p["revision"], custom=custom)

    def sign(self, nonce, p):
        extended = "offline_minutes" in p
        fields = FIELDS + OFFLINE if extended else FIELDS
        version = "ET4" if extended else "ET3"
        values = ",".join(str(p[k]) for k in fields)
        message = f"{version}:{self.device}:{nonce}:{values}".encode("ascii")
        der = self.key.sign(message, ec.ECDSA(hashes.SHA256()))
        r, s = utils.decode_dss_signature(der)
        return message + b":" + f"{r:064x}{s:064x}".encode("ascii")

    async def receive(self, rc, now):
        async with self.lock:
            p = observation(rc, self.key_id)
            self.reported = p
            if not p or not self.pending:
                return None
            target = self.pending.copy()
            if "offline_minutes" in p and "offline_minutes" not in target:
                # A beta 3 request may still be queued at firmware upgrade.
                target.update({k: p[k] for k in OFFLINE})
                await self.save(pending=target)
            elif "offline_minutes" in target and "offline_minutes" not in p:
                # Never silently acknowledge a partial policy after downgrade.
                return None
            if target["revision"] == p["revision"]:
                # Hold is consumed once. The device may have already reverted
                # an expired override before delivering the acknowledgement.
                target["hold"] = 0
                if target["until"] <= now.timestamp() and not p["temporary"]:
                    target.update(temporary=0, until=0)
                if p == target:
                    await self.save(pending=None, applied=now.isoformat())
                return None
            if target["revision"] < p["revision"]:
                return None
            if target["temporary"] and target["until"] <= now.timestamp():
                target.update(temporary=0, until=0)
                if {**target, "revision": p["revision"]} == p:
                    # Nothing else changed while asleep. Avoid a flash write
                    # and never mark an undelivered temporary mode as applied.
                    await self.save(pending=None)
                    return None
                await self.save(pending=target)
            return self.sign(rc[1], target)
