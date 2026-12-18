"""Add a panel's Thread border router to Home Assistant when its agent reports it running.

Home Assistant's OpenThread Border Router integration then gives it the house's
preferred Thread network (it does so for a border router without a network), so the
panel extends the existing Thread network instead of starting its own.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

_LOGGER = logging.getLogger(__name__)

OTBR_DOMAIN = "otbr"
OTBR_PORT = 8081


def otbr_url(ip: str) -> str:
    return f"http://{ip}:{OTBR_PORT}"


async def async_add_border_router(hass: HomeAssistant, panel_id: str, ip: str) -> bool:
    """Add http://<ip>:8081 to the OTBR integration unless it is there. True if it is now."""
    url = otbr_url(ip)
    for entry in hass.config_entries.async_entries(OTBR_DOMAIN):
        if entry.data.get("url", "").rstrip("/") == url:
            return True
    try:
        result = await hass.config_entries.flow.async_init(
            OTBR_DOMAIN, context={"source": SOURCE_USER}, data={"url": url}
        )
    except Exception:  # noqa: BLE001 - never let this break the panel
        _LOGGER.warning("Could not add the Thread border router of panel %s at %s", panel_id, url, exc_info=True)
        return False
    if result.get("type") is FlowResultType.CREATE_ENTRY:
        _LOGGER.info("Added the Thread border router of panel %s (%s)", panel_id, url)
        return True
    if result.get("type") is FlowResultType.FORM:
        # Not reachable yet, or already added under another address: let it go.
        hass.config_entries.flow.async_abort(result["flow_id"])
    _LOGGER.debug("Thread border router of panel %s not added: %s", panel_id, result.get("errors") or result)
    return False
