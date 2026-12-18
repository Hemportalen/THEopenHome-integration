"""A new owner: THEsmartHome forgets what it learned about the people before.

Every voice, every person's role and the brain's history, habits and
suggestions are forgotten, and the brain starts learning again from now on
(the history it gets from Home Assistant starts at the handover, never
before it). Rooms, devices, modules and settings are kept.

Used by the house's Configure > New owner and by the wall panels' handover
(the service thesmarthome.new_owner, administrators only).
"""

from __future__ import annotations

import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service import async_register_admin_service

from .brain_link import BrainError
from .const import CONF_NEW_OWNER_SINCE, CONF_PEOPLE, DOMAIN, SERVICE_NEW_OWNER
from .devices import house_entry


async def async_new_owner(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget the people. Raises BrainError if the brain is set up but cannot be reached."""
    brain = hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get("brain")
    if brain is not None:
        await brain.async_forget_voices()
        await brain.async_forget_memory()
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PEOPLE: {}, CONF_NEW_OWNER_SINCE: time.time()}
    )


def register(hass: HomeAssistant) -> None:
    """thesmarthome.new_owner, for the wall panels' handover."""
    if hass.services.has_service(DOMAIN, SERVICE_NEW_OWNER):
        return

    async def new_owner(call: ServiceCall) -> None:
        entry = house_entry(hass)
        if entry is None:
            raise HomeAssistantError("THEsmartHome is not set up")
        try:
            await async_new_owner(hass, entry)
        except BrainError as err:
            raise HomeAssistantError(f"THEsmartHome's brain could not forget: {err}") from err

    async_register_admin_service(hass, DOMAIN, SERVICE_NEW_OWNER, new_owner)
