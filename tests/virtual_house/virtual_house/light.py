from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.helpers.device_registry import DeviceInfo


class KitchenLight(LightEntity):
    """On since this morning; it is usually off by now."""

    _attr_name = "Kök tak"
    _attr_unique_id = "virtual_house_kok_tak"
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}
    _attr_is_on = True
    _attr_device_info = DeviceInfo(identifiers={("virtual_house", "kok_tak")}, name="Kök tak", suggested_area="Kök")

    async def async_turn_on(self, **kwargs) -> None:
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        self._attr_is_on = False
        self.async_write_ha_state()


async def async_setup_platform(hass, config, add, discovery_info=None):
    add([KitchenLight()])
