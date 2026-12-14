"""Set up one secret inbound webhook per vehicle."""

import re

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components import webhook
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv

from .protocol import DOMAIN


def timing(values):
    return {
        vol.Required("fallback", default=values.get("fallback", 300)): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=3600)
        ),
        vol.Required("grace", default=values.get("grace", 180)): vol.All(
            vol.Coerce(int), vol.Range(min=5, max=3600)
        ),
    }


class ESPNetLinkFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            device = user_input["device_id"].strip().lower()
            if not re.fullmatch("[0-9a-f]{12}", device):
                errors["device_id"] = "invalid_device"
            elif not user_input["name"].strip():
                errors["name"] = "invalid_name"
            else:
                await self.async_set_unique_id(device)
                self._abort_if_unique_id_configured()
                self._name = user_input["name"].strip()
                self._data = {
                    "device_id": device,
                    "webhook_id": webhook.async_generate_id(),
                }
                return await self.async_step_confirm()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("name", default="ESPNetLink"): cv.string,
                    vol.Required("device_id"): cv.string,
                }
            ),
            errors=errors,
        )

    async def async_step_confirm(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(
                title=self._name, data=self._data, options=user_input
            )
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={
                "path": webhook.async_generate_path(self._data["webhook_id"])
            },
            data_schema=vol.Schema(timing({})),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return TrackerOptions()


class TrackerOptions(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        return self.async_show_form(
            step_id="init",
            description_placeholders={
                "path": webhook.async_generate_path(
                    self.config_entry.data["webhook_id"]
                ),
                "public_key": self.config_entry.runtime_data.remote.public,
            },
            data_schema=vol.Schema(timing(self.config_entry.options)),
        )
