"""Getting to know a person, and optimising the wake word, from a wall panel.

"Lär känna Lisa" (Admin › Personer on a panel): the panel shows one sentence
at a time and asks for each one through the thesmarthome.get_to_know action.
The Satellite1 in the panel's room listens, and THEsmartHome's speech-to-text
(stt.py) sends what it heard to the brain on the Mac Studio:

    step "start"      a new session for a person: which Satellite1 listens
    step "sentence"   one sentence for the voice profile (who is speaking)
    step "wake_word"  "Hej huset" again and again for some seconds
    step "finish"     keep everything the session recorded
    step "cancel"     forget all of it: nothing is saved

Nothing is learned until "finish". A session that is stopped, or never
finished, is forgotten by the brain.

"Optimera väckningsordet" (thesmarthome.optimize_wake_word): the brain builds a
new version of "Hej huset" from everyone's recordings. The sensor
sensor.thesmarthome_wake_word says how far it has come and how long is left.
When a better version is ready it is put in the ESPHome folder and installed
on every Satellite1, at night (03:00) or at once, as the person chose.
Without a computer that can train it, the training is done in Google Colab
(colab.py): the state is "colab" until the person has started the notebook.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_point_in_time,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from . import colab, wakeword
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

SERVICE_GET_TO_KNOW = "get_to_know"
SERVICE_OPTIMIZE = "optimize_wake_word"
SIGNAL_WAKE_WORD = "thesmarthome_wake_word_changed"
SESSION = "get_to_know"  # hass.data[DOMAIN][SESSION]: the session that is going on
OPTIMIZER = "wake_word_optimizer"
TRIES = 3  # a sentence is asked for again if nothing was heard
INSTALL_AT = (3, 0)  # a new version is installed at 03:00 if not at once
MODEL_DIR = Path("esphome/thesmarthome/wake-words")
POLL = timedelta(seconds=15)


@dataclass
class Session:
    """One person getting to know the house."""

    id: str
    person: str  # the person entity, or person.<name> if there is none
    name: str
    satellite: str
    started: float = field(default_factory=time.time)


def _brain(hass: HomeAssistant):
    return next(
        (d["brain"] for d in hass.data.get(DOMAIN, {}).values() if isinstance(d, dict) and d.get("brain")), None
    )


def person_for(hass: HomeAssistant, name: str) -> str:
    """The person entity called this, so the voice profile belongs to them; else person.<name>."""
    wanted = name.strip().casefold()
    for state in hass.states.async_all("person"):
        if state.name.casefold() == wanted or state.name.casefold().split(" ")[0] == wanted:
            return state.entity_id
    return f"person.{slugify(name) or 'unknown'}"


def satellites(hass: HomeAssistant) -> list[er.RegistryEntry]:
    entities = er.async_get(hass)
    return [e for e in entities.entities.values() if e.domain == "assist_satellite" and not e.disabled]


def satellite_for(hass: HomeAssistant, area: str | None) -> str | None:
    """The voice satellite in the panel's room (by area ID or name); else the only or first one."""
    devices = dr.async_get(hass)
    found = satellites(hass)
    if area:
        areas = ar.async_get(hass)
        wanted = areas.async_get_area(area) or areas.async_get_area_by_name(area)
        if wanted is not None:
            for entry in found:
                device = devices.async_get(entry.device_id) if entry.device_id else None
                if (entry.area_id or (device.area_id if device else None)) == wanted.id:
                    return entry.entity_id
    return found[0].entity_id if found else None


async def _listen(hass: HomeAssistant, satellite: str) -> None:
    """The Satellite1 gives its sound and listens for one answer (no words of its own)."""
    await hass.services.async_call(
        "assist_satellite",
        "ask_question",
        {"entity_id": satellite, "preannounce": True},
        blocking=True,
        return_response=True,
    )


class GetToKnow:
    """The thesmarthome.get_to_know action."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    @property
    def session(self) -> Session | None:
        return self.hass.data.setdefault(DOMAIN, {}).get(SESSION)

    def _need(self, session_id: str) -> Session:
        session = self.session
        if session is None or session.id != session_id:
            raise HomeAssistantError("That session has ended")
        return session

    async def handle(self, call: ServiceCall) -> ServiceResponse:
        step = call.data["step"]
        if step == "start":
            return await self.start(call.data.get("name", ""), call.data.get("area"), call.data.get("satellite"))
        session = self._need(call.data.get("session", ""))
        if step == "sentence":
            return await self.sentence(session)
        if step == "wake_word":
            return await self.wake_word(session, float(call.data.get("seconds", 10)))
        if step == "finish":
            return await self.finish(session)
        await self.cancel(session)
        return {"ok": True}

    async def start(self, name: str, area: str | None, satellite: str | None) -> dict[str, Any]:
        brain = _brain(self.hass)
        if brain is None:
            raise HomeAssistantError("THEaiBrain is not set up")
        if not name.strip():
            raise HomeAssistantError("Whose voice? The name is missing")
        satellite = satellite or satellite_for(self.hass, area)
        if satellite is None:
            raise HomeAssistantError("There is no Satellite1 to listen with")
        if self.session is not None:
            await self.cancel(self.session)
        session = Session(uuid.uuid4().hex[:12], person_for(self.hass, name), name.strip(), satellite)
        self.hass.data[DOMAIN][SESSION] = session
        state = self.hass.states.get(satellite)
        return {"session": session.id, "satellite": satellite, "satellite_name": state.name if state else satellite}

    async def sentence(self, session: Session) -> dict[str, Any]:
        """One sentence read aloud: added to the voice profile when the session is finished."""
        enrolling = {"person": session.person, "done": 0, "session": session.id}
        self.hass.data[DOMAIN]["enrolling"] = enrolling
        try:
            for _ in range(TRIES):
                try:
                    await _listen(self.hass, session.satellite)
                except Exception as err:  # noqa: BLE001 - nothing heard, ask again
                    _LOGGER.debug("No answer: %s", err)
                if enrolling["done"]:
                    break
        finally:
            self.hass.data[DOMAIN].pop("enrolling", None)
        return {"heard": enrolling["done"] > 0}

    async def wake_word(self, session: Session, seconds: float) -> dict[str, Any]:
        """ "Hej huset" said again and again, for a number of seconds."""
        recording = wakeword.Recording(session.person, session=session.id)
        self.hass.data[DOMAIN][wakeword.ACTIVE] = recording
        until = time.monotonic() + max(2.0, min(seconds, 60.0))
        try:
            while time.monotonic() < until:
                try:
                    await asyncio.wait_for(_listen(self.hass, session.satellite), timeout=until - time.monotonic() + 5)
                except Exception as err:  # noqa: BLE001 - silence or time is up
                    _LOGGER.debug("Wake word: %s", err)
        finally:
            self.hass.data[DOMAIN].pop(wakeword.ACTIVE, None)
        return {"heard": recording.done[wakeword.POSITIVE]}

    async def finish(self, session: Session) -> dict[str, Any]:
        brain = _brain(self.hass)
        self.hass.data[DOMAIN].pop(SESSION, None)
        if brain is None:
            raise HomeAssistantError("THEaiBrain is not set up")
        answer = await brain.request("POST", f"/session/{session.id}/commit")
        await brain.update_voice_issues()
        return {"ok": True, "phrases": answer.get("phrases", 0), "recordings": answer.get("recordings", 0)}

    async def cancel(self, session: Session) -> None:
        self.hass.data[DOMAIN].pop(SESSION, None)
        brain = _brain(self.hass)
        if brain is not None:
            try:
                await brain.request("DELETE", f"/session/{session.id}")
            except HomeAssistantError as err:
                _LOGGER.warning("Could not forget the session: %s", err)


class WakeWordOptimizer:
    """Follows the brain's build of a new "Hej huset" and installs it on the Satellite1s."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.status: dict[str, Any] = {"state": "idle"}
        self.install_at: datetime | None = None
        self._unpoll = None
        self._uninstall = None
        self._installing: asyncio.Task | None = None

    @callback
    def changed(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_WAKE_WORD)

    async def start(self, when: str) -> dict[str, Any]:
        brain = _brain(self.hass)
        if brain is None:
            raise HomeAssistantError("THEaiBrain is not set up")
        self.status = await brain.request("POST", "/wakeword/optimize", {"word": wakeword.WORD, "when": when})
        if self.status.get("state") == "colab" and self.status.get("ticket"):
            colab.notify(self.hass, self.status["ticket"], wakeword.WORD)
        self._follow()
        self.changed()
        return _public(self.status)

    async def refresh(self) -> None:
        """The notebook said how far it has come."""
        brain = _brain(self.hass)
        if brain is not None:
            try:
                self.status = await brain.request("GET", f"/wakeword/optimize?word={wakeword.WORD}")
            except HomeAssistantError:
                return
        self.changed()

    async def colab_finished(self, status: dict[str, Any]) -> None:
        """The notebook sent back a new version."""
        self.status = status
        brain = _brain(self.hass)
        if brain is not None and status.get("state") == "done" and status.get("improved"):
            await self._ready(brain, status.get("when", "night"))
        self.changed()

    @callback
    def _follow(self) -> None:
        if self._unpoll is None:
            self._unpoll = async_track_time_interval(self.hass, self._poll, POLL)

    async def resume(self) -> None:
        """After a restart: is a build going on?"""
        brain = _brain(self.hass)
        if brain is None:
            return
        try:
            self.status = await brain.request("GET", f"/wakeword/optimize?word={wakeword.WORD}")
        except HomeAssistantError:
            return
        if self.status.get("state") in ACTIVE:
            self._follow()
        self.changed()

    async def _poll(self, _now: Any = None) -> None:
        brain = _brain(self.hass)
        if brain is None:
            return
        try:
            status = await brain.request("GET", f"/wakeword/optimize?word={wakeword.WORD}")
        except HomeAssistantError:
            return
        was = self.status.get("state")
        self.status = status
        if status.get("state") not in ACTIVE:
            if self._unpoll is not None:
                self._unpoll()
                self._unpoll = None
            # A Colab training is finished through colab_finished, when the notebook sends the model.
            if was == "running" and status.get("state") == "done" and status.get("improved") and not status.get("colab"):
                await self._ready(brain, status.get("when", "night"))
            if status.get("state") == "failed":
                colab.dismiss(self.hass)
        self.changed()

    async def _ready(self, brain, when: str) -> None:
        """A better version: put it where ESPHome reads it, and install it now or at 03:00."""
        folder = Path(self.hass.config.config_dir) / MODEL_DIR
        for kind in ("json", "tflite"):
            data = await brain.request_file(f"/wakeword/model?word={wakeword.WORD}&file={kind}")
            await self.hass.async_add_executor_job(_write, folder / f"{wakeword.WORD}.{kind}", data)
        if when == "now":
            self._install()
            return
        now = dt_util.now()
        at = now.replace(hour=INSTALL_AT[0], minute=INSTALL_AT[1], second=0, microsecond=0)
        if at <= now:
            at += timedelta(days=1)
        self.install_at = at
        if self._uninstall is not None:
            self._uninstall()
        self._uninstall = async_track_point_in_time(self.hass, self._at_night, at)

    @callback
    def _at_night(self, _now: Any) -> None:
        self._uninstall = None
        self._install()

    @callback
    def _install(self) -> None:
        self.install_at = None
        if self._installing is None or self._installing.done():
            self._installing = self.hass.async_create_task(install_on_satellites(self.hass))
        self.changed()

    @callback
    def stop(self) -> None:
        for unsub in (self._unpoll, self._uninstall):
            if unsub is not None:
                unsub()
        self._unpoll = self._uninstall = None


ACTIVE = ("running", "colab")  # states in which the brain is asked how far it has come


def _public(status: dict[str, Any]) -> dict[str, Any]:
    """The status without the Colab ticket, for the panels."""
    return {k: v for k, v in status.items() if k != "ticket"}


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def firmware_updates(hass: HomeAssistant) -> list[str]:
    """The ESPHome firmware updates of the devices that have a voice satellite."""
    entities = er.async_get(hass)
    devices = {e.device_id for e in satellites(hass) if e.device_id}
    return sorted(
        e.entity_id
        for e in entities.entities.values()
        if e.domain == "update" and e.platform == "esphome" and e.device_id in devices and not e.disabled
    )


async def install_on_satellites(hass: HomeAssistant) -> None:
    """Build and install the firmware on each Satellite1, one at a time, so the others keep listening."""
    for entity_id in firmware_updates(hass):
        try:
            await hass.services.async_call("update", "install", {"entity_id": entity_id}, blocking=True)
        except Exception as err:  # noqa: BLE001 - one that fails must not stop the others
            _LOGGER.warning("Could not update %s: %s", entity_id, err)


def optimizer(hass: HomeAssistant) -> WakeWordOptimizer:
    data = hass.data.setdefault(DOMAIN, {})
    if OPTIMIZER not in data:
        data[OPTIMIZER] = WakeWordOptimizer(hass)
    return data[OPTIMIZER]


@callback
def register(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_GET_TO_KNOW):
        return
    handler = GetToKnow(hass)
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_TO_KNOW,
        handler.handle,
        schema=vol.Schema(
            {
                vol.Required("step"): vol.In(["start", "sentence", "wake_word", "finish", "cancel"]),
                vol.Optional("name"): str,
                vol.Optional("area"): vol.Any(str, None),
                vol.Optional("satellite"): str,
                vol.Optional("session"): str,
                vol.Optional("seconds"): vol.Coerce(float),
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def optimize(call: ServiceCall) -> ServiceResponse:
        return await optimizer(hass).start(call.data.get("when", "night"))

    hass.services.async_register(
        DOMAIN,
        SERVICE_OPTIMIZE,
        optimize,
        schema=vol.Schema({vol.Optional("when", default="night"): vol.In(["night", "now"])}),
        supports_response=SupportsResponse.OPTIONAL,
    )
