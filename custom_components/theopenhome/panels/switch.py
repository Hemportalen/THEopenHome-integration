"""Screen on or off (backlight), and the panel's Bluetooth proxy."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .agent_link import async_send_command
from .entity import PanelEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([Screen(entry), BluetoothProxy(entry)])


class Screen(PanelEntity, SwitchEntity):
    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "screen")

    @property
    def is_on(self) -> bool | None:
        return self.device.state.get("screen")

    async def async_turn_on(self, **kwargs: Any) -> None:
        await async_send_command(self.hass, self.panel_id, "screen_on")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await async_send_command(self.hass, self.panel_id, "screen_off")


class BluetoothProxy(PanelEntity, SwitchEntity):
    """The panel's Bluetooth proxy (btproxy). Home Assistant finds it as an ESPHome device."""

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "bt_proxy")

    @property
    def available(self) -> bool:
        # Unavailable on a panel installed without it.
        return super().available and self.device.state.get("bt_proxy") is not None

    @property
    def is_on(self) -> bool | None:
        return self.device.state.get("bt_proxy")

    async def async_turn_on(self, **kwargs: Any) -> None:
        await async_send_command(self.hass, self.panel_id, "bt_proxy_on")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await async_send_command(self.hass, self.panel_id, "bt_proxy_off")
