from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.helpers.device_registry import DeviceInfo


class KitchenPresence(BinarySensorEntity):
    """Nobody is in the kitchen."""

    _attr_name = "Kök närvaro"
    _attr_unique_id = "virtual_house_kok_narvaro"
    _attr_device_class = BinarySensorDeviceClass.OCCUPANCY
    _attr_is_on = False
    _attr_device_info = DeviceInfo(identifiers={("virtual_house", "kok_narvaro")}, name="Kök närvaro", suggested_area="Kök")


async def async_setup_platform(hass, config, add, discovery_info=None):
    add([KitchenPresence()])
