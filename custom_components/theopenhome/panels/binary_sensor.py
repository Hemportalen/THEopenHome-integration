"""Panel connectivity: is the agent online."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import PanelEntity
from .tv_entities import TvScreen
from .tv_flow import is_tv


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    if is_tv(entry.data):
        add([TvScreen(entry)])
        return
    add([Online(entry)])


class Online(PanelEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    local = True

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "online")

    @property
    def is_on(self) -> bool:
        return self.device.online
