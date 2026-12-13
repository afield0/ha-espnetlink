"""Keep the last known GPS fix visible across coverage gaps."""

from homeassistant.components.device_tracker import SourceType
from homeassistant.components.device_tracker.config_entry import TrackerEntity

from .entity import VehicleEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([Location(entry.runtime_data, "location", None)])


class Location(VehicleEntity, TrackerEntity):
    _attr_entity_category = None

    @property
    def source_type(self):
        return SourceType.GPS

    @property
    def latitude(self):
        return self.coordinator.data.get("latitude")

    @property
    def longitude(self):
        return self.coordinator.data.get("longitude")

    @property
    def location_accuracy(self):
        return self.coordinator.data.get("accuracy", 0)

    @property
    def extra_state_attributes(self):
        return {
            key: self.coordinator.data[key]
            for key in ("last_fix", "heading", "altitude", "speed")
            if key in self.coordinator.data
        }
