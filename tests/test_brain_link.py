"""Tests for the link to THEsmartHome's brain on the Mac Studio."""

from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.thesmarthome.brain_link import BrainError, automation_config, check_action
from custom_components.thesmarthome.const import CONF_MODULES, DOMAIN

URL = "http://mac.local:8765"
OPTIONS = {CONF_MODULES: [], "brain_url": URL, "brain_token": "hemligt"}
SUGGESTION = {
    "id": "abc",
    "key": "off:light.kok",
    "text": "Ingen är i köket och lampan är tänd. Släcka?",
    "why": "Den brukar släckas 22:40.",
    "button": "Släck",
    "action": {"service": "light.turn_off", "entity_id": ["light.kok"]},
    "automation": None,
}


def brain(aioclient_mock: AiohttpClientMocker, suggestion: dict | None = SUGGESTION, url: str = URL) -> None:
    URL = url  # noqa: N806 - the brain on another address
    aioclient_mock.post(f"{URL}/house", json={"ok": True})
    aioclient_mock.get(f"{URL}/health", json={"ok": True, "days": 30, "habits": 4})
    aioclient_mock.get(f"{URL}/suggestion", json={"suggestion": suggestion})
    aioclient_mock.post(f"{URL}/events", json={"ok": True})
    aioclient_mock.post(f"{URL}/feedback", json={"ok": True})
    aioclient_mock.get(f"{URL}/voice/profiles", json={"profiles": [{"person": "person.lisa", "samples": 15, "updated": 0}]})
    aioclient_mock.delete(f"{URL}/voice/profiles", json={"ok": True})
    aioclient_mock.delete(f"{URL}/memory", json={"ok": True})
    aioclient_mock.post(f"{URL}/voice/correct", json={"ok": True})
    aioclient_mock.get(f"{URL}/wakeword/optimize?word=hej_huset", json={"state": "idle", "version": None})


async def _setup(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    (Path(hass.config.config_dir) / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    hass.states.async_set("light.kok", "on", {"friendly_name": "Kök tak"})
    entry = MockConfigEntry(domain=DOMAIN, unique_id="house", options=options or OPTIONS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _sensor(hass: HomeAssistant):
    return hass.states.get("sensor.thesmarthome_assistant_suggestion")


async def test_the_suggestion_is_shown(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    brain(aioclient_mock)
    await _setup(hass)
    state = _sensor(hass)
    assert state.state == SUGGESTION["text"]
    assert state.attributes["id"] == "abc"
    assert state.attributes["button"] == "Släck"
    assert state.attributes["has_action"] is True
    house = next(call for call in aioclient_mock.mock_calls if str(call[1]).endswith("/house"))
    sent = house[2]
    assert any(e["entity_id"] == "light.kok" and e["exposed"] for e in sent["entities"])
    assert sent["states"]["light.kok"] == {"s": "on"}
    assert house[3]["Authorization"] == "Bearer hemligt"


async def test_changes_are_sent_in_batches(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    brain(aioclient_mock)
    await _setup(hass)
    hass.states.async_set("light.kok", "off", {"friendly_name": "Kök tak"})
    hass.states.async_set("light.kok", "off", {"friendly_name": "Kök tak", "brightness": 0})  # attributes only
    hass.states.async_set("sensor.unrelated", "5")
    await hass.async_block_till_done()
    assert not [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/events")]
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    sent = [c[2] for c in aioclient_mock.mock_calls if str(c[1]).endswith("/events")]
    assert len(sent) == 1
    assert [e[1:] for e in sent[0]["events"]] == [["light.kok", "off"]]


async def test_do_it(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    brain(aioclient_mock)
    await _setup(hass)
    calls: list[ServiceCall] = []

    async def turn_off(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("light", "turn_off", turn_off)
    await hass.services.async_call(DOMAIN, "suggestion_answer", {"id": "abc", "answer": "accept"}, blocking=True)
    assert calls[0].data["entity_id"] == ["light.kok"]
    feedback = [c[2] for c in aioclient_mock.mock_calls if str(c[1]).endswith("/feedback")]
    assert feedback == [{"id": "abc", "answer": "accept"}]
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "suggestion_answer", {"id": "old", "answer": "dismiss"}, blocking=True)


async def test_what_a_suggestion_may_not_do(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    brain(aioclient_mock, None)
    await _setup(hass)
    hass.states.async_set("lock.ytterdorr", "locked")
    hass.states.async_set("cover.garage", "closed", {"device_class": "garage"})
    for action in (
        {"service": "lock.unlock", "entity_id": ["lock.ytterdorr"]},
        {"service": "cover.open_cover", "entity_id": ["cover.garage"]},
        {"service": "light.turn_off", "entity_id": ["switch.kok"]},
        {"service": "light.turn_off", "entity_id": ["light.finns_inte"]},
        {"service": "light.turn_off", "entity_id": []},
        {"service": "homeassistant.restart", "entity_id": ["light.kok"]},
    ):
        with pytest.raises(BrainError):
            check_action(hass, action)
    assert check_action(hass, SUGGESTION["action"]) == ("light", "turn_off", ["light.kok"])
    assert _sensor(hass).state == ""


async def test_yes_always_makes_an_automation(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    automation = {
        "alias": "THEsmartHome: Kök tak 22:50",
        "time": "22:50:00",
        "weekdays": ["mon", "tue", "wed", "thu", "fri"],
        "action": {"service": "light.turn_off", "entity_id": ["light.kok"]},
    }
    brain(aioclient_mock, dict(SUGGESTION, action=None, automation=automation, button="Ja, varje gång"))
    await _setup(hass)
    path = Path(hass.config.path("automations.yaml"))
    path.write_text("[]\n")
    await hass.services.async_call(DOMAIN, "suggestion_answer", {"id": "abc", "answer": "accept"}, blocking=True)
    saved = yaml.safe_load(path.read_text())
    assert saved[0]["alias"] == "THEsmartHome: Kök tak 22:50"
    assert saved[0]["triggers"] == [{"trigger": "time", "at": "22:50:00", "weekday": automation["weekdays"]}]
    assert saved[0]["actions"] == [{"action": "light.turn_off", "target": {"entity_id": ["light.kok"]}}]
    with pytest.raises(BrainError):
        automation_config(hass, dict(automation, time="25:00"), "sv")


async def test_brain_in_the_options(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    entry = await _setup(hass, {CONF_MODULES: []})
    aioclient_mock.get(f"{URL}/health", status=401)
    flow = hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "assistant"})
    result = await flow.async_configure(
        result["flow_id"], {"brain_url": URL, "brain_token": "fel", "suggestions": True, "speak_suggestions": False, "quiet_start": 23, "quiet_end": 6}
    )
    assert result["errors"] == {"brain_url": "invalid_token"}
    aioclient_mock.clear_requests()
    brain(aioclient_mock, None)
    result = await flow.async_configure(
        result["flow_id"], {"brain_url": "mac.local:8765", "brain_token": "hemligt", "suggestions": True, "speak_suggestions": False, "quiet_start": 22, "quiet_end": 7}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["brain_url"] == URL
    assert entry.options["quiet_start"] == 22
    assert entry.options["suggest_ai"] == "brain"  # the brain writes unless a cloud agent is chosen
    await hass.async_block_till_done()
    assert hass.data[DOMAIN][entry.entry_id].get("brain") is not None  # reloaded with the brain


async def test_the_old_template_sensor_makes_room(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from homeassistant.helpers import entity_registry as er

    old = er.async_get(hass).async_get_or_create(
        "sensor", "template", "thesmarthome_assistant_suggestion", suggested_object_id="thesmarthome_assistant_suggestion"
    )
    assert old.entity_id == "sensor.thesmarthome_assistant_suggestion"
    brain(aioclient_mock)
    await _setup(hass)
    entry = er.async_get(hass).async_get("sensor.thesmarthome_assistant_suggestion")
    assert entry.platform == DOMAIN
    assert _sensor(hass).state == SUGGESTION["text"]


# ------------------------------------------------------------------ who is speaking


async def test_enroll_notice_for_unknown_voices(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from homeassistant.helpers import issue_registry as ir

    hass.states.async_set("person.lisa", "home", {"friendly_name": "Lisa"})
    hass.states.async_set("person.erik", "home", {"friendly_name": "Erik"})
    brain(aioclient_mock)
    await _setup(hass)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, "voice_enroll_erik") is not None
    assert issues.async_get_issue(DOMAIN, "voice_enroll_lisa") is None  # the brain knows Lisa


async def test_speech_to_text_asks_who_it_is(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from unittest.mock import AsyncMock, MagicMock, patch

    from homeassistant.components import stt
    from homeassistant.helpers import entity_registry as er

    from custom_components.thesmarthome import voice_id

    brain(aioclient_mock, None)
    aioclient_mock.post(f"{URL}/voice/identify", json={"person": "person.lisa", "score": 0.71, "utterance": "1.0"})
    entry = await _setup(hass, {**OPTIONS, "stt": "stt.whisper"})
    inner = MagicMock()
    inner.supported_languages = ["sv"]

    async def whisper(metadata, stream):
        async for _chunk in stream:
            pass
        return stt.SpeechResult("vad är sju gånger åtta", stt.SpeechResultState.SUCCESS)

    inner.internal_async_process_audio_stream = AsyncMock(side_effect=whisper)
    entity_id = er.async_get(hass).async_get_entity_id("stt", DOMAIN, f"{entry.entry_id}-stt")
    entity = hass.data["stt"].get_entity(entity_id)

    async def audio():
        for _ in range(10):
            yield b"\x01\x00" * 3200

    metadata = stt.SpeechMetadata(
        language="sv",
        format=stt.AudioFormats.WAV,
        codec=stt.AudioCodecs.PCM,
        bit_rate=stt.AudioBitRates.BITRATE_16,
        sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
        channel=stt.AudioChannels.CHANNEL_MONO,
    )
    with patch("custom_components.thesmarthome.stt.stt.async_get_speech_to_text_entity", return_value=inner):
        result = await entity.async_process_audio_stream(metadata, audio())
    assert result.text == "vad är sju gånger åtta"
    sent = [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/voice/identify")]
    assert len(sent[0][2]) == 64000  # the audio, as heard
    assert voice_id.current(hass).person == "person.lisa"


async def test_the_person_s_own_role(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    import time
    from unittest.mock import AsyncMock, patch

    from homeassistant.components import conversation
    from homeassistant.core import Context
    from homeassistant.helpers import intent

    from custom_components.thesmarthome import voice_id

    hass.states.async_set("person.lisa", "home", {"friendly_name": "Lisa"})
    hass.states.async_set("person.erik", "home", {"friendly_name": "Erik"})
    brain(aioclient_mock, None)
    entry = await _setup(
        hass,
        {
            **OPTIONS,
            "agent": "conversation.ollama",
            "agent_no_control": "conversation.chat",
            "people": {"person.lisa": {"child": True, "age": 9, "roles": ["homework"], "instructions": "", "control": False}},
        },
    )
    voice_id.remember(hass, voice_id.Speaker("person.lisa", 0.7, "1.0", time.time()))
    response = intent.IntentResponse(language="sv")
    response.async_set_speech("Vad tror du själv?")
    converse = AsyncMock(return_value=conversation.ConversationResult(response=response))
    with patch("custom_components.thesmarthome.conversation.async_converse", converse):
        await conversation.async_converse(hass, "Vad är sju gånger åtta?", None, Context(), language="sv", agent_id="conversation.thesmarthome")
    kwargs = converse.await_args.kwargs
    assert kwargs["agent_id"] == "conversation.chat"  # Lisa may not control the house
    assert "Den som pratar med dig är Lisa, ett barn på ungefär 9 år (känd på rösten)." in kwargs["extra_system_prompt"]
    assert "Ge aldrig svaret direkt" in kwargs["extra_system_prompt"]

    # "Det var inte Lisa, det var Erik."
    result = await conversation.async_converse(
        hass, "Det var inte Lisa, det var Erik", None, Context(), language="sv", agent_id="conversation.thesmarthome"
    )
    assert result.response.speech["plain"]["speech"] == "Okej, det var Erik. Jag kommer ihåg det."
    sent = [c[2] for c in aioclient_mock.mock_calls if str(c[1]).endswith("/voice/correct")]
    assert sent == [{"utterance": "1.0", "person": "person.erik"}]
    assert entry.options["people"]["person.lisa"]["control"] is False


async def test_people_and_new_owner(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    hass.states.async_set("person.lisa", "home", {"friendly_name": "Lisa"})
    brain(aioclient_mock, None)
    entry = await _setup(hass)
    flow = hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "people"})
    result = await flow.async_configure(result["flow_id"], {"person": "person.lisa"})
    assert result["step_id"] == "person_role"
    assert result["description_placeholders"] == {"name": "Lisa"}
    result = await flow.async_configure(result["flow_id"], {"child": True, "age": 9, "roles": ["homework"], "control": False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["people"]["person.lisa"]["roles"] == ["homework"]
    await hass.async_block_till_done()

    result = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "new_owner"})
    result = await flow.async_configure(result["flow_id"], {"confirm": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["people"] == {}
    assert entry.options["new_owner_since"] > 0
    assert any(c[0] == "DELETE" and str(c[1]).endswith("/voice/profiles") for c in aioclient_mock.mock_calls)
    assert any(c[0] == "DELETE" and str(c[1]).endswith("/memory") for c in aioclient_mock.mock_calls)


async def test_new_owner_service(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """The wall panels' handover calls thesmarthome.new_owner."""
    brain(aioclient_mock, None)
    entry = await _setup(hass, {**OPTIONS, "people": {"person.lisa": {"child": True}}})
    await hass.services.async_call("thesmarthome", "new_owner", {}, blocking=True)
    assert entry.options["people"] == {}
    assert "new_owner_since" in entry.options
    assert any(c[0] == "DELETE" and str(c[1]).endswith("/memory") for c in aioclient_mock.mock_calls)


async def test_learning_a_voice(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from custom_components.thesmarthome.repairs import EnrollRepairFlow

    hass.config.language = "sv"
    hass.states.async_set("person.erik", "home", {"friendly_name": "Erik"})
    brain(aioclient_mock, None)
    await _setup(hass)
    questions: list[str] = []

    async def ask(call: ServiceCall):
        questions.append(call.data["question"])
        enrolling = hass.data[DOMAIN]["enrolling"]  # what the speech-to-text does with the answer
        enrolling["done"] += 1
        return {"sentence": "ok"}

    from homeassistant.core import SupportsResponse

    hass.services.async_register("assist_satellite", "ask_question", ask, supports_response=SupportsResponse.ONLY)
    flow = EnrollRepairFlow("person.erik")
    flow.hass = hass
    flow.handler = DOMAIN
    flow.flow_id = "enroll"
    result = await flow.async_step_init()
    assert result["description_placeholders"]["name"] == "Erik"
    assert "1. Hej huset, vad blir det för väder i morgon?" in result["description_placeholders"]["phrases"]
    result = await flow.async_step_init({"satellite": "assist_satellite.kok"})
    if result["type"] is FlowResultType.SHOW_PROGRESS:  # still asking
        await flow.task
        result = await flow.async_step_record()
    assert result["type"] is FlowResultType.SHOW_PROGRESS_DONE
    result = await flow.async_step_finish()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(questions) == 15 and questions[0].startswith("Säg: ")
    assert "enrolling" not in hass.data[DOMAIN]


async def test_voice_assistants_are_set_up_by_themselves(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    import sys
    from types import SimpleNamespace
    from unittest.mock import patch

    from custom_components.thesmarthome import voice_id

    brain(aioclient_mock, None)
    entry = await _setup(hass)
    hus = SimpleNamespace(id="hus", name="Hus", conversation_engine="conversation.thesmarthome", stt_engine="stt.faster_whisper", prefer_local_intents=True)
    other = SimpleNamespace(id="eng", name="English", conversation_engine="conversation.home_assistant", stt_engine="stt.cloud", prefer_local_intents=True)

    async def update(_hass, pipeline, **changes):
        for key, value in changes.items():
            setattr(pipeline, key, value)

    fake = SimpleNamespace(async_get_pipelines=lambda _hass: [hus, other], async_get_pipeline=lambda _hass: other, async_update_pipeline=update)
    hass.config.components.add("assist_pipeline")
    with patch.dict(sys.modules, {"homeassistant.components.assist_pipeline": fake}):
        await voice_id.async_sync_pipelines(hass, entry)
        ours = hus.stt_engine
        assert ours.startswith("stt.") and ours != "stt.faster_whisper"
        assert hus.prefer_local_intents is False
        assert other.stt_engine == "stt.cloud"  # an assistant that does not use THEsmartHome is left alone
        assert entry.options["stt"] == "stt.faster_whisper"  # it still does the words
        assert entry.options["voice_restore"] == {"hus": "stt.faster_whisper"}

        hass.config_entries.async_update_entry(entry, options={**entry.options, "voice_id": False})
        await hass.async_block_till_done()
        await voice_id.async_sync_pipelines(hass, entry)
        assert hus.stt_engine == "stt.faster_whisper"
        assert entry.options["voice_restore"] == {}


async def test_recording_the_wake_word(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from unittest.mock import AsyncMock, MagicMock, patch

    from homeassistant.components import stt
    from homeassistant.core import SupportsResponse
    from homeassistant.helpers import entity_registry as er

    from custom_components.thesmarthome import wakeword

    hass.config.language = "sv"
    hass.states.async_set("person.lisa", "home", {"friendly_name": "Lisa"})
    brain(aioclient_mock, None)
    summary = {"folder": "/Users/robert/THEsmartHome/wakeword/hej_huset", "positive": {"total": 20, "people": {"person_lisa": 20}}}
    aioclient_mock.get(f"{URL}/wakeword/samples?word=hej_huset", json=summary)
    aioclient_mock.post(f"{URL}/wakeword/sample", json={"ok": True, "file": "x.wav"})
    entry = await _setup(hass, {**OPTIONS, "stt": "stt.whisper"})
    inner = MagicMock()
    inner.supported_languages = ["sv"]

    async def whisper(metadata, stream):
        async for _chunk in stream:
            pass
        return stt.SpeechResult("hej huset", stt.SpeechResultState.SUCCESS)

    inner.internal_async_process_audio_stream = AsyncMock(side_effect=whisper)
    entity = hass.data["stt"].get_entity(er.async_get(hass).async_get_entity_id("stt", DOMAIN, f"{entry.entry_id}-stt"))
    metadata = stt.SpeechMetadata(
        language="sv",
        format=stt.AudioFormats.WAV,
        codec=stt.AudioCodecs.PCM,
        bit_rate=stt.AudioBitRates.BITRATE_16,
        sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
        channel=stt.AudioChannels.CHANNEL_MONO,
    )
    questions: list[str] = []

    async def ask(call: ServiceCall):
        """The Satellite1: asks, and the answer goes through THEsmartHome's speech-to-text."""
        questions.append(call.data["question"])

        async def audio():
            yield b"\x01\x00" * 16000

        await entity.async_process_audio_stream(metadata, audio())
        return {"sentence": "hej huset"}

    hass.services.async_register("assist_satellite", "ask_question", ask, supports_response=SupportsResponse.ONLY)
    flow = hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    assert "wake_word" in result["menu_options"]
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "wake_word"})
    assert result["step_id"] == "wake_word"
    assert result["description_placeholders"]["recorded"] == "Lisa 20"
    assert "hela huset" in result["description_placeholders"]["reject"]
    result = await flow.async_configure(result["flow_id"], {"person": "person.lisa", "delete": False})
    assert result["errors"] == {"base": "wake_word_choose"}
    with patch("custom_components.thesmarthome.stt.stt.async_get_speech_to_text_entity", return_value=inner):
        result = await flow.async_configure(
            result["flow_id"], {"person": "person.lisa", "satellite": "assist_satellite.kok", "delete": False}
        )
        await hass.async_block_till_done()
    if result["type"] is not FlowResultType.ABORT:
        result = await flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wake_word_recorded"
    assert result["description_placeholders"] == {"name": "Lisa", "positive": "20", "negative": "8"}
    assert len(questions) == len(wakeword.PROMPTS) and questions[0] == "Säg: Hej huset."
    sent = [str(c[1]) for c in aioclient_mock.mock_calls if "/wakeword/sample" in str(c[1]) and c[0] == "POST"]
    assert len(sent) == 28 and "kind=positive&person=person.lisa" in sent[0] and "kind=negative" in sent[-1]
    assert wakeword.active(hass) is None
    # Nothing is sent to the voice profiles while recording the wake word.
    assert not any("/voice/" in str(c[1]) and c[0] == "POST" for c in aioclient_mock.mock_calls)

    aioclient_mock.delete(f"{URL}/wakeword/samples?word=hej_huset", json={"ok": True})
    result = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "wake_word"})
    result = await flow.async_configure(result["flow_id"], {"delete": True})
    assert result["reason"] == "wake_word_deleted"


async def test_recording_the_wake_word_needs_the_brain(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    entry = await _setup(hass, {CONF_MODULES: []})
    flow = hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "wake_word"})
    assert result["reason"] == "wake_word_needs_brain"


# ------------------------------------------------------------------ THEaiBrain as an app in Home Assistant

APP_URL = "http://a0d7b954-theaibrain:8765"


def _app_found(token: str = "från-appen"):
    from homeassistant.helpers.service_info.hassio import HassioServiceInfo

    return HassioServiceInfo(
        config={"host": "a0d7b954-theaibrain", "port": 8765, "token": token},
        name="THEaiBrain",
        slug="a0d7b954_theaibrain",
        uuid="1234",
    )


async def test_the_app_becomes_the_brain(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from homeassistant.config_entries import SOURCE_HASSIO

    entry = await _setup(hass, {CONF_MODULES: []})
    brain(aioclient_mock, url=APP_URL)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_HASSIO}, data=_app_found())
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "hassio_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "brain_added"
    assert entry.options["brain_url"] == APP_URL
    assert entry.options["brain_token"] == "från-appen"
    assert entry.options[CONF_MODULES] == []
    # Told again at the app's next start: nothing to ask.
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_HASSIO}, data=_app_found())
    assert result["reason"] == "already_configured"


async def test_the_app_before_thesmarthome(hass: HomeAssistant) -> None:
    from homeassistant.config_entries import SOURCE_HASSIO

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_HASSIO}, data=_app_found())
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "house_first"


async def test_the_app_does_not_answer(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from homeassistant.config_entries import SOURCE_HASSIO

    entry = await _setup(hass, {CONF_MODULES: []})
    aioclient_mock.get(f"{APP_URL}/health", status=401)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_HASSIO}, data=_app_found())
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_token"}
    assert "brain_url" not in entry.options


# ------------------------------------------------------------------ THEaiBrain on a computer, found on the network

PC_URL = "http://192.168.1.20:8765"


def _brain_announced():
    from ipaddress import ip_address

    from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

    return ZeroconfServiceInfo(
        ip_address=ip_address("192.168.1.20"),
        ip_addresses=[ip_address("192.168.1.20")],
        hostname="mac-studio.local.",
        name="THEaiBrain mac-studio._theaibrain._tcp.local.",
        port=8765,
        type="_theaibrain._tcp.local.",
        properties={"version": "0.6.0", "id": "a1b2c3d4e5f6"},
    )


async def test_the_computer_is_found_on_the_network(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from homeassistant.config_entries import SOURCE_ZEROCONF

    entry = await _setup(hass, {CONF_MODULES: []})
    aioclient_mock.post(f"{PC_URL}/pair", json={"token": "från-datorn"})
    brain(aioclient_mock, url=PC_URL)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_brain_announced())
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "brain_found"
    assert result["description_placeholders"]["name"] == "THEaiBrain mac-studio"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert result["reason"] == "brain_added"
    assert entry.options["brain_url"] == PC_URL and entry.options["brain_token"] == "från-datorn"


async def test_pairing_closed(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from homeassistant.config_entries import SOURCE_ZEROCONF

    entry = await _setup(hass, {CONF_MODULES: []})
    aioclient_mock.post(f"{PC_URL}/pair", status=403)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_brain_announced())
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "pairing_closed"}
    assert "brain_url" not in entry.options


async def test_the_brain_in_use_moved(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """The computer got a new address: THEsmartHome follows it without asking."""
    from homeassistant.config_entries import SOURCE_ZEROCONF

    brain(aioclient_mock)
    entry = await _setup(hass)
    brain(aioclient_mock, url=PC_URL)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_brain_announced())
    await hass.async_block_till_done()
    assert result["reason"] == "already_configured"
    assert entry.options["brain_url"] == PC_URL and entry.options["brain_token"] == "hemligt"


async def test_home_assistant_writes_the_suggestion(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """With a cloud agent the brain asks, Home Assistant's AI task writes, and the brain checks the answer."""
    from homeassistant.core import SupportsResponse

    question = {"id": "q1", "system": "Du är hjärnan.", "user": "Vad ska föreslås?", "structure": {"text": {"selector": {"text": {}}}}}
    asked: list[dict] = []

    async def generate(call: ServiceCall) -> dict:
        asked.append(dict(call.data))
        return {"conversation_id": "x", "data": {"suggest": True, "text": "Släcka köket?", "entity_id": "light.kok"}}

    hass.services.async_register("ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY)
    aioclient_mock.get(f"{URL}/suggestion", json={"suggestion": None, "question": question})
    aioclient_mock.post(f"{URL}/answer", json={"suggestion": SUGGESTION})
    brain(aioclient_mock, None)
    entry = await _setup(hass, {**OPTIONS, "suggest_ai": "home_assistant", "ai_task": "ai_task.moln"})
    await hass.async_block_till_done()

    house = next(call for call in aioclient_mock.mock_calls if str(call[1]).endswith("/house"))
    assert house[2]["ai"] == "home_assistant"
    assert asked and asked[0]["entity_id"] == "ai_task.moln"
    assert asked[0]["instructions"] == "Du är hjärnan.\n\nVad ska föreslås?"
    assert asked[0]["structure"] == question["structure"]
    answer = next(call for call in aioclient_mock.mock_calls if str(call[1]).endswith("/answer"))
    assert answer[2] == {"id": "q1", "answer": {"suggest": True, "text": "Släcka köket?", "entity_id": ["light.kok"]}}
    # the brain's checked answer is shown right away
    await hass.data[DOMAIN][entry.entry_id]["brain"]._answer_question(question)
    await hass.async_block_till_done()
    assert _sensor(hass).state == SUGGESTION["text"]


async def test_the_brain_writes_by_default(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A question is left alone unless Home Assistant was chosen to write."""
    aioclient_mock.get(f"{URL}/suggestion", json={"suggestion": None, "question": {"id": "q1", "system": "s", "user": "u", "structure": {}}})
    brain(aioclient_mock, None)
    await _setup(hass)
    await hass.async_block_till_done()
    house = next(call for call in aioclient_mock.mock_calls if str(call[1]).endswith("/house"))
    assert house[2]["ai"] == "brain"
    assert not any(str(call[1]).endswith("/answer") for call in aioclient_mock.mock_calls)


async def test_thesmarthome_is_not_its_own_assistant(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from homeassistant.helpers import entity_registry as er

    brain(aioclient_mock)
    entry = await _setup(hass)
    own = er.async_get(hass).async_get_entity_id("conversation", DOMAIN, f"{entry.entry_id}-assistant")
    assert own
    flow = hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "assistant"})
    result = await flow.async_configure(
        result["flow_id"], {"agent": own, "agent_no_control": own, "suggestions": True, "speak_suggestions": False, "quiet_start": 23, "quiet_end": 6}
    )
    assert result["errors"] == {"agent": "own_agent", "agent_no_control": "own_agent"}


async def test_a_new_device_reaches_the_brain(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """New or moved entities are sent to the brain within seconds, not at the next hourly update."""
    from homeassistant.helpers import entity_registry as er

    brain(aioclient_mock)
    await _setup(hass)

    def houses() -> int:
        return sum(1 for call in aioclient_mock.mock_calls if str(call[1]).endswith("/house"))

    before = houses()
    registry = er.async_get(hass)
    registry.async_get_or_create("light", "demo", "ny_lampa", suggested_object_id="hall_tak")
    registry.async_get_or_create("light", "demo", "ny_lampa_2", suggested_object_id="hall_vagg")
    await hass.async_block_till_done()
    assert houses() == before  # waits for more
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    assert houses() == before + 1  # once for both
