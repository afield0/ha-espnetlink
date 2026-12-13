"""Tracking presets."""

from homeassistant.components.select import SelectEntity

from .controls import Control
from .remote import MODES


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([Mode(entry.runtime_data, "mode", "Tracking mode")])


class Mode(Control, SelectEntity):
    _attr_options = MODES

    @property
    def current_option(self):
        p = self.remote.desired
        return MODES[p["temporary"] or p["base"]] if p else None

    async def async_select_option(self, option):
        await self.set_value(option)
