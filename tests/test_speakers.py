"""Tests for answers in the ceiling speakers."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from homeassistant.components import conversation
from homeassistant.core import Context, HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import intent
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome import speakers
from custom_components.thesmarthome.const import CONF_MODULES, DOMAIN

MAC = "aa:bb:cc:dd:ee:22"
CONVERSE = "custom_components.thesmarthome.conversation.async_converse"
WAIT = "custom_components.thesmarthome.speakers.async_wait_until_spoken"
CEILING = "media_player.kok_tak"


async def _setup(hass: HomeAssistant, options: dict | None = None) -> tuple[MockConfigEntry, str, list[ServiceCall]]:
    """A house, a kitchen with a Music Assistant ceiling speaker and a Satellite1, and Piper."""
    (Path(hass.config.config_dir) / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    house = MockConfigEntry(domain=DOMAIN, options={CONF_MODULES: [], "agent": "conversation.ollama"})
    house.add_to_hass(hass)
    assert await hass.config_entries.async_setup(house.entry_id)
    kitchen = ar.async_get(hass).async_create("Kök")
    esphome = MockConfigEntry(domain="esphome")
    esphome.add_to_hass(hass)
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=esphome.entry_id,
        identifiers={("esphome", "sat")},
        connections={(dr.CONNECTION_NETWORK_MAC, MAC)},
        manufacturer="FutureProofHomes",
        model="Satellite1",
        name="satellite1",
    )
    devices.async_update_device(device.id, area_id=kitchen.id)
    # The Satellite1's own media player is in the kitchen too, but is never used.
    own = entities.async_get_or_create("media_player", "esphome", "sat-mp", device_id=device.id)
    hass.states.async_set(own.entity_id, "idle")
    music = MockConfigEntry(domain="music_assistant")
    music.add_to_hass(hass)
    speaker = entities.async_get_or_create(
        "media_player", "music_assistant", "kok-tak", suggested_object_id="kok_tak", config_entry=music
    )
    entities.async_update_entity(speaker.entity_id, area_id=kitchen.id)
    hass.states.async_set(CEILING, "playing", {"friendly_name": "Kök tak"})
    hass.states.async_set("tts.piper", "unknown")
    calls: list[ServiceCall] = []

    async def speak(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("tts", "speak", speak)
    sat = MockConfigEntry(
        domain=DOMAIN, unique_id=MAC, title="Kök", data={"kind": "satellite1", "mac": MAC}, options=options or {}
    )
    sat.add_to_hass(hass)
    assert await hass.config_entries.async_setup(sat.entry_id)
    await hass.async_block_till_done()
    return sat, device.id, calls


def _answer(text: str, follow_up: bool = False) -> conversation.ConversationResult:
    response = intent.IntentResponse(language="sv")
    response.async_set_speech(text)
    return conversation.ConversationResult(response=response, continue_conversation=follow_up)


async def _ask(hass: HomeAssistant, device_id: str, text: str = "Vad ska vi äta i dag?") -> conversation.ConversationResult:
    return await conversation.async_converse(
        hass, text, None, Context(), language="sv", agent_id="conversation.thesmarthome", device_id=device_id
    )


async def test_answer_in_the_ceiling_speakers(hass: HomeAssistant) -> None:
    _sat, device_id, calls = await _setup(hass)
    wait = AsyncMock()
    with patch(CONVERSE, AsyncMock(return_value=_answer("Pannkakor!"))), patch(WAIT, wait):
        result = await _ask(hass, device_id)
    assert len(calls) == 1
    assert calls[0].data["entity_id"] in ("tts.piper", ["tts.piper"])
    assert calls[0].data["media_player_entity_id"] == CEILING
    assert calls[0].data["message"] == "Pannkakor!"
    # The Satellite1 gets nothing to say, and nobody waits when no follow-up is asked.
    assert result.response.speech["plain"]["speech"] == ""
    wait.assert_not_awaited()


async def test_follow_up_waits_for_the_speakers(hass: HomeAssistant) -> None:
    _sat, device_id, calls = await _setup(hass)
    wait = AsyncMock()
    with patch(CONVERSE, AsyncMock(return_value=_answer("Vad tror du själv?", follow_up=True))), patch(WAIT, wait):
        result = await _ask(hass, device_id)
    assert len(calls) == 1
    assert result.continue_conversation
    wait.assert_awaited_once_with("Vad tror du själv?")


async def test_satellite_answers_itself_when_chosen(hass: HomeAssistant) -> None:
    _sat, device_id, calls = await _setup(hass, {"reply": "satellite"})
    with patch(CONVERSE, AsyncMock(return_value=_answer("Pannkakor!"))):
        result = await _ask(hass, device_id)
    assert calls == []
    assert result.response.speech["plain"]["speech"] == "Pannkakor!"


async def test_chosen_speaker(hass: HomeAssistant) -> None:
    hass.states.async_set("media_player.vardagsrum", "idle")
    _sat, device_id, calls = await _setup(hass, {"reply": "speaker", "speaker": "media_player.vardagsrum"})
    with patch(CONVERSE, AsyncMock(return_value=_answer("Pannkakor!"))):
        await _ask(hass, device_id)
    assert calls[0].data["media_player_entity_id"] == "media_player.vardagsrum"


async def test_no_speaker_in_the_room(hass: HomeAssistant) -> None:
    _sat, device_id, calls = await _setup(hass)
    hass.states.async_set(CEILING, "unavailable")
    with patch(CONVERSE, AsyncMock(return_value=_answer("Pannkakor!"))):
        result = await _ask(hass, device_id)
    assert calls == []
    assert result.response.speech["plain"]["speech"] == "Pannkakor!"


async def test_simple_command_without_the_ai(hass: HomeAssistant) -> None:
    _sat, device_id, calls = await _setup(hass)
    converse = AsyncMock()
    with patch(CONVERSE, converse):
        result = await _ask(hass, device_id, "Hej")
    converse.assert_not_awaited()
    assert result.response.response_type is intent.IntentResponseType.ACTION_DONE
    assert len(calls) == 1
    assert calls[0].data["message"]


async def test_speaking_time() -> None:
    assert speakers.speaking_time("") == speakers.SPEAKER_DELAY
    assert speakers.speaking_time("x" * 140) == 10 + speakers.SPEAKER_DELAY
    assert speakers.speaking_time("x" * 10_000) == speakers.LONGEST_WAIT


async def test_reply_options(hass: HomeAssistant) -> None:
    sat, _device_id, _calls = await _setup(hass)
    flow = hass.config_entries.options
    result = await flow.async_init(sat.entry_id)
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "reply"})
    assert result["step_id"] == "reply"
    assert result["description_placeholders"]["speaker"] == "Kök tak"
    result = await flow.async_configure(result["flow_id"], {"reply": "speaker"})
    assert result["errors"] == {"speaker": "speaker_missing"}
    result = await flow.async_configure(result["flow_id"], {"reply": "speaker", "speaker": CEILING})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert sat.options["reply"] == "speaker"
    assert sat.options["speaker"] == CEILING


async def test_pipeline_that_answers_first_gets_a_repair(hass: HomeAssistant) -> None:
    await _setup(hass)
    pipeline = SimpleNamespace(name="Hus", conversation_engine="conversation.thesmarthome", prefer_local_intents=True)
    other = SimpleNamespace(name="Engelska", conversation_engine="conversation.home_assistant", prefer_local_intents=True)

    async def update(_hass, changed, *, prefer_local_intents):
        changed.prefer_local_intents = prefer_local_intents

    # Home Assistant's assist_pipeline needs audio libraries the tests do not install.
    fake = SimpleNamespace(async_get_pipelines=lambda _hass: [pipeline, other], async_update_pipeline=update)
    hass.config.components.add("assist_pipeline")
    with patch.dict(sys.modules, {"homeassistant.components.assist_pipeline": fake}):
        assert speakers.check_pipelines(hass, "conversation.thesmarthome") == ["Hus"]
        issue = ir.async_get(hass).async_get_issue(DOMAIN, "pipeline_prefer_local")
        assert issue is not None and issue.translation_placeholders == {"pipelines": "Hus"}
        await speakers.async_fix_pipelines(hass, "conversation.thesmarthome")
    assert pipeline.prefer_local_intents is False
    assert other.prefer_local_intents is True
    assert ir.async_get(hass).async_get_issue(DOMAIN, "pipeline_prefer_local") is None


# ------------------------------------------------------------------ timers


async def test_timer_rings_in_the_ceiling_speakers(hass: HomeAssistant) -> None:
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    hass.config.language = "sv"
    _sat, device_id, calls = await _setup(hass)
    hass.bus.async_fire("esphome.thesmarthome_timer", {"device_id": device_id, "state": "ringing", "name": "pasta"})
    await hass.async_block_till_done()
    assert calls[0].data["media_player_entity_id"] == CEILING
    assert calls[0].data["message"] == "Timern pasta är klar."
    async_fire_time_changed(hass, dt_util.utcnow() + __import__("datetime").timedelta(seconds=10))
    await hass.async_block_till_done()
    assert len(calls) == 2  # again, until it is stopped
    hass.bus.async_fire("esphome.thesmarthome_timer", {"device_id": device_id, "state": "stopped"})
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + __import__("datetime").timedelta(seconds=30))
    await hass.async_block_till_done()
    assert len(calls) == 2


async def test_timer_without_a_speaker_rings_on_the_satellite(hass: HomeAssistant) -> None:
    _sat, device_id, calls = await _setup(hass, {"reply": "satellite"})
    esphome = next(e for e in hass.config_entries.async_entries("esphome"))
    hass.config_entries.async_update_entry(esphome, data={"device_name": "satellite1-kitchen"})
    rung: list[ServiceCall] = []

    async def ring(call: ServiceCall) -> None:
        rung.append(call)

    hass.services.async_register("esphome", "satellite1_kitchen_thesmarthome_ring_here", ring)
    hass.bus.async_fire("esphome.thesmarthome_timer", {"device_id": device_id, "state": "ringing", "name": ""})
    await hass.async_block_till_done()
    assert calls == [] and len(rung) == 1


async def test_timer_message() -> None:
    from custom_components.thesmarthome.timers import message

    assert message("", "sv") == "Timern är klar."
    assert message("tvätt", "en") == "The tvätt timer is done."
