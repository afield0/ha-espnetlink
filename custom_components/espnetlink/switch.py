"""Sleep and motion wake controls."""

from homeassistant.components.switch import SwitchEntity
from .controls import Control


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        [
            Setting(entry.runtime_data, k, name)
            for k, name in (
                ("automatic_sleep", "Automatic sleep"),
                ("wake_on_bump", "Wake on bump"),
            )
        ]
    )


class Setting(Control, SwitchEntity):
    @property
    def is_on(self):
        return bool(self.remote.desired[self.key]) if self.remote.desired else None

    async def async_turn_on(self, **kwargs):
        await self.set_value(1)

    async def async_turn_off(self, **kwargs):
        await self.set_value(0)
