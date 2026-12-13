"""Receive ESPNetLink vehicle webhooks without polling the vehicle."""

import json
import logging
from datetime import timedelta

from aiohttp import web
from aiohttp.web_protocol import RequestPayloadError
from homeassistant.components import webhook
from homeassistant.const import Platform
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .protocol import DOMAIN, WrongDevice, connectivity, expected, merge, parse_report

from .remote import Remote, key_store

PLATFORMS = [
    Platform.DEVICE_TRACKER,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.SELECT,
    Platform.BUTTON,
]
MAX_BODY = 65536


def storage(hass, entry):
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}", private=True)


class Vehicle(DataUpdateCoordinator):
    """Push-only coordinator with one cancellable deadline per vehicle."""

    def __init__(self, hass, entry):
        super().__init__(
            hass, logging.getLogger(__name__), name=DOMAIN, config_entry=entry
        )
        self.store = storage(hass, entry)
        self.remote = Remote(hass, entry)
        self.cancel_deadline = None
        self.active = True

    @property
    def grace(self):
        return self.config_entry.options.get("grace", 180)

    @property
    def link(self):
        return connectivity(self.data, dt_util.utcnow(), self.grace)

    @callback
    def schedule(self):
        if self.cancel_deadline:
            self.cancel_deadline()
            self.cancel_deadline = None
        due = expected(self.data)
        if due and self.link != "overdue":
            self.cancel_deadline = async_track_point_in_utc_time(
                self.hass, self.expire, due + timedelta(seconds=self.grace)
            )

    @callback
    def expire(self, now):
        self.cancel_deadline = None
        self.async_update_listeners()

    @callback
    def close(self):
        self.active = False
        if self.cancel_deadline:
            self.cancel_deadline()

    async def receive(self, hass, webhook_id, request):
        # aiohttp decodes Content-Encoding: gzip before yielding chunks.
        body = bytearray()
        try:
            stream = request.content
            while chunk := await stream.read(8192):
                if len(body) + len(chunk) > MAX_BODY:
                    return web.Response(status=413)
                body.extend(chunk)
            entry = self.config_entry
            payload = json.loads(body)
            report = parse_report(
                payload,
                entry.data["device_id"],
                entry.options.get("fallback", 300),
            )
        except WrongDevice:
            return web.Response(status=403)
        except (
            ValueError,
            RecursionError,
            OverflowError,
            RequestPayloadError,
            web.HTTPBadRequest,
        ):
            return web.Response(status=400)
        if not self.active:
            return web.Response(status=503)
        now = dt_util.utcnow()
        reply = await self.remote.receive(payload["status"].get("rc"), now)
        if not self.active:
            return web.Response(status=503)
        recovered = "trail" in report and self.data.get("trail") != report["trail"]
        data, wake = merge(self.data, report, now)
        if self.remote.reported:
            data["remote_policy"] = self.remote.reported
            data["key_id"] = self.remote.key_id
        self.async_set_updated_data(data)
        self.schedule()
        if recovered:
            # Persist the batch before allowing the device to clear RTC memory.
            await self.store.async_save(data)
            hass.bus.async_fire(
                "espnetlink_offline_route",
                {"device_id": entry.data["device_id"], "points": data["trail"]},
            )
        else:
            self.store.async_delay_save(lambda: data, 2)
        if wake:
            hass.bus.async_fire(
                f"{DOMAIN}_wake", {"device_id": entry.data["device_id"], "reason": wake}
            )
        if reply:
            return web.Response(
                body=reply,
                content_type="text/plain",
                headers={"Cache-Control": "no-store"},
            )
        return web.Response(status=204)


async def async_setup_entry(hass, entry):
    vehicle = Vehicle(hass, entry)
    vehicle.data = await vehicle.store.async_load() or {}
    await vehicle.remote.load()
    if vehicle.data.get("key_id") == vehicle.remote.key_id:
        vehicle.remote.reported = vehicle.data.get("remote_policy")
    entry.runtime_data = vehicle
    hook = entry.data["webhook_id"]
    webhook.async_register(
        hass,
        DOMAIN,
        entry.title,
        hook,
        vehicle.receive,
        local_only=False,
        allowed_methods=["POST"],
    )
    entry.async_on_unload(lambda: webhook.async_unregister(hass, hook))
    entry.async_on_unload(vehicle.close)
    entry.async_on_unload(entry.add_update_listener(reload_entry))
    vehicle.schedule()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def reload_entry(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    vehicle = entry.runtime_data
    vehicle.close()
    await vehicle.store.async_save(vehicle.data)
    return True


async def async_remove_entry(hass, entry):
    await storage(hass, entry).async_remove()
    await key_store(hass, entry).async_remove()
