"""The name of the panel's Bluetooth proxy, as Home Assistant shows its ESPHome device."""

from __future__ import annotations

from homeassistant.components.text import TextEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .agent_link import bt_proxy_name
from .entity import PanelEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([BluetoothProxyName(entry)])


class BluetoothProxyName(PanelEntity, TextEntity):
    """Stored with the panel's settings; the agent gives it to the proxy."""

    _attr_native_max = 40
    _attr_entity_category = EntityCategory.CONFIG
    local = True

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "bt_proxy_name")

    @property
    def native_value(self) -> str:
        return bt_proxy_name(self.hass, self.panel_id)

    async def async_set_value(self, value: str) -> None:
        self.store.update_panel(self.panel_id, {"btName": value.strip()})
