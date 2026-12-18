"""THEsmartHome's speech-to-text: the house's own (Whisper), plus who is speaking.

Choose "THEsmartHome" as the speech-to-text of the assistant the Satellite1s
use. The audio goes on to the speech-to-text chosen under THEsmartHome →
Configure → Assistant (Whisper), and the same audio goes to the brain on the
Mac Studio, which says whose voice it is.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterable

from homeassistant.components import stt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import voice_id, wakeword
from .brain_link import BrainError
from .const import CONF_STT
from .sensor import house_device, link

_LOGGER = logging.getLogger(__name__)
MAX_BYTES = 12 * 16000 * 2  # 12 seconds is plenty for a voice print


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([TheSmartHomeSpeechToText(entry)])


class TheSmartHomeSpeechToText(stt.SpeechToTextEntity):
    """Whisper (or the chosen speech-to-text), and who is speaking."""

    _attr_has_entity_name = True
    _attr_translation_key = "speech_to_text"

    def __init__(self, entry: ConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = f"{entry.entry_id}-stt"
        self._attr_device_info = house_device(entry)

    def _inner(self) -> stt.SpeechToTextEntity | None:
        """The speech-to-text that turns the audio into text."""
        chosen = self.entry.options.get(CONF_STT)
        candidates = [chosen] if chosen else sorted(
            (s.entity_id for s in self.hass.states.async_all("stt") if s.entity_id != self.entity_id),
            key=lambda e: (0 if "whisper" in e else 1, e),
        )
        for entity_id in candidates:
            if entity_id and entity_id != self.entity_id:
                if (inner := stt.async_get_speech_to_text_entity(self.hass, entity_id)) is not None:
                    return inner
        return None

    @property
    def available(self) -> bool:
        return self._inner() is not None

    @property
    def supported_languages(self) -> list[str]:
        inner = self._inner()
        return inner.supported_languages if inner else []

    @property
    def supported_formats(self) -> list[stt.AudioFormats]:
        inner = self._inner()
        return inner.supported_formats if inner else [stt.AudioFormats.WAV]

    @property
    def supported_codecs(self) -> list[stt.AudioCodecs]:
        inner = self._inner()
        return inner.supported_codecs if inner else [stt.AudioCodecs.PCM]

    @property
    def supported_bit_rates(self) -> list[stt.AudioBitRates]:
        inner = self._inner()
        return inner.supported_bit_rates if inner else [stt.AudioBitRates.BITRATE_16]

    @property
    def supported_sample_rates(self) -> list[stt.AudioSampleRates]:
        inner = self._inner()
        return inner.supported_sample_rates if inner else [stt.AudioSampleRates.SAMPLERATE_16000]

    @property
    def supported_channels(self) -> list[stt.AudioChannels]:
        inner = self._inner()
        return inner.supported_channels if inner else [stt.AudioChannels.CHANNEL_MONO]

    async def async_process_audio_stream(
        self, metadata: stt.SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> stt.SpeechResult:
        inner = self._inner()
        if inner is None:
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
        heard = bytearray()

        async def tee() -> AsyncIterable[bytes]:
            async for chunk in stream:
                if len(heard) < MAX_BYTES:
                    heard.extend(chunk[: MAX_BYTES - len(heard)])
                yield chunk

        result = await inner.internal_async_process_audio_stream(metadata, tee())
        usable = (
            metadata.codec == stt.AudioCodecs.PCM
            and metadata.sample_rate == stt.AudioSampleRates.SAMPLERATE_16000
            and metadata.bit_rate == stt.AudioBitRates.BITRATE_16
            and metadata.channel == stt.AudioChannels.CHANNEL_MONO
        )
        brain = link(self.hass, self.entry)
        if usable and brain is not None and heard and voice_id.enabled(self.entry):
            await self._who(brain, bytes(heard))
        return result

    async def _who(self, brain, pcm: bytes) -> None:
        if (recording := wakeword.active(self.hass)) is not None:
            await self._wake_word(brain, recording, pcm)
            return
        enrolling = self.hass.data.get("thesmarthome", {}).get("enrolling")
        try:
            if enrolling is not None:
                query = f"person={enrolling['person']}"
                if enrolling.get("session"):
                    query += f"&session={enrolling['session']}"
                answer = await brain.request_bytes("POST", f"/voice/enroll?{query}", pcm)
                if answer.get("ok"):
                    enrolling["done"] = enrolling.get("done", 0) + 1
                return
            answer = await brain.request_bytes("POST", "/voice/identify", pcm)
        except BrainError as err:
            _LOGGER.debug("Who is speaking: %s", err)
            return
        voice_id.remember(
            self.hass,
            voice_id.Speaker(answer.get("person"), float(answer.get("score") or 0), str(answer.get("utterance") or ""), time.time()),
        )

    async def _wake_word(self, brain, recording: wakeword.Recording, pcm: bytes) -> None:
        """A recording of "Hej huset", or of a word that is not it, for the training on the Mac."""
        query = f"word={wakeword.WORD}&kind={recording.kind}&person={recording.person}"
        if recording.session:
            query += f"&session={recording.session}"
        try:
            answer = await brain.request_bytes("POST", f"/wakeword/sample?{query}", pcm)
        except BrainError as err:
            _LOGGER.debug("Wake word recording: %s", err)
            return
        if answer.get("ok"):
            recording.done[recording.kind] += 1
