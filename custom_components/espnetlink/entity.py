"""Common vehicle registry identity."""

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .protocol import DOMAIN


class VehicleEntity(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, vehicle, key, name):
        super().__init__(vehicle)
        entry = vehicle.config_entry
        device = entry.data["device_id"]
        self.key = key
        self._attr_name = name
        self._attr_unique_id = f"{device}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device)},
            name=entry.title,
            manufacturer="MeatPi",
            model="ESPNetLink",
        )
