"""Tracking policy and recovery duration."""

from homeassistant.components.number import NumberEntity, NumberMode
from .controls import Control
from .remote import LIMITS, OFFLINE


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        [
            Setting(entry.runtime_data, *spec)
            for spec in (
                ("bump_mg", "Bump threshold", "mg"),
                ("stationary_minutes", "Stationary timeout", "min"),
                ("parked_minutes", "Parked reporting interval", "min"),
                ("moving_seconds", "Moving reporting interval", "s"),
                ("medium_speed", "Medium speed threshold", None),
                ("medium_seconds", "Medium reporting interval", "s"),
                ("high_speed", "High speed threshold", None),
                ("high_seconds", "High reporting interval", "s"),
                ("offline_minutes", "Extra parked time for GPS or delivery", "min"),
                ("first_retry_minutes", "First offline retry", "min"),
                ("max_retry_minutes", "Maximum offline retry", "min"),
                ("recovery_minutes", "Recovery duration", "min"),
            )
        ]
    )


class Setting(Control, NumberEntity):
    _attr_mode = NumberMode.BOX
    _attr_native_step = 1

    def __init__(self, vehicle, key, name, unit):
        super().__init__(vehicle, key, name)
        self._attr_native_min_value, self._attr_native_max_value = LIMITS[key]
        self.unit = unit

    @property
    def available(self):
        return super().available and (
            self.key not in OFFLINE or self.key in self.remote.reported
        )

    @property
    def native_unit_of_measurement(self):
        if self.unit:
            return self.unit
        return "km/h" if (self.remote.desired or {}).get("metric") else "mph"

    @property
    def native_value(self):
        if self.key == "recovery_minutes":
            return self.remote.state[self.key]
        return self.remote.desired.get(self.key) if self.remote.desired else None

    async def async_set_native_value(self, value):
        await self.set_value(value)
