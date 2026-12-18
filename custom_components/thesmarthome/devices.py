"""THEsmartHome devices: one config entry per device, found on the network in groups.

Every THEsmartHome device (THEwallSwitch, Satellite1, Everything Presence Pro) is its own
config entry next to the house entry, so it gets its own row under
Settings > Devices & services > THEsmartHome, with Reconfigure, just like the
wall panels and the TVs.

Devices are found by zeroconf. Instead of one discovered card per device,
every device of a type joins one card ("THEwallSwitch found"), and the user
picks the room and name for each in that one flow.
"""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, format_mac

from .const import CONF_HOST, CONF_KIND, CONF_MAC, CONF_NAME, CONF_PORT, DOMAIN, KIND_HOUSE

_LOGGER = logging.getLogger(__name__)

DATA_PENDING = "pending"

ESPHOME_DOMAIN = "esphome"
ESPHOME_PORT = 6053


@dataclass(frozen=True)
class DeviceType:
    """A kind of device that THEsmartHome adds."""

    kind: str
    label: str
    # ESPHome project names (lowercase, fnmatch patterns), as sent in the mDNS TXT record.
    projects: tuple[str, ...]
    manufacturer: str
    models: tuple[str, ...]
    # What firmware built before a rename still reports as the manufacturer.
    old_manufacturers: tuple[str, ...] = ()

    def made_by(self, manufacturer: str | None) -> bool:
        """ESPHome takes the manufacturer from the project name, with or without spaces."""
        return _plain(manufacturer) in {_plain(m) for m in (self.manufacturer, *self.old_manufacturers)}


DEVICE_TYPES: dict[str, DeviceType] = {
    "wallswitch": DeviceType(
        kind="wallswitch",
        label="THEwallSwitch",
        # Firmware built before the rename to THEsmartHome still says THEopenHome.
        projects=(
            "thesmarthome.thewallswitch",
            "thesmarthome.wall switch",
            "theopenhome.thewallswitch",
            "theopenhome.wall switch",
        ),
        manufacturer="THEsmartHome",
        models=("THEwallSwitch", "Wall Switch"),
        old_manufacturers=("THEopenHome",),
    ),
    "satellite1": DeviceType(
        kind="satellite1",
        label="Satellite1",
        projects=("futureproofhomes.satellite1",),
        manufacturer="FutureProofHomes",
        models=("Satellite1",),
    ),
    "presence_pro": DeviceType(
        kind="presence_pro",
        label="Everything Presence Pro",
        projects=(
            "everythingsmarttechnology.everything presence pro",
            "everything smart technology.everything presence pro",
        ),
        manufacturer="EverythingSmartTechnology",
        models=("Everything Presence Pro",),
    ),
}


def device_type_for_project(project: str) -> DeviceType | None:
    """The device type whose ESPHome project name matches, if any."""
    project = project.lower()
    for dtype in DEVICE_TYPES.values():
        if any(fnmatch.fnmatch(project, pattern) for pattern in dtype.projects):
            return dtype
    return None


def entry_kind(entry: ConfigEntry) -> str:
    """house, wallswitch, ... Entries made before devices had a kind are the house."""
    return entry.data.get(CONF_KIND, KIND_HOUSE)


@callback
def house_entry(hass: HomeAssistant) -> ConfigEntry | None:
    for entry in hass.config_entries.async_entries(DOMAIN, include_ignore=False):
        if entry_kind(entry) == KIND_HOUSE:
            return entry
    return None


@callback
def device_entries(hass: HomeAssistant, kind: str) -> list[ConfigEntry]:
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN, include_ignore=False, include_disabled=False)
        if entry_kind(entry) == kind
    ]


# -- Found, not added yet --------------------------------------------------------


@callback
def pending(hass: HomeAssistant, kind: str) -> dict[str, dict[str, Any]]:
    """Devices of this kind found on the network and not added yet: {mac: info}."""
    store = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_PENDING, {})
    found: dict[str, dict[str, Any]] = store.setdefault(kind, {})
    added = {entry.unique_id for entry in hass.config_entries.async_entries(DOMAIN)}
    for mac in [m for m in found if m in added]:
        found.pop(mac)
    return found


@callback
def remember(hass: HomeAssistant, kind: str, info: dict[str, Any]) -> None:
    pending(hass, kind)[info[CONF_MAC]] = info


@callback
def forget(hass: HomeAssistant, kind: str, mac: str) -> None:
    pending(hass, kind).pop(mac, None)


def mac_from_txt(value: str | None) -> str | None:
    """ESPHome sends its MAC as 12 hex digits; Home Assistant stores aa:bb:cc:dd:ee:ff."""
    if not value:
        return None
    raw = value.replace(":", "").replace("-", "").lower()
    if len(raw) != 12:
        return None
    return format_mac(":".join(raw[i : i + 2] for i in range(0, 12, 2)))


def _plain(text: str | None) -> str:
    """ESPHome takes the manufacturer from the project name, with or without spaces."""
    return (text or "").replace(" ", "").lower()


@callback
def registry_devices(hass: HomeAssistant, dtype: DeviceType) -> dict[str, dr.DeviceEntry]:
    """Devices of this type already in Home Assistant (added through ESPHome): {mac: device}."""
    found: dict[str, dr.DeviceEntry] = {}
    for device in dr.async_get(hass).devices.values():
        if not dtype.made_by(device.manufacturer) or device.model not in dtype.models:
            continue
        for conn_type, value in device.connections:
            if conn_type == CONNECTION_NETWORK_MAC:
                found[format_mac(value)] = device
    return found


@callback
def device_for_mac(hass: HomeAssistant, mac: str) -> dr.DeviceEntry | None:
    return dr.async_get(hass).async_get_device(connections={(CONNECTION_NETWORK_MAC, mac)})


# -- Setting up a device entry ------------------------------------------------


@callback
def async_link_device(hass: HomeAssistant, entry: ConfigEntry) -> dr.DeviceEntry:
    """Show the device under this entry too. ESPHome keeps talking to it."""
    dev_reg = dr.async_get(hass)
    return dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        connections={(CONNECTION_NETWORK_MAC, entry.data[CONF_MAC])},
    )


@callback
def async_apply_name_and_area(hass: HomeAssistant, mac: str, name: str | None, area: str | None) -> None:
    """Give the device the name and room chosen in the flow."""
    device = device_for_mac(hass, mac)
    if device is None:
        return
    changes: dict[str, Any] = {}
    if name and device.name_by_user != name:
        changes["name_by_user"] = name
    if area and device.area_id != area:
        changes["area_id"] = area
    if changes:
        dr.async_get(hass).async_update_device(device.id, **changes)


async def async_add_to_esphome(hass: HomeAssistant, info: dict[str, Any]) -> bool:
    """Add the device to ESPHome too, so ESPHome's own card for it goes away.

    Best effort: a device that asks for an encryption key keeps ESPHome's card,
    and the user finishes it there.
    """
    mac = info.get(CONF_MAC)
    if mac and device_for_mac(hass, mac) is not None:
        return True
    host = info.get(CONF_HOST)
    if not host:
        return False
    try:
        result = await hass.config_entries.flow.async_init(ESPHOME_DOMAIN, context={"source": "user"})
        if result.get("type") == "form":
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"host": host, "port": info.get(CONF_PORT, ESPHOME_PORT)}
            )
        if result.get("type") == "create_entry":
            return True
        if result.get("flow_id") and result.get("type") == "form":
            hass.config_entries.flow.async_abort(result["flow_id"])
    except Exception:  # noqa: BLE001 - ESPHome may not be loaded, or may refuse
        _LOGGER.debug("Could not add %s to ESPHome", host, exc_info=True)
    return False
