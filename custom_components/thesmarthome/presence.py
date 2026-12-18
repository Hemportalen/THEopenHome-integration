"""Everything Presence Pro (Everything Smart Technology): who is in the room, and where.

ESPHome talks to the sensor and makes its entities. THEsmartHome gives it its own row
(see devices.py), and the wall panels set it up by touch (see panel_api.py): the room
drawn around the sensor, up to four zones and two areas to ignore, how long presence
lasts, the static sensor's range and sensitivity, the LED and the relay. The CO2 module
is read when it is fitted. The temperature and humidity readings are not used.

The zones are the firmware's polygons: text entities with "x:y;x:y;..." in millimetres,
x to the right of the sensor (negative to the left), y straight out from it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .devices import device_for_mac

ZONES = ("zone_1", "zone_2", "zone_3", "zone_4", "exclusion_1", "exclusion_2")
MAX_POINTS = 20  # the firmware reads at most 20 corners
MAX_MM = 20000
TEXT_MAX = 255  # an ESPHome text entity's default max length


@dataclass(frozen=True)
class Finder:
    domain: str
    name: str


def _f(domain: str, name: str) -> Finder:
    return Finder(domain, name.lower())


# Settings the panel changes, by the name the firmware gives each entity.
NUMBERS: dict[str, Finder] = {
    "occupancy_timeout": _f("number", "Occupancy Timeout"),
    "motion_timeout": _f("number", "Motion Timeout"),
    "tracking_timeout": _f("number", "Tracking Presence Timeout"),
    "static_timeout": _f("number", "Static Presence Timeout"),
    "tracking_range": _f("number", "Tracking Detection Range"),
    "angle": _f("number", "Tracking Sensor Angle"),
    "static_min": _f("number", "Static Presence Min Range"),
    "static_max": _f("number", "Static Presence Max Range"),
    "static_trigger_range": _f("number", "Static Presence Trigger Range"),
    "static_on_delay": _f("number", "Static Presence On Delay"),
    "static_sustain": _f("number", "Static Presence Sustain Sensitivity"),
    "static_trigger": _f("number", "Static Presence Trigger Sensitivity"),
    "led_brightness": _f("number", "LED Brightness"),
    **{f"zone_{n}_timeout": _f("number", f"Zone {n} Timeout") for n in range(1, 5)},
}
SWITCHES: dict[str, Finder] = {
    "upside_down": _f("switch", "Upside Down Mounting"),
    "static_enable": _f("switch", "Static Presence Sensor Enable"),
}
SELECTS: dict[str, Finder] = {
    "led_mode": _f("select", "LED Mode"),
    "relay_mode": _f("select", "Relay Trigger Mode"),
    "relay_contact": _f("select", "Relay Contact Mode"),
}
TEXTS: dict[str, Finder] = {
    **{f"zone_{n}": _f("text", f"Polygon Zone {n}") for n in range(1, 5)},
    **{f"exclusion_{n}": _f("text", f"Polygon Exclusion {n}") for n in range(1, 3)},
}
BUTTONS: dict[str, Finder] = {
    "apply_range": _f("button", "Apply Static Range Settings"),
    "apply_sensitivity": _f("button", "Apply Static Sensitivity Settings"),
    "calibrate_co2": _f("button", "Calibrate CO2"),
}
# Shown live on the panel (the panel reads these entities' states itself).
LIVE: dict[str, Finder] = {
    "occupancy": _f("binary_sensor", "Occupancy"),
    "motion": _f("binary_sensor", "Motion"),
    "mmwave": _f("binary_sensor", "mmWave Presence"),
    "static": _f("binary_sensor", "Static Presence"),
    "tracking": _f("binary_sensor", "Tracking Presence"),
    "illuminance": _f("sensor", "Illuminance"),
    "co2": _f("sensor", "CO2"),
    **{f"zone_{n}_presence": _f("binary_sensor", f"Zone {n} Presence") for n in range(1, 5)},
    **{f"target_{n}_{axis}": _f("sensor", f"Target {n} {axis.upper()}") for n in range(1, 4) for axis in ("x", "y")},
    **{f"target_{n}_active": _f("binary_sensor", f"Target {n} Active") for n in range(1, 4)},
}
# Zone 2-4's entities start disabled in the firmware; drawing the zone turns them on.
ZONE_EXTRAS = {n: (f"zone {n} presence", f"zone {n} timeout", f"zone {n} target count") for n in range(2, 5)}
RANGE_SETTINGS = ("static_min", "static_max", "static_trigger_range")
SENSITIVITY_SETTINGS = ("static_sustain", "static_trigger", "static_on_delay")
ALL = {"number": NUMBERS, "switch": SWITCHES, "select": SELECTS, "text": TEXTS, "button": BUTTONS, "live": LIVE}


def find_entities(hass: HomeAssistant, mac: str) -> dict[str, dict[str, str]]:
    """{group: {key: entity_id}} for what this sensor has (disabled entities are left out)."""
    device = device_for_mac(hass, mac)
    found: dict[str, dict[str, str]] = {group: {} for group in ALL}
    if device is None:
        return found
    for entry in er.async_entries_for_device(er.async_get(hass), device.id):
        if entry.disabled_by is not None:
            continue
        name = (entry.original_name or "").lower()
        for group, finders in ALL.items():
            for key, finder in finders.items():
                if key not in found[group] and entry.domain == finder.domain and name == finder.name:
                    found[group][key] = entry.entity_id
    return found


def parse_polygon(text: str | None) -> list[list[int]]:
    """'x:y;x:y' -> [[x, y], ...] (what the firmware reads; the rest is dropped)."""
    points: list[list[int]] = []
    for part in (text or "").split(";"):
        x, sep, y = part.strip().partition(":")
        try:
            points.append([int(float(x)), int(float(y))])
        except ValueError:
            break
        if not sep or len(points) >= MAX_POINTS:
            break
    return points


def clean_polygon(value: Any) -> list[list[int]]:
    """Corners from the panel: at most 20, in range, rounded to whole millimetres. Fewer than
    three is no zone."""
    points: list[list[int]] = []
    for point in list(value or [])[:MAX_POINTS]:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            continue
        x, y = point
        if not all(isinstance(v, (int, float)) for v in (x, y)):
            continue
        points.append([int(max(-MAX_MM, min(MAX_MM, x))), int(max(0, min(MAX_MM, y)))])
    return points if len(points) >= 3 else []


def format_polygon(points: list[list[int]]) -> str:
    """[[x, y], ...] -> 'x:y;x:y', fitted into the text entity (corners dropped from the end
    only if a zone would not fit, which 20 corners in a room never does)."""
    text = ";".join(f"{x}:{y}" for x, y in points)
    while len(text) > TEXT_MAX and points:
        points = points[:-1]
        text = ";".join(f"{x}:{y}" for x, y in points)
    return text


def _number_info(hass: HomeAssistant, entity_id: str) -> dict[str, Any] | None:
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unavailable", "unknown"):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    attrs = state.attributes
    return {
        "value": value, "min": attrs.get("min"), "max": attrs.get("max"), "step": attrs.get("step"),
        "unit": attrs.get("unit_of_measurement"),
    }


def read(hass: HomeAssistant, mac: str) -> dict[str, Any]:
    """What the panel shows: the settings with their ranges, the zones, and which entities to
    watch for the live view."""
    ents = find_entities(hass, mac)
    settings: dict[str, Any] = {}
    for key, entity_id in ents["number"].items():
        if (info := _number_info(hass, entity_id)) is not None:
            settings[key] = info
    for key, entity_id in ents["switch"].items():
        state = hass.states.get(entity_id)
        if state is not None and state.state in ("on", "off"):
            settings[key] = {"value": state.state == "on"}
    for key, entity_id in ents["select"].items():
        state = hass.states.get(entity_id)
        if state is not None and state.state not in ("unavailable", "unknown"):
            settings[key] = {"value": state.state, "options": list(state.attributes.get("options", []))}
    zones: dict[str, list[list[int]]] = {}
    for key in ZONES:
        state = hass.states.get(ents["text"].get(key, ""))
        zones[key] = parse_polygon(state.state if state and state.state not in ("unavailable", "unknown") else "")
    online = any(
        (s := hass.states.get(e)) is not None and s.state != "unavailable" for e in ents["live"].values()
    )
    return {
        "online": online,
        "settings": settings,
        "zones": zones,
        "live": dict(ents["live"]),
        "co2": "co2" in ents["live"] and "calibrate_co2" in ents["button"],
        # Zones the firmware has no entity for (an older firmware without polygons).
        "zones_supported": [key for key in ZONES if key in ents["text"]],
    }


async def async_apply(hass: HomeAssistant, mac: str, settings: dict[str, Any], zones: dict[str, Any]) -> None:
    """Set what differs from the device, and press the static sensor's Apply buttons when its
    range or sensitivity changed (the firmware only sends them to the sensor then)."""
    ents = find_entities(hass, mac)
    changed: set[str] = set()
    for key, value in settings.items():
        if key in ents["number"] and isinstance(value, (int, float)) and not isinstance(value, bool):
            info = _number_info(hass, ents["number"][key])
            if info is None:
                continue
            low, high = info["min"], info["max"]
            value = max(low, value) if isinstance(low, (int, float)) else value
            value = min(high, value) if isinstance(high, (int, float)) else value
            if abs(value - info["value"]) > 1e-9:
                await hass.services.async_call("number", "set_value", {"entity_id": ents["number"][key], "value": value}, blocking=True)
                changed.add(key)
        elif key in ents["switch"] and isinstance(value, bool):
            state = hass.states.get(ents["switch"][key])
            if state is not None and (state.state == "on") != value:
                await hass.services.async_call("switch", "turn_on" if value else "turn_off", {"entity_id": ents["switch"][key]}, blocking=True)
        elif key in ents["select"] and isinstance(value, str):
            state = hass.states.get(ents["select"][key])
            if state is not None and value != state.state and value in state.attributes.get("options", []):
                await hass.services.async_call("select", "select_option", {"entity_id": ents["select"][key], "option": value}, blocking=True)
    for key, points in zones.items():
        if key not in ents["text"]:
            continue
        text = format_polygon(clean_polygon(points))
        state = hass.states.get(ents["text"][key])
        if state is not None and state.state != text:
            await hass.services.async_call("text", "set_value", {"entity_id": ents["text"][key], "value": text}, blocking=True)
        if text and key.startswith("zone_") and (n := int(key[-1])) in ZONE_EXTRAS:
            enable_zone(hass, mac, n)
    if changed & set(RANGE_SETTINGS) and "apply_range" in ents["button"]:
        await press(hass, ents["button"]["apply_range"])
    if changed & set(SENSITIVITY_SETTINGS) and "apply_sensitivity" in ents["button"]:
        await press(hass, ents["button"]["apply_sensitivity"])


async def press(hass: HomeAssistant, entity_id: str) -> None:
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)


def enable_zone(hass: HomeAssistant, mac: str, n: int) -> None:
    """Turn on zone n's presence, timeout and count when the firmware left them off. ESPHome
    reloads by itself and they show up a little later."""
    device = device_for_mac(hass, mac)
    if device is None:
        return
    ent_reg = er.async_get(hass)
    for entry in er.async_entries_for_device(ent_reg, device.id, include_disabled_entities=True):
        if (entry.original_name or "").lower() in ZONE_EXTRAS[n] and entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION:
            ent_reg.async_update_entity(entry.entity_id, disabled_by=None)
