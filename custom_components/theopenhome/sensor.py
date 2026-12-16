"""The house AI's suggestion, for the panels and dashboards."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .brain_link import SIGNAL_SUGGESTION, BrainLink
from .const import DOMAIN, TITLE

# The panels find the suggestion by this unique ID.
UNIQUE_ID = "theopenhome_assistant_suggestion"


def house_device(entry: ConfigEntry) -> dr.DeviceInfo:
    return dr.DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)}, name=TITLE, manufacturer=TITLE, entry_type=dr.DeviceEntryType.SERVICE
    )


def link(hass: HomeAssistant, entry: ConfigEntry) -> BrainLink | None:
    return hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get("brain")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    # Up to version 0.4 the suggestion was a template sensor in the assistant
    # package. Remove what is left of it, so this one gets its entity ID.
    entities = er.async_get(hass)
    old = entities.async_get_entity_id("sensor", "template", UNIQUE_ID)
    if old is not None and hass.states.get(old) is None:
        entities.async_remove(old)
    add([SuggestionSensor(entry)])


class SuggestionSensor(SensorEntity):
    """The one suggestion: its text as the state, the rest as attributes. Empty when there is none."""

    _attr_has_entity_name = True
    _attr_translation_key = "suggestion"
    _attr_icon = "mdi:lightbulb-on-outline"
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = UNIQUE_ID
        self._attr_device_info = house_device(entry)
        self.entity_id = "sensor.theopenhome_assistant_suggestion"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_SUGGESTION, self._changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        brain = link(self.hass, self.entry)
        return brain is not None and brain.online

    @property
    def native_value(self) -> str | None:
        brain = link(self.hass, self.entry)
        suggestion = brain.suggestion if brain else None
        return (suggestion.get("text") or "")[:255] if suggestion else ""

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        brain = link(self.hass, self.entry)
        suggestion = (brain.suggestion if brain else None) or {}
        return {
            "id": suggestion.get("id"),
            "why": suggestion.get("why"),
            "button": suggestion.get("button"),
            "has_action": bool(suggestion.get("action") or suggestion.get("automation")),
            "automation": bool(suggestion.get("automation")),
        }
