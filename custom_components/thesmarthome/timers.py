"""Timers ring in the room's ceiling speakers, not on the Satellite1.

THEsmartHome's Satellite1 firmware (esphome/thesmarthome/timers.yaml) sends the
event esphome.thesmarthome_timer when a timer finishes (state "ringing", with
the timer's name) and when it is stopped (state "stopped": "Stop", the centre
button, or after 15 minutes). While it rings, THEsmartHome says that the timer
is done in the room's speakers, the same ones the answers come from, every few
seconds. If the room has no speaker (or the Satellite1 is set to answer
itself), the Satellite1 is asked to ring itself after all.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.util import slugify

from . import speakers

_LOGGER = logging.getLogger(__name__)
EVENT = "esphome.thesmarthome_timer"
RING_HERE = "thesmarthome_ring_here"  # the firmware's action: ring on the Satellite1
PAUSE = 3.0  # seconds of quiet between two reminders
LONGEST = 15 * 60  # the firmware stops a timer after 15 minutes; so do we


def message(name: str | None, language: str) -> str:
    name = (name or "").strip()
    if language.startswith("sv"):
        return f"Timern {name} är klar." if name else "Timern är klar."
    return f"The {name} timer is done." if name else "Your timer is done."


class Timers:
    """The timers that are ringing, per Satellite1."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.ringing: dict[str, asyncio.Task] = {}
        self._unsub: Callable[[], None] | None = None

    def start(self) -> Callable[[], None]:
        self._unsub = self.hass.bus.async_listen(EVENT, self._event)
        return self.stop

    @callback
    def stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        for task in self.ringing.values():
            task.cancel()
        self.ringing.clear()

    @callback
    def _event(self, event: Event) -> None:
        device_id = event.data.get("device_id")
        if not device_id:
            return
        if (task := self.ringing.pop(device_id, None)) is not None:
            task.cancel()
        if event.data.get("state") == "ringing":
            self.ringing[device_id] = self.hass.async_create_background_task(
                self._ring(device_id, event.data.get("name")), "thesmarthome timer"
            )

    async def _ring(self, device_id: str, name: str | None) -> None:
        from .conversation import satellite_entry

        device = dr.async_get(self.hass).async_get(device_id)
        satellite = satellite_entry(self.hass, device_id)
        speaker = speakers.speaker_for(self.hass, device, dict(satellite.options)) if device and satellite else None
        if device is not None and satellite is None:
            speaker = speakers.room_speaker(self.hass, device.area_id, skip_device=device.id)
        voice = speakers.voice_for(self.hass, device)
        if speaker is None or voice is None:
            await self._ring_here(device)
            return
        language = self.hass.config.language
        text = message(name, language)
        loop = asyncio.get_running_loop()
        until = loop.time() + LONGEST
        try:
            while loop.time() < until:
                if not await speakers.async_speak(self.hass, speaker, voice, text, language):
                    await self._ring_here(device)
                    return
                await asyncio.sleep(speakers.speaking_time(text) + PAUSE)
        finally:
            if self.ringing.get(device_id) is asyncio.current_task():
                self.ringing.pop(device_id, None)

    async def _ring_here(self, device: dr.DeviceEntry | None) -> None:
        """No speaker in the room: the Satellite1 rings itself."""
        service = self._service(device)
        if service is None:
            _LOGGER.warning("A timer is done, but there is no speaker in the room and the Satellite1 cannot ring")
            return
        try:
            await self.hass.services.async_call("esphome", service, {}, blocking=False)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Could not ring the timer on the Satellite1: %s", err)

    def _service(self, device: dr.DeviceEntry | None) -> str | None:
        """esphome.<node name>_thesmarthome_ring_here for this Satellite1."""
        if device is None:
            return None
        for entry_id in device.config_entries:
            entry = self.hass.config_entries.async_get_entry(entry_id)
            if entry is None or entry.domain != "esphome":
                continue
            node = entry.data.get("device_name") or ""
            service = f"{slugify(node)}_{RING_HERE}" if node else ""
            if service and self.hass.services.has_service("esphome", service):
                return service
        return None
