"""Vehicle state, GPS observations and reporting deadlines."""

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass as Class
from homeassistant.components.sensor import SensorEntity
from homeassistant.const import DEGREE, UnitOfLength, UnitOfSpeed, UnitOfTime

from .entity import VehicleEntity
from .remote import MODES
from .protocol import BANDS, LINKS, WAKES, expected


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        [
            Reading(entry.runtime_data, *spec)
            for spec in (
                ("trail", "Last offline route", None),
                ("applied", "Last configuration applied", Class.TIMESTAMP),
                ("reported_mode", "Reported tracking mode", Class.ENUM, None, MODES),
                ("revision", "Applied revision", None),
                ("tracking_state", "Vehicle state", Class.ENUM, None, BANDS),
                ("wake_reason", "Wake reason", Class.ENUM, None, WAKES),
                ("link", "Reporting status", Class.ENUM, None, LINKS),
                (
                    "report_interval_s",
                    "Reporting interval",
                    Class.DURATION,
                    UnitOfTime.SECONDS,
                ),
                ("speed", "Speed", Class.SPEED, UnitOfSpeed.METERS_PER_SECOND),
                ("heading", "Heading", None, DEGREE),
                ("accuracy", "GPS accuracy", Class.DISTANCE, UnitOfLength.METERS),
                ("altitude", "Altitude", Class.DISTANCE, UnitOfLength.METERS),
                ("last_seen", "Last seen", Class.TIMESTAMP),
                ("last_fix", "Last GPS fix", Class.TIMESTAMP),
                ("next_report", "Next expected report", Class.TIMESTAMP),
                ("trip_started", "Trip started", Class.TIMESTAMP),
                (
                    "last_trip_s",
                    "Last observed trip duration",
                    Class.DURATION,
                    UnitOfTime.SECONDS,
                ),
                ("parked_since", "Parked since", Class.TIMESTAMP),
            )
        ]
    )


class Reading(VehicleEntity, SensorEntity):
    def __init__(self, vehicle, key, name, device_class, unit=None, options=None):
        super().__init__(vehicle, key, name)
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_options = options

    _unrecorded_attributes = frozenset({"points"})

    @property
    def extra_state_attributes(self):
        if self.key == "trail":
            return {"points": self.coordinator.data.get("trail", [])}
        return None

    @property
    def native_value(self):
        data = self.coordinator.data
        remote = self.coordinator.remote
        if self.key == "trail":
            return len(data.get("trail", []))
        if self.key == "applied":
            applied = remote.state.get("applied")
            return datetime.fromisoformat(applied) if applied else None
        if self.key == "reported_mode":
            p = remote.reported
            return MODES[p["temporary"] or p["base"]] if p else None
        if self.key == "revision":
            return remote.reported["revision"] if remote.reported else None
        if self.key == "link":
            return self.coordinator.link
        if self.key == "next_report":
            return expected(data)
        value = data.get(self.key)
        if self.device_class == Class.TIMESTAMP and value:
            return datetime.fromisoformat(value)
        return value
