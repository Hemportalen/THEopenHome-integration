"""A THEtv TV's entities under Devices & services: is it on, and turn it on or off."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import CONF_HOST, DOMAIN
from .tv_flow import CONF_TV_ID
from .tvs import DATA_TVS, SIGNAL_TV, TvManager

TV_PLATFORMS = ["binary_sensor", "button"]


class TvEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, key: str) -> None:
        self.tv_id: str = entry.data[CONF_TV_ID]
        self._attr_unique_id = f"tv-{self.tv_id}_{key}"
        self._attr_translation_key = f"tv_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"tv-{self.tv_id}")})

    @property
    def tvs(self) -> TvManager:
        return self.hass.data[DOMAIN][DATA_TVS]

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_TV, self._changed))

    @callback
    def _changed(self, tv_id: str | None = None) -> None:
        if tv_id in (None, self.tv_id):
            self.async_write_ha_state()


class TvScreen(TvEntity, BinarySensorEntity):
    """On while THEtv is connected and the TV's screen is on."""

    _attr_device_class = BinarySensorDeviceClass.POWER

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "screen")

    @property
    def is_on(self) -> bool:
        return bool(self.tvs.online.get(self.tv_id, {}).get("screen"))


class TvPower(TvEntity, ButtonEntity):
    """Turn the TV on or off (IR or over the network, as paired)."""

    def __init__(self, entry: ConfigEntry, on: bool) -> None:
        super().__init__(entry, "power_on" if on else "power_off")
        self.on = on

    @property
    def available(self) -> bool:
        return bool(self.tvs.tvs.get(self.tv_id, {}).get("code"))

    async def async_press(self) -> None:
        await self.tvs.power(self.tv_id, on=self.on)


class TvRestore(TvEntity, ButtonEntity):
    """Restore the TV: as it was before THEtv (from the backup taken when THEtv was installed),
    THEtv uninstalled, and this TV removed from Home Assistant."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "restore_home")
        self.entry_id = entry.entry_id
        self.host: str = entry.data[CONF_HOST]

    async def async_press(self) -> None:
        from . import thetv_install  # noqa: PLC0415

        entry = self.hass.config_entries.async_get_entry(self.entry_id)
        if entry is None:
            return
        try:
            await async_restore_tv(self.hass, entry)
        except thetv_install.TvInstallError as err:
            raise HomeAssistantError(f"Could not reach the TV over ADB ({err.key}). Is USB debugging on?") from err


async def async_restore_tv(hass: Any, entry: ConfigEntry) -> None:
    """The TV back as it was before THEtv (from the backup taken when THEtv was installed), THEtv
    uninstalled, and the TV removed from Home Assistant (its device and its login). Raises
    TvInstallError when the TV cannot be reached over ADB. Also used by the panels (tv/restore)."""
    from . import thetv_install  # noqa: PLC0415

    # The TV's address now (it is updated when the TV comes back with a new one).
    await thetv_install.get(hass).restore(entry.data[CONF_HOST])
    hass.async_create_task(hass.config_entries.async_remove(entry.entry_id))
