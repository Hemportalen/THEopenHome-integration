"""The link to each panel's agent over MQTT.

Topics (all under thesmarthome/panel/<panel id>/):

  settings   retained, from Home Assistant: the panel's effective settings
  command    from Home Assistant, JSON: {"cmd": "restart" | "shutdown" | "reload" |
             "screen_on" | "screen_off" | "update"}
  state      retained, from the agent, JSON: screen, cpu_temp, booted, ip, mac, version
  status     retained, from the agent: online / offline (last will)

The panel's entities (brightness, screen, restart, temperature, update ...) belong
to this integration and read these topics, so each panel is one device under
Settings → Devices & services → THEhomeDisplay. Without MQTT the UI still
works; only the agent's functions are gone.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DATA_STORE, DOMAIN, ENTRY_DOMAIN, OLD_TOPIC_BASE, SIGNAL_SETTINGS, TOPIC_BASE

_LOGGER = logging.getLogger(__name__)


def _mqtt_ready(hass: HomeAssistant) -> bool:
    return "mqtt" in hass.config.components


def bt_proxy_name(hass: HomeAssistant, panel_id: str) -> str:
    """The Bluetooth proxy's name: set under Admin or on the device, else "<panel> Bluetooth"."""
    name = hass.data[DOMAIN][DATA_STORE].panel(panel_id).get("btName")
    if name:
        return name
    entry = hass.config_entries.async_entry_for_domain_unique_id(ENTRY_DOMAIN, panel_id)
    return f"{entry.title if entry else panel_id} Bluetooth"


def effective_settings(hass: HomeAssistant, panel_id: str) -> dict[str, Any]:
    """What the agent needs: orientation, brightness, screensaver timing."""
    store = hass.data[DOMAIN][DATA_STORE]
    panel = store.panel(panel_id)
    house = store.data["house"]
    return {
        "bt_name": bt_proxy_name(hass, panel_id),
        "orient": panel["orient"],
        "bri": panel["bri"],
        "room": panel["room"],
        "screensaver": house["ss"],
    }


async def async_publish_settings(hass: HomeAssistant, panel_id: str) -> None:
    if not _mqtt_ready(hass):
        return
    from homeassistant.components import mqtt  # noqa: PLC0415

    payload = json.dumps(effective_settings(hass, panel_id))
    # Both bases: an agent from before the rename listens on the old one until it has updated.
    for base in (TOPIC_BASE, OLD_TOPIC_BASE):
        await mqtt.async_publish(hass, f"{base}/{panel_id}/settings", payload, qos=1, retain=True)


async def async_send_command(hass: HomeAssistant, panel_id: str, command: str, **extra: Any) -> None:
    if not _mqtt_ready(hass):
        _LOGGER.warning("MQTT is not set up, cannot send %s to panel %s", command, panel_id)
        return
    from homeassistant.components import mqtt  # noqa: PLC0415

    payload = json.dumps({"cmd": command, **extra})
    for base in (TOPIC_BASE, OLD_TOPIC_BASE):
        await mqtt.async_publish(hass, f"{base}/{panel_id}/command", payload, qos=1, retain=False)


@callback
def async_start(hass: HomeAssistant) -> None:
    """Republish a panel's settings whenever they change."""

    @callback
    def changed(panel_id: str | None = None) -> None:
        ids = [panel_id] if panel_id else list(hass.data[DOMAIN][DATA_STORE].data["panels"])
        for pid in ids:
            hass.async_create_task(async_publish_settings(hass, pid))

    hass.data[DOMAIN]["unsub_agent"] = async_dispatcher_connect(hass, SIGNAL_SETTINGS, changed)
