"""The house as the panels see it, resolved from Home Assistant's registries.

Home Assistant is the source of truth. Rooms are areas; what is in a room is
found from each entity's area (its own, or its device's), its domain and its
device class. House-wide things are found by domain, device class, label or
the THEsmartHome packages' own entities. Nothing is named in configuration.

The result is a plain dict sent to the panel UI, which then subscribes to the
entities it lists. A role with no entity is left out, and the UI hides what
it does not get.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from homeassistant.core import HomeAssistant, split_entity_id
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr

# THEsmartHome package entities, by (domain, platform, unique_id). See
# Home Assistant/config/packages/thesmarthome/ in the THEsmartHome repository.
PACKAGE_ENTITIES: dict[str, tuple[str, str, str]] = {
    "outdoor_temperature": ("sensor", "template", "thesmarthome_outdoor_temperature"),
    "electricity_price": ("sensor", "template", "thesmarthome_electricity_price"),
    "electricity_cost_month": ("sensor", "template", "thesmarthome_electricity_cost_month"),
    "electricity_cheap": ("binary_sensor", "template", "thesmarthome_electricity_cheap"),
    "grid_power": ("sensor", "template", "thesmarthome_grid_power"),
    "grid_import_energy": ("sensor", "template", "thesmarthome_grid_import_energy"),
    "solar_power": ("sensor", "template", "thesmarthome_solar_power"),
    "battery_level": ("sensor", "template", "thesmarthome_battery_level"),
    "battery_power": ("sensor", "template", "thesmarthome_battery_power"),
    "power_by_room": ("sensor", "template", "thesmarthome_power_by_room"),
    # From the THEsmartHome integration: the house AI's suggestion, made on the Mac Studio.
    "assistant_suggestion": ("sensor", "thesmarthome", "thesmarthome_assistant_suggestion"),
    "doors_open": ("sensor", "template", "thesmarthome_doors_open"),
    "doors_unlocked": ("sensor", "template", "thesmarthome_doors_unlocked"),
    "garage_or_gate_open": ("binary_sensor", "template", "thesmarthome_garage_or_gate_open"),
    "pool_water_temperature": ("sensor", "template", "thesmarthome_pool_water_temperature"),
    "pool_quality": ("sensor", "template", "thesmarthome_pool_quality"),
    "pool_pump_running": ("binary_sensor", "template", "thesmarthome_pool_pump_running"),
    "lighting_phase": ("sensor", "template", "thesmarthome_lighting_phase"),
    "follow_me": ("sensor", "template", "thesmarthome_follow_me"),
    "panel_settings": ("sensor", "template", "thesmarthome_panel_settings"),
    "robot_problem": ("binary_sensor", "template", "thesmarthome_robot_problem"),
}

# Helpers and scripts from the packages, by entity ID (they have no unique ID).
PACKAGE_IDS: dict[str, str] = {
    "house_mode": "input_select.thesmarthome_house_mode",
    "scene_script": "script.thesmarthome_lighting_scene",
    "all_off_script": "script.thesmarthome_lighting_all_off",
    "follow_me_toggle": "script.thesmarthome_follow_me_toggle",
    "ventilation_mode": "input_select.thesmarthome_ventilation_mode",
    "pool_target": "input_number.thesmarthome_pool_target",
    "open_gate_script": "script.thesmarthome_security_open_gate",
    "assistant_ask": "script.thesmarthome_assistant_ask",
}

LABEL_ROLES = {
    "garden_lights": "thesmarthome_garden",
    "pool_light": "thesmarthome_pool_light",
    "pool_pump": "thesmarthome_pool_pump",
    "pool_heater": "thesmarthome_pool_heater",
    "ventilation": "thesmarthome_ventilation",
}

PRESENCE_CLASSES = {"occupancy", "presence", "motion"}

# The Ecowitt weather station's own sensors, by the end of their unique ID
# ("<station>-<key>"). They are the outdoor values the panels show.
ECOWITT_ROLES = {
    "ecowitt_temperature": ("tempf", "tempc"),
    "ecowitt_humidity": ("humidity",),
    "ecowitt_wind": ("windspeedmph", "windspeedkmh"),
    "ecowitt_gust": ("windgustmph", "windgustkmh"),
    "ecowitt_rain_today": ("dailyrainin", "dailyrainmm"),
    "ecowitt_rain_rate": ("rainratein", "rainratemm"),
    "ecowitt_solar": ("solarradiation",),
    "ecowitt_uv": ("uv",),
}

# The weather station that THEsmartHome added (any brand): it labels the sensors.
# The labels win over Ecowitt's own keys. A sensor can also be labelled by hand.
STATION_LABELS = {
    "ecowitt_temperature": "thesmarthome_station_temperature",
    "ecowitt_humidity": "thesmarthome_station_humidity",
    "ecowitt_wind": "thesmarthome_station_wind",
    "ecowitt_gust": "thesmarthome_station_gust",
    "ecowitt_rain_today": "thesmarthome_station_rain_today",
    "ecowitt_rain_rate": "thesmarthome_station_rain_rate",
    "ecowitt_solar": "thesmarthome_station_solar",
    "ecowitt_uv": "thesmarthome_station_uv",
}

# Labels the energy package uses for the meter, solar and battery. Their energy
# sensors are not a room's own use.
ENERGY_LABELS = {"thesmarthome_grid_import", "thesmarthome_grid_export", "thesmarthome_solar", "thesmarthome_battery"}


def _area_of(entry: er.RegistryEntry, devices: dr.DeviceRegistry) -> str | None:
    if entry.area_id:
        return entry.area_id
    if entry.device_id and (device := devices.async_get(entry.device_id)):
        return device.area_id
    return None


def _device_class(hass: HomeAssistant, entry: er.RegistryEntry) -> str | None:
    if entry.device_class or entry.original_device_class:
        return entry.device_class or entry.original_device_class
    state = hass.states.get(entry.entity_id)
    return state.attributes.get("device_class") if state else None


def build_house(hass: HomeAssistant) -> dict[str, Any]:
    """Resolve rooms and house-wide roles to entity IDs."""
    areas = ar.async_get(hass)
    floors = fr.async_get(hass)
    devices = dr.async_get(hass)
    entities = er.async_get(hass)

    rooms: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    house: dict[str, list[str]] = defaultdict(list)
    # What the UI shows for cameras and doors: a name, and the camera that goes with
    # a doorbell, a detection or a door (same device, else same room).
    names: dict[str, str] = {}
    device_of: dict[str, str | None] = {}
    area_of: dict[str, str | None] = {}
    camera_devices: set[str] = set()

    # The robot vacuum's own entities (Dreame: suction, mop wetness, dock, map ...), by
    # their translation key, settings and diagnostics included. Its map camera is not a
    # security camera.
    vacuum_devices = {
        e.device_id for e in entities.entities.values()
        if e.device_id and not e.disabled_by and split_entity_id(e.entity_id)[0] == "vacuum"
    }
    vacuum_parts = _vacuum_parts(entities, vacuum_devices)

    for entry in entities.entities.values():
        if entry.disabled_by or entry.hidden_by or entry.entity_category:
            continue
        domain = split_entity_id(entry.entity_id)[0]
        dc = _device_class(hass, entry)
        area = _area_of(entry, devices)
        room = rooms[area] if area else None
        labels = entry.labels

        for role, label in LABEL_ROLES.items():
            if label in labels:
                house[role].append(entry.entity_id)
        if domain == "sensor":
            for role, label in STATION_LABELS.items():
                if label in labels:
                    house[role].insert(0, entry.entity_id)
        if entry.platform == "ecowitt" and domain == "sensor" and entry.unique_id:
            key = entry.unique_id.rsplit("-", 1)[-1]
            for role, keys in ECOWITT_ROLES.items():
                if key in keys:
                    house[role].append(entry.entity_id)

        if domain == "light" and room is not None and "thesmarthome_garden" not in labels:
            room["lights"].append(entry.entity_id)
        elif domain == "climate":
            (room if room is not None else house)["climate"].append(entry.entity_id)
        elif domain == "media_player" and room is not None and entry.platform != "unifiprotect":
            # A camera's or doorbell's own speaker is not the room's speaker.
            room["speakers"].append(entry.entity_id)
        elif domain == "binary_sensor" and dc in PRESENCE_CLASSES and room is not None:
            room["presence"].append(entry.entity_id)
        elif domain == "sensor" and dc in ("temperature", "humidity", "illuminance") and room is not None:
            room[dc].append(entry.entity_id)
        elif domain == "alarm_control_panel":
            # Prefer Alarmo when there are several.
            if entry.platform == "alarmo":
                house["alarm"].insert(0, entry.entity_id)
            else:
                house["alarm"].append(entry.entity_id)
        elif domain == "lock":
            house["locks"].append(entry.entity_id)
        elif domain == "cover" and dc in ("gate", "garage", "shutter", "blind", "door"):
            house[{"gate": "gate", "garage": "garage", "door": "sliding_doors"}.get(dc, "shutters")].append(entry.entity_id)
        elif domain == "binary_sensor" and dc == "door":
            house["doors"].append(entry.entity_id)
        elif domain == "camera" and entry.device_id in vacuum_devices:
            continue
        elif domain == "camera":
            # One camera per device: UniFi Protect makes one per stream quality, and a
            # doorbell also has a package camera.
            if entry.device_id and entry.device_id in camera_devices:
                continue
            if entry.device_id:
                camera_devices.add(entry.device_id)
            house["cameras"].append(entry.entity_id)
        elif domain == "vacuum":
            # The vacuum whose parts the panel shows comes first.
            if entry.entity_id == vacuum_parts.get("vacuum"):
                house["vacuum"].insert(0, entry.entity_id)
            else:
                house["vacuum"].append(entry.entity_id)
        elif domain == "lawn_mower":
            house["mower"].append(entry.entity_id)
        elif domain == "weather":
            house["weather"].append(entry.entity_id)
        elif domain == "event" and dc == "doorbell":
            house["doorbell"].append(entry.entity_id)
        elif domain == "event" and entry.platform == "unifiprotect" and entry.translation_key == "vehicle":
            # Fires once per vehicle, with license_plate when the plate was read.
            house["plate_events"].append(entry.entity_id)
        elif domain == "event" and entry.platform == "unifiprotect" and entry.translation_key == "smart_detection":
            house["detections"].append(entry.entity_id)
        elif domain == "button" and entry.platform == "unifi_access" and entry.translation_key == "unlock":
            house["access_unlock"].append(entry.entity_id)
        elif domain == "image" and entry.platform == "unifi_access":
            house["door_images"].append(entry.entity_id)
        elif domain == "siren":
            house["sirens"].append(entry.entity_id)
        elif (
            domain == "sensor"
            and dc == "energy"
            and room is not None
            and not labels & ENERGY_LABELS
            and (hass.states.get(entry.entity_id) is None
                 or hass.states.get(entry.entity_id).attributes.get("state_class") in ("total", "total_increasing"))
        ):
            room["energy"].append(entry.entity_id)
        else:
            continue
        device_of[entry.entity_id] = entry.device_id
        area_of[entry.entity_id] = area
        if domain in ("camera", "event", "button", "image") or (domain == "binary_sensor" and dc == "door"):
            names[entry.entity_id] = _display_name(hass, entry, devices, areas)

    for role, (domain, platform, unique_id) in PACKAGE_ENTITIES.items():
        if entity_id := entities.async_get_entity_id(domain, platform, unique_id):
            house[role] = [entity_id]
    for role, entity_id in PACKAGE_IDS.items():
        if hass.states.get(entity_id) is not None:
            house[role] = [entity_id]

    # The camera for each doorbell, detection, door and door picture.
    cameras = house.get("cameras", [])
    camera_of: dict[str, str] = {}
    for role in ("doorbell", "detections", "plate_events", "access_unlock", "door_images", "doors"):
        for entity_id in house.get(role, []):
            dev, area = device_of.get(entity_id), area_of.get(entity_id)
            match = next((c for c in cameras if dev and device_of.get(c) == dev), None) or next(
                (c for c in cameras if area and area_of.get(c) == area), None
            )
            if match:
                camera_of[entity_id] = match
                # Without a device of its own, it is named after its camera.
                if not dev:
                    names[entity_id] = names.get(match, names.get(entity_id, entity_id))

    room_list = []
    for area in sorted(areas.async_list_areas(), key=lambda a: a.name.casefold()):
        floor = floors.async_get_floor(area.floor_id) if area.floor_id else None
        room_list.append(
            {
                "id": area.id,
                "name": area.name,
                "icon": area.icon,
                "floor": floor.name if floor else None,
                "wet": "thesmarthome_wet_room" in area.labels,
                **{k: v for k, v in rooms.get(area.id, {}).items()},
            }
        )

    return {
        "rooms": room_list, "house": dict(house), "names": names, "camera_of": camera_of,
        "vacuum_parts": vacuum_parts,
    }


def _vacuum_parts(entities: er.EntityRegistry, vacuum_devices: set[str]) -> dict[str, str]:
    """The entities of one robot vacuum's device, as "<domain>.<translation key>" -> entity ID.

    A Dreame (dreame_vacuum) comes first: the panel's vacuum card is made for the Dreame
    X40 Master and its dock. Another brand gets whatever keys its integration uses.
    """
    vacuums = sorted(
        (e for e in entities.entities.values()
         if e.device_id in vacuum_devices and not e.disabled_by and split_entity_id(e.entity_id)[0] == "vacuum"),
        key=lambda e: (e.platform != "dreame_vacuum", e.entity_id),
    )
    if not vacuums:
        return {}
    first = vacuums[0]
    parts = {"vacuum": first.entity_id, "platform": first.platform}
    for entry in er.async_entries_for_device(entities, first.device_id):
        if entry.disabled_by or entry.entity_id == first.entity_id:
            continue
        domain = split_entity_id(entry.entity_id)[0]
        key = entry.translation_key or entry.entity_id.split(".", 1)[1]
        parts.setdefault(f"{domain}.{key}", entry.entity_id)
    return parts


def _display_name(hass: HomeAssistant, entry: er.RegistryEntry, devices: dr.DeviceRegistry, areas: ar.AreaRegistry) -> str:
    """A short name: the device's own name ("Infart"), else the entity's."""
    if entry.device_id and (device := devices.async_get(entry.device_id)):
        if name := device.name_by_user or device.name:
            return name
    if entry.name or entry.original_name:
        return str(entry.name or entry.original_name)
    state = hass.states.get(entry.entity_id)
    return str(state.attributes.get("friendly_name")) if state else entry.entity_id


def entity_ids(model: dict[str, Any]) -> set[str]:
    """Every entity the model refers to (what a panel needs to subscribe to)."""
    out: set[str] = set()
    for room in model["rooms"]:
        for value in room.values():
            if isinstance(value, list):
                out.update(value)
    for value in model["house"].values():
        out.update(value)
    out.update(model.get("camera_of", {}).values())
    return out
