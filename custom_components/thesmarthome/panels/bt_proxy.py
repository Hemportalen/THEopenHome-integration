"""Add a panel's Bluetooth proxy to Home Assistant when its agent reports it running.

The proxy (btproxy) speaks ESPHome's API, so it becomes an ESPHome device. It cannot take
an encryption key from Home Assistant, so the panel makes its own key when the proxy is
installed and the agent reports it here; THEsmartHome adds the proxy with it, through
ESPHome's own config flow, instead of leaving a card to confirm for each panel.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

_LOGGER = logging.getLogger(__name__)

ESPHOME = "esphome"
PORT = 6053


def _added(hass: HomeAssistant, ip: str) -> bool:
    return any(e.data.get("host") == ip for e in hass.config_entries.async_entries(ESPHOME, include_ignore=False))


async def async_add_bt_proxy(hass: HomeAssistant, panel_id: str, ip: str, key: str) -> bool:
    """Add the proxy at <ip>:6053 with its key unless it is there. True if it is now."""
    if _added(hass, ip):
        return True
    flows = hass.config_entries.flow
    flow_id = None
    try:
        result = await flows.async_init(ESPHOME, context={"source": SOURCE_USER})
        flow_id = result.get("flow_id")
        if result.get("type") is FlowResultType.FORM and result.get("step_id") == "user":
            result = await flows.async_configure(flow_id, {"host": ip, "port": PORT})
        if result.get("type") is FlowResultType.FORM and result.get("step_id") == "encryption_key":
            result = await flows.async_configure(flow_id, {"noise_psk": key})
    except Exception:  # noqa: BLE001 - never let this break the panel
        _LOGGER.warning("Could not add the Bluetooth proxy of panel %s at %s", panel_id, ip, exc_info=True)
        if flow_id and any(f["flow_id"] == flow_id for f in flows.async_progress()):
            flows.async_abort(flow_id)
        return False
    if result.get("type") is FlowResultType.CREATE_ENTRY:
        _LOGGER.info("Added the Bluetooth proxy of panel %s (%s)", panel_id, ip)
        return True
    if result.get("type") is FlowResultType.FORM:
        # Not reachable yet, or a wrong key: no card is left behind; the next report tries again.
        flows.async_abort(result["flow_id"])
    _LOGGER.debug("Bluetooth proxy of panel %s not added: %s", panel_id, result.get("errors") or result.get("reason"))
    return result.get("type") is FlowResultType.ABORT and result.get("reason") == "already_configured"
