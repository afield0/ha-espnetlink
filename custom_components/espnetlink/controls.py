"""Requested settings are separate from device-confirmed sensors."""

from .entity import VehicleEntity


class Control(VehicleEntity):
    @property
    def remote(self):
        return self.coordinator.remote

    @property
    def available(self):
        return super().available and self.remote.reported is not None

    async def set_value(self, value):
        await self.remote.queue(self.key, value)
        self.coordinator.async_update_listeners()
