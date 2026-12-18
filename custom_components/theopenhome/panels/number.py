"""Screen brightness. Stored with the panel's settings, applied by the agent."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import PanelEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([Brightness(entry)])


class Brightness(PanelEntity, NumberEntity):
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 5
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER
    local = True

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "brightness")

    @property
    def native_value(self) -> float:
        return self.store.panel(self.panel_id)["bri"]

    async def async_set_native_value(self, value: float) -> None:
        self.store.update_panel(self.panel_id, {"bri": int(value)})
