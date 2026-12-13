"""Run the custom integration with local Home Assistant registries and webhook dispatcher."""

import gzip
import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util


@pytest.mark.asyncio
async def test_core(tmp_path):
    (tmp_path / "custom_components").symlink_to(
        Path(__file__).resolve().parents[1] / "custom_components"
    )
    hass = core.HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await loader.async_get_custom_components(hass)
    await bootstrap.async_load_base_functionality(hass)
    # Route only the test webhook through an ephemeral loopback server.
    hass.config.components.add("webhook")
    domain = "espnetlink"
    device = "001122aabbcc"
    flow = hass.config_entries.flow
    step = await flow.async_init(domain, context={"source": "user"})
    assert step["step_id"] == "user"
    confirm = await flow.async_configure(
        step["flow_id"], {"name": "Test car", "device_id": device}
    )
    path = confirm["description_placeholders"]["path"]
    result = await flow.async_configure(
        step["flow_id"], {"fallback": 300, "grace": 180}
    )
    entry = result["result"]
    await hass.async_block_till_done()
    assert entry.state == ConfigEntryState.LOADED
    hook = entry.data["webhook_id"]
    assert path == webhook.async_generate_path(hook)

    events = []

    @core.callback
    def receive(event):
        events.append(event.data)

    hass.bus.async_listen("espnetlink_wake", receive)

    async def handler(request):
        return await webhook.async_handle_webhook(hass, hook, request)

    app = web.Application()
    app.router.add_route("*", path, handler)
    async with TestClient(TestServer(app)) as client:
        data = dict(
            schema=1,
            status=dict(
                device_type=domain,
                device_id=device,
                tracking_state="driving",
                wake_reason="motion",
                sleep_enabled=True,
                motion_detected=True,
                report_interval_s=30,
                uptime="00:01:00",
            ),
            gps=dict(
                latitude=12,
                longitude=-45,
                speed=10,
                heading=270,
                altitude=23,
                accuracy=5,
            ),
        )
        assert (
            await client.post(
                path,
                data=gzip.compress(json.dumps(data).encode()),
                headers={
                    "Content-Encoding": "gzip",
                    "Content-Type": "application/json",
                },
            )
        ).status == 204
        await hass.async_block_till_done()

        def state(platform, key):
            entity_id = er.async_get(hass).async_get_entity_id(
                platform, domain, f"{device}_{key}"
            )
            return hass.states.get(entity_id)

        assert state("sensor", "tracking_state").state == "driving"
        assert state("binary_sensor", "motion_detected").state == "on"
        assert state("device_tracker", "location").attributes["longitude"] == -45
        assert state("sensor", "link").state == "online"
        future = dt_util.utcnow() + timedelta(seconds=211)
        with patch.object(dt_util, "utcnow", return_value=future):
            vehicle = entry.runtime_data
            vehicle.cancel_deadline()
            vehicle.expire(future)
            assert state("binary_sensor", "overdue").state == "on"
            assert state("sensor", "link").state == "overdue"
        del data["gps"]
        del data["status"]["device_type"]
        assert (await client.post(path, json=data)).status == 204
        assert state("sensor", "speed").state == "unknown"
        assert state("binary_sensor", "overdue").state == "off"
        await hass.async_block_till_done()
        assert events == [{"device_id": device, "reason": "motion"}]
        assert state("device_tracker", "location").attributes["longitude"] == -45
        assert (await client.post(path, data=b"bad")).status == 400
        assert (await client.post(path, data=b" " * 65537)).status == 413
        remote = entry.runtime_data.remote
        public = remote.public
        options = await hass.config_entries.options.async_init(entry.entry_id)
        assert options["description_placeholders"]["public_key"] == public
        assert state("select", "mode").state == "unavailable"
        rc = [
            remote.key_id,
            "ab" * 16,
            0,
            0,
            1,
            1,
            50,
            10,
            30,
            60,
            15,
            30,
            45,
            15,
            0,
            0,
            0,
            0,
        ]
        data["status"]["rc"] = rc
        assert (await client.post(path, json=data)).status == 204
        assert state("select", "mode").state == "custom"

        async def control(platform, key, service, **kwargs):
            await hass.services.async_call(
                platform,
                service,
                {"entity_id": state(platform, key).entity_id, **kwargs},
                blocking=True,
            )

        await control("select", "mode", "select_option", option="armed")
        await control("button", "hold", "press")
        assert state("binary_sensor", "pending").state == "on"
        assert state("select", "mode").state == "armed"
        assert state("sensor", "reported_mode").state == "custom"
        assert await hass.config_entries.async_reload(entry.entry_id)
        assert entry.runtime_data.remote.public == public
        del data["status"]["rc"]
        assert (await client.post(path, json=data)).status == 204
        assert state("binary_sensor", "pending").state == "on"
        data["status"]["rc"] = ["00" * 8, *rc[1:]]
        assert (await client.post(path, json=data)).status == 204
        data["status"]["rc"] = rc
        for challenge in ("ab" * 16, "cd" * 16):
            rc[1] = challenge
            response = await client.post(
                path,
                data=gzip.compress(json.dumps(data).encode()),
                headers={
                    "Content-Encoding": "gzip",
                    "Content-Type": "application/json",
                },
            )
            assert response.status == 200
            message, signature = (await response.read()).rsplit(b":", 1)
            assert (
                message.decode()
                == f"ET3:{device}:{challenge}:2,3,1,1,50,10,15,15,15,15,45,15,0,0,1,0"
            )
            key = ec.EllipticCurvePublicKey.from_encoded_point(
                ec.SECP256R1(), bytes.fromhex(public)
            )
            key.verify(
                utils.encode_dss_signature(
                    int(signature[:64], 16), int(signature[64:], 16)
                ),
                message,
                ec.ECDSA(hashes.SHA256()),
            )
        rc[2:] = [int(v) for v in message.split(b":")[-1].split(b",")]
        rc[-2] = 0
        rc[6] += 1
        assert (await client.post(path, json=data)).status == 204
        assert state("binary_sensor", "pending").state == "on"
        rc[6] -= 1
        assert (await client.post(path, json=data)).status == 204
        assert state("binary_sensor", "pending").state == "off"
        assert state("sensor", "applied").state != "unknown"
        assert state("sensor", "reported_mode").state == "armed"
        await control("switch", "wake_on_bump", "turn_off")
        await control("number", "bump_mg", "set_value", value=74)
        assert entry.runtime_data.remote.pending["bump_mg"] == 74
        assert entry.runtime_data.remote.pending["wake_on_bump"] == 0
        assert state("number", "offline_minutes").state == "unavailable"
        rc.extend([2, 15, 120])
        data["trail"] = [
            [1709164800, 12345678, -98765432],
            [1709164860, 12345679, -98765433],
        ]
        routes = []

        @core.callback
        def route(event):
            routes.append(event.data)

        hass.bus.async_listen("espnetlink_offline_route", route)
        response = await client.post(path, json=data)
        assert response.status == 200
        assert (await response.read()).startswith(b"ET4:")
        assert float(state("number", "offline_minutes").state) == 2
        await control("number", "offline_minutes", "set_value", value=3)
        response = await client.post(path, json=data)
        message, signature = (await response.read()).rsplit(b":", 1)
        assert message.endswith(b",3,15,120")
        key.verify(
            utils.encode_dss_signature(
                int(signature[:64], 16), int(signature[64:], 16)
            ),
            message,
            ec.ECDSA(hashes.SHA256()),
        )
        rc[2:] = [int(v) for v in message.split(b":")[-1].split(b",")]
        del data["trail"]
        assert (await client.post(path, json=data)).status == 204
        await hass.async_block_till_done()
        assert len(routes) == 1
        assert routes[0]["points"][0] == dict(
            timestamp="2024-02-29T00:00:00+00:00",
            latitude=12.345678,
            longitude=-98.765432,
        )
        assert state("binary_sensor", "pending").state == "off"
        assert state("sensor", "trail").state == "2"
        assert state("device_tracker", "location").attributes["longitude"] == -45
        data["status"]["device_id"] = "ffffffffffff"
        assert (await client.post(path, json=data)).status == 403
        assert await hass.config_entries.async_reload(entry.entry_id)
        assert state("device_tracker", "location").attributes["longitude"] == -45
        assert state("sensor", "trail").attributes["points"] == routes[0]["points"]
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert hook not in hass.data["webhook"]
    await hass.async_stop(force=True)
