"""Restart, shut down and reload a panel."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .agent_link import async_send_command
from .entity import PanelEntity
from .tv_entities import TvPower, TvRestore
from .tv_flow import is_tv


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    if is_tv(entry.data):
        add([TvPower(entry, True), TvPower(entry, False), TvRestore(entry)])
        return
    add([PanelButton(entry, "restart"), PanelButton(entry, "shutdown"), PanelButton(entry, "reload")])


class PanelButton(PanelEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: ConfigEntry, command: str) -> None:
        super().__init__(entry, command)
        self.command = command
        if command == "restart":
            self._attr_device_class = ButtonDeviceClass.RESTART

    async def async_press(self) -> None:
        await async_send_command(self.hass, self.panel_id, self.command)
