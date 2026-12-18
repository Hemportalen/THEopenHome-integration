"""Base class for a panel's entities."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import CONF_PANEL_ID, DATA_STORE, DOMAIN, SIGNAL_SETTINGS
from .device import PanelDevice
from .store import PanelStore


class PanelEntity(Entity):
    """An entity on a panel's device. Needs the agent online unless `local` is set."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    local = False  # True: works without the agent (settings kept in Home Assistant)

    def __init__(self, entry: ConfigEntry, key: str) -> None:
        self.entry = entry
        self.panel_id: str = entry.data[CONF_PANEL_ID]
        self._attr_unique_id = f"{self.panel_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, self.panel_id)})

    @property
    def device(self) -> PanelDevice:
        return self.entry.runtime_data

    @property
    def store(self) -> PanelStore:
        return self.hass.data[DOMAIN][DATA_STORE]

    @property
    def available(self) -> bool:
        return self.local or self.device.online

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.device.add_listener(self._changed))
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_SETTINGS, self._settings_changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()

    @callback
    def _settings_changed(self, panel_id: str | None = None) -> None:
        if panel_id in (None, self.panel_id):
            self.async_write_ha_state()
