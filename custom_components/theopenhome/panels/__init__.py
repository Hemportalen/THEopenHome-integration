"""The wall panels (THEhomePanel) and THEtv, part of THEopenHome.

Serves the panel UI, keeps the panels' settings, resolves the house (rooms
and devices) for the UI, and installs new panels over the network.

Each panel and each THEtv is one THEopenHome config entry (kind "panel" or
"tv"); THEopenHome's __init__ calls in here for those. The shared parts (UI,
settings, websocket commands) are set up once, with the first of them.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send

from . import agent_link, house_code, http, migrate, plates, tv_scan, tvs, websocket
from .tv_entities import TV_PLATFORMS
from .tv_flow import CONF_PORT, CONF_ROOM, CONF_TOKEN_ID, CONF_TV_ID, TV_PORT, is_tv
from .tvs import DATA_TVS
from .const import SIGNAL_SETTINGS
from .const import (
    CONF_HOST,
    CONF_MAC,
    CONF_PANEL_ID,
    DATA_HOUSE,
    DATA_SETUP_DONE,
    DATA_STORE,
    DOMAIN,
    MANUFACTURER,
    MODEL,
    PLATFORMS,
    URL_BASE,
)
from .device import PanelDevice
from .model import HouseModel
from .store import PanelStore

_LOGGER = logging.getLogger(__name__)

async def _async_setup_shared(hass: HomeAssistant) -> None:
    data = hass.data.setdefault(DOMAIN, {})
    if data.get(DATA_SETUP_DONE):
        return
    store = PanelStore(hass)
    await store.async_load()
    house = HouseModel(hass)
    house.async_start()
    data[DATA_STORE] = store
    data[DATA_HOUSE] = house
    websocket.async_register(hass)
    house_code.register(hass)
    await http.async_register(hass)
    agent_link.async_start(hass)
    plates.async_start(hass)
    await tvs.async_start(hass).async_load()
    await tv_scan.async_get(hass)
    data[DATA_SETUP_DONE] = True
    _LOGGER.info("THEopenHome panel UI at %s/", URL_BASE)


async def async_setup_panel_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if migrate.OLD_DOMAIN in hass.config.components:
        # THEhomeDisplay serves the panels until Home Assistant restarts (see migrate.py).
        raise ConfigEntryNotReady("Restart Home Assistant to finish moving the panels into THEopenHome")
    await migrate.async_take_over(hass, entry)
    await _async_setup_shared(hass)
    if is_tv(entry.data):
        return await _async_setup_tv(hass, entry)
    panel_id: str = entry.data[CONF_PANEL_ID]
    store: PanelStore = hass.data[DOMAIN][DATA_STORE]
    store.ensure_panel(panel_id, entry.title)

    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, panel_id)},
        manufacturer=MANUFACTURER,
        model=MODEL,
        name=entry.title,
        connections={(dr.CONNECTION_NETWORK_MAC, entry.data[CONF_MAC])} if entry.data.get(CONF_MAC) else set(),
        suggested_area=None,
    )
    device = PanelDevice(hass, panel_id)
    entry.runtime_data = device
    await device.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await agent_link.async_publish_settings(hass, panel_id)
    return True


async def _async_setup_tv(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """A Nova TV: its device (in the room chosen when it was added) and its power buttons."""
    tv_id = entry.data[CONF_TV_ID]
    devices = dr.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"tv-{tv_id}")},
        manufacturer=MANUFACTURER,
        model="THEtv (Nova)",
        name=entry.title,
        configuration_url=f"http://{entry.data[CONF_HOST]}:{entry.data.get(CONF_PORT, TV_PORT)}/remote",
    )
    if entry.data.get(CONF_ROOM) and not device.area_id:
        devices.async_update_device(device.id, area_id=entry.data[CONF_ROOM])
    hass.data[DOMAIN][DATA_TVS].tvs.setdefault(tv_id, {}).setdefault("name", entry.title)
    await hass.config_entries.async_forward_entry_setups(entry, TV_PLATFORMS)
    # The panels' list of TVs (Admin › Enheter).
    async_dispatcher_send(hass, SIGNAL_SETTINGS, None)
    return True


async def async_unload_panel_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if is_tv(entry.data):
        return await hass.config_entries.async_unload_platforms(entry, TV_PLATFORMS)
    # The UI, settings and websocket commands stay until Home Assistant stops:
    # websocket commands and views cannot be unregistered.
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        entry.runtime_data.async_stop()
    return ok


async def async_remove_panel_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget the panel's settings when the user deletes it (a TV: its login and power code too)."""
    if is_tv(entry.data):
        if token := hass.auth.async_get_refresh_token(entry.data.get(CONF_TOKEN_ID) or ""):
            hass.auth.async_remove_refresh_token(token)
        if tvs_ := hass.data.get(DOMAIN, {}).get(DATA_TVS):
            tvs_.forget(entry.data[CONF_TV_ID])
        async_dispatcher_send(hass, SIGNAL_SETTINGS, None)
        return
    if store := hass.data.get(DOMAIN, {}).get(DATA_STORE):
        store.remove_panel(entry.data[CONF_PANEL_ID])
