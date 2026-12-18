"""Panel sensors: CPU temperature, start time, IP address, Thread border router."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import PanelEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([CpuTemp(entry), Booted(entry), IpAddress(entry), ThreadBorderRouter(entry)])


class CpuTemp(PanelEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "cpu_temperature")

    @property
    def native_value(self) -> float | None:
        return self.device.state.get("cpu_temp")


class Booted(PanelEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "booted")

    @property
    def native_value(self) -> datetime | None:
        value: Any = self.device.state.get("booted")
        return dt_util.parse_datetime(value) if isinstance(value, str) else None


class IpAddress(PanelEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "ip_address")

    @property
    def native_value(self) -> str | None:
        return self.device.state.get("ip")


class ThreadBorderRouter(PanelEntity, SensorEntity):
    """The panel's Thread border router: running, or why not."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["running", "starting", "no_radio", "no_firmware"]
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "thread")

    @property
    def available(self) -> bool:
        # Unavailable on a panel installed without it.
        return super().available and self.device.state.get("thread") in self._attr_options

    @property
    def native_value(self) -> str | None:
        return self.device.state.get("thread")
