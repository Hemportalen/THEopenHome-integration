"""THEopenHome's assistant: the house AI, with the role of the room it is asked in.

Choose "THEopenHome" as the conversation agent of the assistant the
Satellite1s use. Each question is passed on to the house AI agent chosen on
the house entry (Ollama, llama.cpp, ...), with the role of the Satellite1 it
came from added to that agent's own instructions. A Satellite1 that may not
control the house uses the second agent, the one without access to the home.
"""

from __future__ import annotations

from typing import Literal

from homeassistant.components import conversation
from homeassistant.components.conversation import async_converse
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import intent
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_AGENT, CONF_AGENT_NO_CONTROL, CONF_KIND, CONF_MAC, DOMAIN, KIND_SATELLITE1, TITLE
from .roles import CONF_CONTROL, build_prompt, role_settings


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([TheOpenHomeAgent(entry)])


def satellite_entry(hass: HomeAssistant, device_id: str | None) -> ConfigEntry | None:
    """The THEopenHome entry of the Satellite1 a question came from."""
    if not device_id:
        return None
    device = dr.async_get(hass).async_get(device_id)
    if device is None:
        return None
    macs = {value for kind, value in device.connections if kind == dr.CONNECTION_NETWORK_MAC}
    for entry in hass.config_entries.async_entries(DOMAIN, include_ignore=False, include_disabled=False):
        if entry.data.get(CONF_KIND) == KIND_SATELLITE1 and entry.data.get(CONF_MAC) in macs:
            return entry
    return None


class TheOpenHomeAgent(conversation.ConversationEntity):
    """Passes questions on to the house AI, with the room's role."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, entry: ConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = f"{entry.entry_id}-assistant"
        self._attr_device_info = dr.DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name=TITLE, manufacturer=TITLE, entry_type=dr.DeviceEntryType.SERVICE
        )

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def async_process(self, user_input: conversation.ConversationInput) -> conversation.ConversationResult:
        sat = satellite_entry(self.hass, user_input.device_id)
        prompt = ""
        control = True
        if sat is not None:
            role = role_settings(dict(sat.options))
            control = bool(role.get(CONF_CONTROL, True))
            prompt = build_prompt(role, user_input.language, self._room(user_input.device_id))
        agent_id = self.entry.options.get(CONF_AGENT)
        if not control:
            agent_id = self.entry.options.get(CONF_AGENT_NO_CONTROL)
        if not agent_id or agent_id == self.entity_id:
            return self._error(user_input, "no_agent" if control else "no_agent_no_control")
        extra = "\n\n".join(p for p in (prompt, user_input.extra_system_prompt) if p) or None
        return await async_converse(
            self.hass,
            user_input.text,
            user_input.conversation_id,
            user_input.context,
            language=user_input.language,
            agent_id=agent_id,
            device_id=user_input.device_id,
            satellite_id=user_input.satellite_id,
            extra_system_prompt=extra,
        )

    def _room(self, device_id: str | None) -> str | None:
        device = dr.async_get(self.hass).async_get(device_id) if device_id else None
        area = ar.async_get(self.hass).async_get_area(device.area_id) if device and device.area_id else None
        return area.name if area else None

    def _error(self, user_input: conversation.ConversationInput, key: str) -> conversation.ConversationResult:
        sv = (user_input.language or "").startswith("sv")
        text = {
            "no_agent": "Ingen AI är vald för THEopenHome-assistenten än." if sv else "No AI is chosen for the THEopenHome assistant yet.",
            "no_agent_no_control": "Ingen AI utan hemstyrning är vald än." if sv else "No AI without home control is chosen yet.",
        }[key]
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_error(intent.IntentResponseErrorCode.UNKNOWN, text)
        return conversation.ConversationResult(response=response, conversation_id=user_input.conversation_id)
