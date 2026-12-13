"""Automation-friendly tracker flags."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass as Class
from homeassistant.components.binary_sensor import BinarySensorEntity

from .entity import VehicleEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        [
            Flag(entry.runtime_data, *spec)
            for spec in (
                ("motion_detected", "Motion", Class.MOTION),
                ("gps_fix", "GPS fix in last report", None),
                ("sleep_enabled", "Automatic sleep enabled", None),
                ("pending", "Configuration pending", None),
                ("overdue", "Report overdue", Class.PROBLEM),
            )
        ]
    )


class Flag(VehicleEntity, BinarySensorEntity):
    def __init__(self, vehicle, key, name, device_class):
        super().__init__(vehicle, key, name)
        self._attr_device_class = device_class

    @property
    def is_on(self):
        if self.key == "pending":
            return self.coordinator.remote.pending is not None
        if self.key == "overdue":
            return self.coordinator.link == "overdue" if self.coordinator.data else None
        return self.coordinator.data.get(self.key)
