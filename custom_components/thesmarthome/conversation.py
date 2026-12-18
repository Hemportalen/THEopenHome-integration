"""THEsmartHome's assistant: the house AI, with the role of the room it is asked in.

Choose "THEsmartHome" as the conversation agent of the assistant the
Satellite1s use. Each question is passed on to the house AI agent chosen on
the house entry (Ollama, llama.cpp, ...), with the role of the Satellite1 it
came from added to that agent's own instructions. A Satellite1 that may not
control the house uses the second agent, the one without access to the home.

Simple commands ("turn on the light") are answered here without the AI, like
Home Assistant's own assistant does. The answer is spoken by the room's
ceiling speakers (see speakers.py), and the Satellite1 stays quiet.
"""

from __future__ import annotations

from typing import Literal

from hassil.recognize import RecognizeResult
from homeassistant.components import conversation
from homeassistant.components.conversation import async_converse
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import intent
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import speakers, voice_id
from .brain_link import BrainError
from .const import CONF_AGENT, CONF_AGENT_NO_CONTROL, CONF_KIND, CONF_MAC, DOMAIN, KIND_SATELLITE1, TITLE
from .roles import CONF_CONTROL, CONF_PERSON, DEFAULT_ROLE, build_prompt, role_settings


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([TheSmartHomeAgent(entry)])


def satellite_entry(hass: HomeAssistant, device_id: str | None) -> ConfigEntry | None:
    """The THEsmartHome entry of the Satellite1 a question came from."""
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


def _leave_to_the_ai(result: RecognizeResult) -> bool:
    """Questions about the house and "play ..." are better answered by the AI."""
    return result.intent.name in (intent.INTENT_GET_STATE, "HassMediaSearchAndPlay")


def _all_in_room(hass: HomeAssistant, response: intent.IntentResponse, device: dr.DeviceEntry | None) -> bool:
    """True if a command only changed things in the Satellite1's own room."""
    if (
        device is None
        or device.area_id is None
        or response.response_type != intent.IntentResponseType.ACTION_DONE
        or not response.matched_states
    ):
        return False
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    for state in response.matched_states:
        entry = entities.async_get(state.entity_id)
        if entry is None:
            return False
        area = entry.area_id
        if area is None and entry.device_id:
            target = devices.async_get(entry.device_id)
            area = target.area_id if target else None
        if area != device.area_id:
            return False
    return True


class TheSmartHomeAgent(conversation.ConversationEntity):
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

    async def _async_handle_message(
        self, user_input: conversation.ConversationInput, chat_log: conversation.ChatLog
    ) -> conversation.ConversationResult:
        sat = satellite_entry(self.hass, user_input.device_id)
        device = dr.async_get(self.hass).async_get(user_input.device_id) if user_input.device_id else None
        prompt = ""
        control = True
        speaker = voice_id.current(self.hass)
        person = speaker.person if speaker else None
        if person is not None:
            # Recognised by the voice: the person's own role, wherever they are.
            role = {**DEFAULT_ROLE, **(voice_id.person_role(dict(self.entry.options), person) or {})}
            role[CONF_PERSON] = voice_id.person_name(self.hass, person) or role.get(CONF_PERSON, "")
            control = bool(role.get(CONF_CONTROL, True))
            prompt = build_prompt(role, user_input.language, self._room(user_input.device_id), known=True)
        elif sat is not None:
            role = role_settings(dict(sat.options))
            control = bool(role.get(CONF_CONTROL, True))
            prompt = build_prompt(role, user_input.language, self._room(user_input.device_id))
        result: conversation.ConversationResult | None = None
        if (right := voice_id.correction(self.hass, user_input.text, user_input.language or "")) is not None:
            result = await self._correct(user_input, chat_log, speaker, right)
        in_room = False
        if result is None and control:
            # Simple commands ("turn on the light") are answered here at once, as
            # Home Assistant's own assistant would, so the AI is not asked.
            local = await conversation.async_handle_intents(
                self.hass, user_input, chat_log, intent_filter=_leave_to_the_ai
            )
            if local is not None:
                speech = local.speech.get("plain", {}).get("speech", "")
                chat_log.async_add_assistant_content_without_tools(
                    conversation.AssistantContent(agent_id=self.entity_id, content=speech)
                )
                result = conversation.ConversationResult(response=local, conversation_id=chat_log.conversation_id)
                in_room = _all_in_room(self.hass, local, device)
        if result is None:
            agent_id = self.entry.options.get(CONF_AGENT if control else CONF_AGENT_NO_CONTROL)
            if not agent_id or agent_id == self.entity_id:
                result = self._error(user_input, "no_agent" if control else "no_agent_no_control")
            else:
                extra = "\n\n".join(p for p in (prompt, user_input.extra_system_prompt) if p) or None
                result = await async_converse(
                    self.hass,
                    user_input.text,
                    chat_log.conversation_id,
                    user_input.context,
                    language=user_input.language,
                    agent_id=agent_id,
                    device_id=user_input.device_id,
                    satellite_id=user_input.satellite_id,
                    extra_system_prompt=extra,
                )
        if sat is not None and device is not None:
            await self._answer_in_room(sat, device, result, user_input.language, quiet=in_room)
        return result

    async def _correct(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        speaker: voice_id.Speaker | None,
        person: str,
    ) -> conversation.ConversationResult:
        """'Det var inte Lisa, det var Erik': the last question was Erik's."""
        sv = (user_input.language or "").startswith("sv")
        name = voice_id.person_name(self.hass, person) or person
        brain = self.hass.data.get(DOMAIN, {}).get(self.entry.entry_id, {}).get("brain")
        ok = False
        if brain is not None:
            try:
                answer = await brain.request("POST", "/voice/correct", {"utterance": speaker.utterance if speaker else None, "person": person})
                ok = bool(answer.get("ok"))
            except BrainError:
                ok = False
        if ok:
            text = f"Okej, det var {name}. Jag kommer ihåg det." if sv else f"OK, that was {name}. I will remember."
        else:
            text = f"Jag känner inte igen {name}s röst än." if sv else f"I don't know {name}'s voice yet."
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_speech(text)
        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(agent_id=self.entity_id, content=text)
        )
        return conversation.ConversationResult(response=response, conversation_id=chat_log.conversation_id)

    async def _answer_in_room(
        self,
        sat: ConfigEntry,
        device: dr.DeviceEntry,
        result: conversation.ConversationResult,
        language: str | None,
        *,
        quiet: bool,
    ) -> None:
        """Speak the answer on the room's ceiling speakers and leave the Satellite1 quiet."""
        speaker = speakers.speaker_for(self.hass, device, dict(sat.options))
        if speaker is None:
            return  # The Satellite1 answers itself.
        speakers.check_pipelines(self.hass, self.entity_id)
        speech = result.response.speech.get("plain", {}).get("speech", "")
        if quiet:
            # Everything that was changed is in this room: you see it happen, so
            # nothing is said (Home Assistant's own assistant only beeps).
            result.response.async_set_speech("")
            return
        if not speech.strip():
            return
        voice = speakers.voice_for(self.hass, device)
        if voice is None or not await speakers.async_speak(self.hass, speaker, voice, speech, language):
            return  # The Satellite1 answers itself.
        result.response.async_set_speech("")
        if result.continue_conversation:
            # The Satellite1 listens again when it gets the answer; wait until the
            # speakers are done, so it does not hear them.
            await speakers.async_wait_until_spoken(speech)

    def _room(self, device_id: str | None) -> str | None:
        device = dr.async_get(self.hass).async_get(device_id) if device_id else None
        area = ar.async_get(self.hass).async_get_area(device.area_id) if device and device.area_id else None
        return area.name if area else None

    def _error(self, user_input: conversation.ConversationInput, key: str) -> conversation.ConversationResult:
        sv = (user_input.language or "").startswith("sv")
        text = {
            "no_agent": "Ingen AI är vald för THEsmartHome-assistenten än." if sv else "No AI is chosen for the THEsmartHome assistant yet.",
            "no_agent_no_control": "Ingen AI utan hemstyrning är vald än." if sv else "No AI without home control is chosen yet.",
        }[key]
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_error(intent.IntentResponseErrorCode.UNKNOWN, text)
        return conversation.ConversationResult(response=response, conversation_id=user_input.conversation_id)
