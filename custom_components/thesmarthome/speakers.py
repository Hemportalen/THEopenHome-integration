"""Answers in the ceiling speakers.

A Satellite1 hears the question, but the answer is spoken by the room's
ceiling speakers, the same ones that play music (through Music Assistant).
THEsmartHome's assistant does this itself: it reads the answer with the voice of
the Satellite1's assistant, plays it as an announcement on the speaker (music
is lowered and comes back afterwards), and gives the Satellite1 an empty
answer, so the Satellite1 stays quiet.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import (
    CONF_REPLY,
    CONF_SPEAKER,
    DOMAIN,
    ISSUE_PREFER_LOCAL,
    REPLY_ROOM,
    REPLY_SATELLITE,
    REPLY_SPEAKER,
)
from .devices import house_entry

_LOGGER = logging.getLogger(__name__)

# Piper speaks Swedish at about 14 characters a second. Used to wait for the
# answer to finish before the Satellite1 listens for a follow-up.
CHARS_PER_SECOND = 14
SPEAKER_DELAY = 1.5
LONGEST_WAIT = 30.0


@dataclass(frozen=True)
class Voice:
    """The text to speech of an assistant."""

    entity_id: str
    language: str | None
    options: dict[str, Any]


def reply_settings(options: dict[str, Any]) -> tuple[str, str | None]:
    """(where, speaker) for a Satellite1 entry's options. The room's speakers by default."""
    reply = options.get(CONF_REPLY, REPLY_ROOM)
    return reply, options.get(CONF_SPEAKER) if reply == REPLY_SPEAKER else None


def room_speaker(hass: HomeAssistant, area_id: str | None, skip_device: str | None = None) -> str | None:
    """The room's speaker: a Music Assistant player in the area, otherwise any media player there.

    The Satellite1's own media player (skip_device) is never chosen.
    """
    if not area_id:
        return None
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    found: list[tuple[int, str]] = []
    for entry in entities.entities.values():
        if entry.domain != "media_player" or entry.disabled_by is not None:
            continue
        if skip_device and entry.device_id == skip_device:
            continue
        area = entry.area_id
        if area is None and entry.device_id:
            device = devices.async_get(entry.device_id)
            area = device.area_id if device else None
        if area != area_id:
            continue
        state = hass.states.get(entry.entity_id)
        if state is None or state.state == "unavailable":
            continue
        found.append((0 if entry.platform == "music_assistant" else 1, entry.entity_id))
    return min(found)[1] if found else None


def speaker_for(hass: HomeAssistant, device: dr.DeviceEntry, options: dict[str, Any]) -> str | None:
    """Where this Satellite1's answers are spoken, or None for the Satellite1 itself."""
    reply, speaker = reply_settings(options)
    if reply == REPLY_SATELLITE:
        return None
    if reply == REPLY_SPEAKER:
        state = hass.states.get(speaker) if speaker else None
        return speaker if state is not None and state.state != "unavailable" else None
    return room_speaker(hass, device.area_id, skip_device=device.id)


def _pipeline_id(hass: HomeAssistant, device: dr.DeviceEntry) -> str | None:
    """The assistant chosen on the Satellite1 (its "Assistant" select), None for the preferred one."""
    for entry in er.async_entries_for_device(er.async_get(hass), device.id):
        if entry.domain != "select" or entry.translation_key != "pipeline":
            continue
        state = hass.states.get(entry.entity_id)
        if state is None or state.state in ("preferred", "unknown", "unavailable"):
            return None
        from homeassistant.components import assist_pipeline

        for pipeline in assist_pipeline.async_get_pipelines(hass):
            if pipeline.name == state.state:
                return pipeline.id
    return None


def voice_for(hass: HomeAssistant, device: dr.DeviceEntry | None) -> Voice | None:
    """The voice of the Satellite1's assistant, or Piper (or any text to speech) if it has none."""
    if "assist_pipeline" in hass.config.components:
        from homeassistant.components import assist_pipeline

        try:
            pipeline = assist_pipeline.async_get_pipeline(hass, _pipeline_id(hass, device) if device else None)
        except Exception:  # noqa: BLE001 - no pipeline, fall back below
            pipeline = None
        if pipeline is not None and pipeline.tts_engine and pipeline.tts_engine.startswith("tts."):
            options = {"voice": pipeline.tts_voice} if pipeline.tts_voice else {}
            return Voice(pipeline.tts_engine, pipeline.tts_language or pipeline.language, options)
    engines = sorted(state.entity_id for state in hass.states.async_all("tts"))
    piper = [entity_id for entity_id in engines if "piper" in entity_id]
    chosen = (piper or engines or [None])[0]
    return Voice(chosen, None, {}) if chosen else None


def assistant_entity_id(hass: HomeAssistant) -> str | None:
    """THEsmartHome's assistant (the conversation entity of the house entry)."""
    house = house_entry(hass)
    if house is None:
        return None
    return er.async_get(hass).async_get_entity_id("conversation", DOMAIN, f"{house.entry_id}-assistant")


def speaking_time(text: str) -> float:
    """About how long the speaker needs to say the text, in seconds."""
    return min(LONGEST_WAIT, len(text) / CHARS_PER_SECOND + SPEAKER_DELAY)


async def async_speak(hass: HomeAssistant, speaker: str, voice: Voice, text: str, language: str | None) -> bool:
    """Speak the text on the speaker as an announcement. False if it could not."""
    data: dict[str, Any] = {"media_player_entity_id": speaker, "message": text, "cache": True}
    if voice.language or language:
        data["language"] = voice.language or language
    if voice.options:
        data["options"] = voice.options
    try:
        await hass.services.async_call("tts", "speak", data, target={"entity_id": voice.entity_id}, blocking=True)
    except Exception as err:  # noqa: BLE001 - the Satellite1 answers instead
        _LOGGER.warning("Could not speak the answer on %s: %s", speaker, err)
        return False
    return True


async def async_wait_until_spoken(text: str) -> None:
    """Wait until the speaker should be done, so the Satellite1 does not hear it."""
    await asyncio.sleep(speaking_time(text))


def check_pipelines(hass: HomeAssistant, agent_id: str | None) -> list[str]:
    """Report the assistants that use THEsmartHome but answer simple commands first themselves.

    Such an assistant answers "turn on the light" before THEsmartHome sees it, so
    that answer would come from the Satellite1. Returns their names.
    """
    names: list[str] = []
    if agent_id and "assist_pipeline" in hass.config.components:
        from homeassistant.components import assist_pipeline

        names = [
            pipeline.name
            for pipeline in assist_pipeline.async_get_pipelines(hass)
            if pipeline.conversation_engine == agent_id and pipeline.prefer_local_intents
        ]
    if names:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_PREFER_LOCAL,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_PREFER_LOCAL,
            translation_placeholders={"pipelines": ", ".join(names)},
            data={"agent_id": agent_id},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_PREFER_LOCAL)
    return names


async def async_fix_pipelines(hass: HomeAssistant, agent_id: str) -> None:
    """Let THEsmartHome answer simple commands itself, in the assistants that use it."""
    from homeassistant.components import assist_pipeline

    for pipeline in assist_pipeline.async_get_pipelines(hass):
        if pipeline.conversation_engine == agent_id and pipeline.prefer_local_intents:
            await assist_pipeline.async_update_pipeline(hass, pipeline, prefer_local_intents=False)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_PREFER_LOCAL)
