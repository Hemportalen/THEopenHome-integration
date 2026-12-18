"""A forgotten or lost house code.

An administrator in Home Assistant runs the action THEhomeDisplay: New house
code. Home Assistant answers with a new one-time code. Only the person who ran
the action sees it: it is not written to a notification, the log or a panel.
The code unlocks Admin once, and the panel then asks for a code of your own.

It also helps in an owner change: until the buyer has taken over the owner
account, the seller can still log in and make a new code for the buyer.
"""

from __future__ import annotations

import logging
import secrets

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers.service import async_register_admin_service

from .const import DATA_STORE, DOMAIN, ENTRY_DOMAIN

_LOGGER = logging.getLogger(__name__)

SERVICE_NEW_HOUSE_CODE = "new_house_code"


def register(hass: HomeAssistant) -> None:
    async def new_house_code(call: ServiceCall) -> ServiceResponse:
        code = f"{secrets.randbelow(10000):04d}"
        hass.data[DOMAIN][DATA_STORE].reset_pin(code)
        hass.data[DOMAIN]["admin"] = {}  # every panel locks, and wrong tries start over
        _LOGGER.info("A new one-time house code was made by an administrator")
        return {"code": code}

    async_register_admin_service(
        hass, ENTRY_DOMAIN, SERVICE_NEW_HOUSE_CODE, new_house_code, supports_response=SupportsResponse.ONLY
    )
