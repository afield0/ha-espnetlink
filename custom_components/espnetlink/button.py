"""One-shot maintenance hold."""

from homeassistant.components.button import ButtonEntity
from .controls import Control


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([Hold(entry.runtime_data, "hold", "Stay awake for 30 minutes")])


class Hold(Control, ButtonEntity):
    async def async_press(self):
        await self.set_value(1)
