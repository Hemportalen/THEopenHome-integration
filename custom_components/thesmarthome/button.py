"""Gör det / Inte nu for the house AI's suggestion, for dashboards. The panels call the service."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .brain_link import SIGNAL_SUGGESTION
from .devices import entry_kind
from .panels import button as panel_button
from .panels.const import PANEL_KINDS
from .sensor import house_device, link


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    if entry_kind(entry) in PANEL_KINDS:
        await panel_button.async_setup_entry(hass, entry, add)
        return
    add([AnswerButton(entry, "accept"), AnswerButton(entry, "dismiss")])


class AnswerButton(ButtonEntity):
    """Answers the suggestion shown right now."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, answer: str) -> None:
        self.entry = entry
        self.answer = answer
        self._attr_translation_key = f"suggestion_{answer}"
        self._attr_unique_id = f"thesmarthome_suggestion_{answer}"
        self._attr_icon = "mdi:check" if answer == "accept" else "mdi:close"
        self._attr_device_info = house_device(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_SUGGESTION, self._changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        brain = link(self.hass, self.entry)
        return brain is not None and brain.suggestion is not None

    async def async_press(self) -> None:
        brain = link(self.hass, self.entry)
        if brain is not None and brain.suggestion is not None:
            await brain.async_answer(brain.suggestion["id"], self.answer)
