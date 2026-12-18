"""Satellite1 (FutureProofHomes): the room's ears for the voice assistant.

ESPHome talks to the Satellite1 and makes its entities. THEsmartHome gives it
its own row (see devices.py) and one settings form, which reads and sets the
ESPHome entities that matter: wake word, sensitivity, assistant and wake sound.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .devices import device_for_mac

# Settings in the form, and how to find their ESPHome entity on the device.
SETTING_WAKE_WORD = "wake_word"
SETTING_WAKE_WORD_2 = "wake_word_2"
SETTING_SENSITIVITY = "sensitivity"
SETTING_PIPELINE = "pipeline"
SETTING_WAKE_SOUND = "wake_sound"


@dataclass(frozen=True)
class Finder:
    domain: str
    translation_keys: tuple[str, ...] = ()
    names: tuple[str, ...] = ()


FINDERS: dict[str, Finder] = {
    # Made by Home Assistant's ESPHome integration for every voice satellite.
    SETTING_WAKE_WORD: Finder("select", translation_keys=("wake_word",)),
    SETTING_WAKE_WORD_2: Finder("select", translation_keys=("wake_word_2",)),
    SETTING_PIPELINE: Finder("select", translation_keys=("pipeline",)),
    # From the Satellite1 firmware.
    SETTING_SENSITIVITY: Finder("select", names=("wake word sensitivity",)),
    SETTING_WAKE_SOUND: Finder("switch", names=("wake sound",)),
}


def find_entities(hass: HomeAssistant, mac: str) -> dict[str, str]:
    """{setting: entity_id} for the settings this Satellite1 has."""
    device = device_for_mac(hass, mac)
    if device is None:
        return {}
    found: dict[str, str] = {}
    for entry in er.async_entries_for_device(er.async_get(hass), device.id):
        if entry.disabled_by is not None:
            continue
        name = (entry.original_name or "").lower()
        for setting, finder in FINDERS.items():
            if setting in found or entry.domain != finder.domain:
                continue
            if entry.translation_key in finder.translation_keys or name in finder.names:
                found[setting] = entry.entity_id
    return found


def current_values(hass: HomeAssistant, entities: dict[str, str]) -> dict[str, tuple[Any, list[str]]]:
    """{setting: (current value, options)} for the entities that have a state."""
    values: dict[str, tuple[Any, list[str]]] = {}
    for setting, entity_id in entities.items():
        state = hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            continue
        if entity_id.startswith("select."):
            values[setting] = (state.state, list(state.attributes.get("options", [])))
        else:
            values[setting] = (state.state == "on", [])
    return values


async def async_apply(hass: HomeAssistant, entities: dict[str, str], wanted: dict[str, Any]) -> None:
    """Set the entities that differ from what the user chose."""
    for setting, value in wanted.items():
        entity_id = entities.get(setting)
        state = hass.states.get(entity_id) if entity_id else None
        if state is None:
            continue
        if entity_id.startswith("select."):
            if value and value != state.state:
                await hass.services.async_call(
                    "select", "select_option", {"entity_id": entity_id, "option": value}, blocking=True
                )
        elif bool(value) != (state.state == "on"):
            await hass.services.async_call(
                "switch", "turn_on" if value else "turn_off", {"entity_id": entity_id}, blocking=True
            )
