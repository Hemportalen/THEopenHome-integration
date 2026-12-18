"""Getting to know a person from a panel, and optimising the wake word."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components import stt
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.thesmarthome import get_to_know
from custom_components.thesmarthome.const import DOMAIN

from .test_brain_link import OPTIONS, URL, _setup, brain


def _satellite(hass: HomeAssistant, name: str, area: str | None) -> str:
    """A Satellite1 (an ESPHome device with a voice satellite and a firmware update) in a room."""
    other = MockConfigEntry(domain="esphome")
    other.add_to_hass(hass)
    area_id = ar.async_get(hass).async_get_or_create(area).id if area else None
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("esphome", name)}, name=name
    )
    if area_id:
        dr.async_get(hass).async_update_device(device.id, area_id=area_id)
    entities = er.async_get(hass)
    sat = entities.async_get_or_create("assist_satellite", "esphome", f"{name}-sat", suggested_object_id=name, device_id=device.id)
    entities.async_get_or_create("update", "esphome", f"{name}-fw", suggested_object_id=f"{name}_firmware", device_id=device.id)
    return sat.entity_id


async def _speech_to_text(hass: HomeAssistant, entry):
    """THEsmartHome's speech-to-text, with Whisper inside it."""
    inner = MagicMock()
    inner.supported_languages = ["sv"]

    async def whisper(metadata, stream):
        async for _chunk in stream:
            pass
        return stt.SpeechResult("hej huset", stt.SpeechResultState.SUCCESS)

    inner.internal_async_process_audio_stream = AsyncMock(side_effect=whisper)
    entity = hass.data["stt"].get_entity(er.async_get(hass).async_get_entity_id("stt", DOMAIN, f"{entry.entry_id}-stt"))
    return entity, inner


async def test_getting_to_know_lisa(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    hass.states.async_set("person.lisa", "home", {"friendly_name": "Lisa"})
    brain(aioclient_mock, None)
    aioclient_mock.post(f"{URL}/voice/enroll", json={"ok": True, "samples": 1})
    aioclient_mock.post(f"{URL}/wakeword/sample", json={"ok": True, "file": "x.wav"})
    entry = await _setup(hass, {**OPTIONS, "stt": "stt.whisper"})
    kitchen = _satellite(hass, "satellite_kok", "Kök")
    _satellite(hass, "satellite_hall", "Hall")
    entity, inner = await _speech_to_text(hass, entry)
    metadata = stt.SpeechMetadata(
        language="sv",
        format=stt.AudioFormats.WAV,
        codec=stt.AudioCodecs.PCM,
        bit_rate=stt.AudioBitRates.BITRATE_16,
        sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
        channel=stt.AudioChannels.CHANNEL_MONO,
    )
    asked: list[str] = []

    async def ask(call: ServiceCall):
        """The Satellite1 listens; what it hears goes through THEsmartHome's speech-to-text."""
        asked.append(call.data["entity_id"])
        assert "question" not in call.data

        async def audio():
            yield b"\x01\x00" * 16000

        await entity.async_process_audio_stream(metadata, audio())
        return {"sentence": "hej huset"}

    hass.services.async_register("assist_satellite", "ask_question", ask, supports_response=SupportsResponse.ONLY)

    async def step(**data):
        return await hass.services.async_call(DOMAIN, "get_to_know", data, blocking=True, return_response=True)

    with patch("custom_components.thesmarthome.stt.stt.async_get_speech_to_text_entity", return_value=inner):
        started = await step(step="start", name="Lisa", area="kok")
        assert started["satellite"] == kitchen
        session = started["session"]
        assert (await step(step="sentence", session=session)) == {"heard": True}
        heard = await step(step="wake_word", session=session, seconds=2)
        assert heard["heard"] >= 1
        aioclient_mock.post(f"{URL}/session/{session}/commit", json={"ok": True, "phrases": 1, "recordings": heard["heard"]})
        done = await step(step="finish", session=session)
    assert done["ok"] and done["phrases"] == 1
    assert set(asked) == {kitchen}
    posts = [str(c[1]) for c in aioclient_mock.mock_calls if c[0] == "POST"]
    enroll = [u for u in posts if "/voice/enroll" in u]
    sample = [u for u in posts if "/wakeword/sample" in u]
    assert enroll and f"person=person.lisa&session={session}" in enroll[0]
    assert sample and f"session={session}" in sample[0] and "kind=positive" in sample[0]
    # The session is over.
    with pytest.raises(HomeAssistantError):
        await step(step="sentence", session=session)


async def test_stopping_saves_nothing(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    brain(aioclient_mock, None)
    await _setup(hass)
    _satellite(hass, "satellite_kok", None)
    started = await hass.services.async_call(
        DOMAIN, "get_to_know", {"step": "start", "name": "Erik"}, blocking=True, return_response=True
    )
    aioclient_mock.delete(f"{URL}/session/{started['session']}", json={"ok": True})
    await hass.services.async_call(DOMAIN, "get_to_know", {"step": "cancel", "session": started["session"]}, blocking=True)
    assert any(c[0] == "DELETE" and f"/session/{started['session']}" in str(c[1]) for c in aioclient_mock.mock_calls)
    assert get_to_know.GetToKnow(hass).session is None
    # Erik has no person entity: his voice profile is person.erik.
    assert get_to_know.person_for(hass, "Erik") == "person.erik"


async def test_getting_to_know_needs_the_brain_and_a_satellite(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    brain(aioclient_mock, None)
    await _setup(hass)
    with pytest.raises(HomeAssistantError, match="Satellite1"):
        await hass.services.async_call(DOMAIN, "get_to_know", {"step": "start", "name": "Lisa"}, blocking=True, return_response=True)


async def test_optimising_the_wake_word(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    brain(aioclient_mock, None)
    await _setup(hass)
    _satellite(hass, "satellite_kok", "Kök")
    aioclient_mock.post(f"{URL}/wakeword/optimize", json={"state": "running", "when": "now", "progress": 0.0, "remaining": 693})
    await hass.services.async_call(DOMAIN, "optimize_wake_word", {"when": "now"}, blocking=True, return_response=True)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.thesmarthome_wake_word")
    assert state.state == "running" and state.attributes["remaining"] == 693

    aioclient_mock.clear_requests()
    aioclient_mock.get(
        f"{URL}/wakeword/optimize?word=hej_huset", json={"state": "done", "when": "now", "improved": True, "version": 2}
    )
    brain(aioclient_mock, None)
    aioclient_mock.get(f"{URL}/wakeword/model?word=hej_huset&file=json", text="{}")
    aioclient_mock.get(f"{URL}/wakeword/model?word=hej_huset&file=tflite", content=b"model")
    installed: list[str] = []

    async def install(call: ServiceCall) -> None:
        installed.append(call.data["entity_id"])

    hass.services.async_register("update", "install", install)
    await get_to_know.optimizer(hass)._poll()
    await hass.async_block_till_done()
    folder = Path(hass.config.config_dir) / "esphome" / "thesmarthome" / "wake-words"
    assert (folder / "hej_huset.tflite").read_bytes() == b"model"
    assert installed == ["update.satellite_kok_firmware"]
    state = hass.states.get("sensor.thesmarthome_wake_word")
    assert state.state == "done" and state.attributes["version"] == 2


async def test_a_new_version_waits_for_the_night(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    brain(aioclient_mock, None)
    await _setup(hass)
    tracker = get_to_know.optimizer(hass)
    tracker.status = {"state": "running"}
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        f"{URL}/wakeword/optimize?word=hej_huset", json={"state": "done", "when": "night", "improved": True, "version": 1}
    )
    brain(aioclient_mock, None)
    aioclient_mock.get(f"{URL}/wakeword/model?word=hej_huset&file=json", text="{}")
    aioclient_mock.get(f"{URL}/wakeword/model?word=hej_huset&file=tflite", content=b"model")
    with patch.object(get_to_know, "install_on_satellites", AsyncMock()) as install:
        await tracker._poll()
        await hass.async_block_till_done()
        assert tracker.install_at is not None and tracker.install_at.hour == 3
        install.assert_not_called()
        state = hass.states.get("sensor.thesmarthome_wake_word")
        assert state.attributes["install_at"].startswith(tracker.install_at.date().isoformat())


# ------------------------------------------------------------------ training in Google Colab

TICKET = "en-hemlig-biljett-som-ar-lang-nog"


async def test_training_in_colab(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, hass_client_no_auth) -> None:
    from custom_components.thesmarthome import colab

    hass.config.external_url = "https://hus.example.com"
    brain(aioclient_mock, None)
    await _setup(hass)
    _satellite(hass, "satellite_kok", "Kök")
    aioclient_mock.post(
        f"{URL}/wakeword/optimize", json={"state": "colab", "word": "hej_huset", "when": "now", "ticket": TICKET}
    )
    with patch.object(colab.persistent_notification, "async_create") as notify:
        response = await hass.services.async_call(DOMAIN, "optimize_wake_word", {"when": "now"}, blocking=True, return_response=True)
    assert "ticket" not in response
    message = notify.call_args[0][1]
    assert colab.NOTEBOOK in message
    assert colab.code("https://hus.example.com", TICKET, "hej_huset") in message
    assert hass.states.get("sensor.thesmarthome_wake_word").state == "colab"

    client = await hass_client_no_auth()
    assert (await client.get("/api/thesmarthome/colab/package?ticket=fel")).status == 403
    assert (await client.get(f"/api/thesmarthome/colab/nothing?ticket={TICKET}")).status == 404
    query = f"word=hej_huset&ticket={TICKET}"
    aioclient_mock.get(f"{URL}/wakeword/colab/package?{query}", content=b"PK-zip")
    response = await client.get(f"/api/thesmarthome/colab/package?ticket={TICKET}")
    assert response.status == 200 and await response.read() == b"PK-zip"

    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{URL}/wakeword/colab/progress?{query}", json={"ok": True})
    aioclient_mock.get(f"{URL}/wakeword/optimize?word=hej_huset", json={"state": "running", "progress": 0.4, "remaining": 1200, "ticket": TICKET, "word": "hej_huset"})
    assert (await client.post(f"/api/thesmarthome/colab/progress?ticket={TICKET}", json={"progress": 0.4})).status == 200
    assert hass.states.get("sensor.thesmarthome_wake_word").state == "running"

    aioclient_mock.post(
        f"{URL}/wakeword/colab/result?{query}", json={"state": "done", "when": "now", "improved": True, "version": 3, "colab": True}
    )
    aioclient_mock.get(f"{URL}/wakeword/model?word=hej_huset&file=json", text="{}")
    aioclient_mock.get(f"{URL}/wakeword/model?word=hej_huset&file=tflite", content=b"model")
    with patch.object(get_to_know, "install_on_satellites", AsyncMock()) as install, patch.object(colab.persistent_notification, "async_dismiss") as dismiss:
        response = await client.post(f"/api/thesmarthome/colab/result?ticket={TICKET}", data=b"PK-model")
        assert response.status == 200
        assert (await response.json()) == {"ok": True, "improved": True, "version": 3}
        await hass.async_block_till_done()
        install.assert_called_once()
        dismiss.assert_called_once()
    folder = Path(hass.config.config_dir) / "esphome" / "thesmarthome" / "wake-words"
    assert (folder / "hej_huset.tflite").read_bytes() == b"model"
    state = hass.states.get("sensor.thesmarthome_wake_word")
    assert state.state == "done" and state.attributes["version"] == 3
    # The ticket is used up.
    assert (await client.get(f"/api/thesmarthome/colab/package?ticket={TICKET}")).status == 403


async def test_colab_needs_an_address_on_the_internet(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from custom_components.thesmarthome import colab

    brain(aioclient_mock, None)
    await _setup(hass)
    aioclient_mock.post(f"{URL}/wakeword/optimize", json={"state": "colab", "word": "hej_huset", "ticket": TICKET})
    with patch.object(colab.persistent_notification, "async_create") as notify:
        await hass.services.async_call(DOMAIN, "optimize_wake_word", {"when": "night"}, blocking=True, return_response=True)
    assert "Home Assistant Cloud" in notify.call_args[0][1]
    assert TICKET not in notify.call_args[0][1]
