"""The link to THEsmartHome's brain on the Mac Studio.

Home Assistant does as little as possible here: it sends the brain the state
changes of the things that make up the house's habits (batched every 30
seconds), asks for the one suggestion every 30 seconds, and carries out the
answer: the action, or a new automation. Counting habits and writing the
suggestion with Ollama happens on the Mac.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import aiohttp
import voluptuous as vol
import yaml

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.start import async_at_started

from . import speakers
from .const import (
    AI_BRAIN,
    AI_HOME_ASSISTANT,
    CONF_AI_TASK,
    CONF_BRAIN_TOKEN,
    CONF_BRAIN_URL,
    CONF_NEW_OWNER_SINCE,
    CONF_QUIET_END,
    CONF_QUIET_START,
    CONF_SPEAK_SUGGESTIONS,
    CONF_SUGGEST_AI,
    CONF_SUGGESTIONS,
    DOMAIN,
    ISSUE_ENROLL,
)

_LOGGER = logging.getLogger(__name__)

SIGNAL_SUGGESTION = f"{DOMAIN}_suggestion"
SEND_EVERY = timedelta(seconds=30)
ASK_EVERY = timedelta(seconds=30)
HOUSE_EVERY = timedelta(hours=1)
HOUSE_SOON = 10  # seconds after the last new or moved entity
HISTORY_DAYS = 28
TIMEOUT = aiohttp.ClientTimeout(total=20)

# The things that make up the house's habits.
DOMAINS = {"light", "switch", "fan", "media_player", "cover", "lock", "climate", "scene", "input_boolean", "person"}
SENSOR_CLASSES = {"occupancy", "presence", "motion", "door", "window", "garage_door", "opening"}
# THEsmartHome's own entities that describe the house, by role: (domain, unique ID or entity ID).
ROLES: dict[str, tuple[str, str]] = {
    "house_mode": ("input_select", "input_select.thesmarthome_house_mode"),
    "electricity_price": ("sensor", "thesmarthome_electricity_price"),
    "electricity_cheap": ("binary_sensor", "thesmarthome_electricity_cheap"),
    "outdoor_temperature": ("sensor", "thesmarthome_outdoor_temperature"),
    "outdoor_raining": ("binary_sensor", "thesmarthome_outdoor_raining"),
    "open_windows": ("sensor", "thesmarthome_open_windows"),
    "garage_or_gate_open": ("binary_sensor", "thesmarthome_garage_or_gate_open"),
}
ROLE_ATTRIBUTES = {"electricity_price": ("level",), "weather": ("temperature",)}

# What a suggestion may do. Opening, unlocking and disarming are never allowed.
ALLOWED_SERVICES = {
    "light": {"turn_on", "turn_off"},
    "switch": {"turn_on", "turn_off"},
    "fan": {"turn_on", "turn_off"},
    "input_boolean": {"turn_on", "turn_off"},
    "media_player": {"turn_off", "media_pause", "media_stop"},
    "cover": {"close_cover"},
    "lock": {"lock"},
    "climate": {"turn_off"},
    "scene": {"turn_on"},
}
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class BrainError(HomeAssistantError):
    """The brain could not be reached or said no."""


def check_action(hass: HomeAssistant, action: dict[str, Any] | None) -> tuple[str, str, list[str]]:
    """(domain, service, entity_ids) if the action may be carried out; raises otherwise."""
    if not action:
        raise BrainError("The suggestion has no action")
    service = str(action.get("service", ""))
    domain, _, name = service.partition(".")
    targets = [str(e) for e in action.get("entity_id") or []]
    if name not in ALLOWED_SERVICES.get(domain, set()):
        raise BrainError(f"{service} is not allowed from a suggestion")
    if not targets:
        raise BrainError("The suggestion names no entity")
    from homeassistant.components.homeassistant.exposed_entities import async_should_expose

    for entity_id in targets:
        if entity_id.split(".", 1)[0] != domain:
            raise BrainError(f"{service} cannot be used on {entity_id}")
        if hass.states.get(entity_id) is None:
            raise BrainError(f"{entity_id} does not exist")
        if not async_should_expose(hass, "conversation", entity_id):
            raise BrainError(f"{entity_id} is not exposed to the assistant")
    return domain, name, targets


def automation_config(hass: HomeAssistant, automation: dict[str, Any], language: str) -> dict[str, Any]:
    """The automation a suggestion asks for, checked like an action."""
    domain, service, targets = check_action(hass, automation.get("action"))
    at = str(automation.get("time", ""))
    parts = at.split(":")
    if len(parts) < 2 or not all(p.isdigit() for p in parts) or not (0 <= int(parts[0]) < 24 and 0 <= int(parts[1]) < 60):
        raise BrainError(f"Not a time: {at}")
    weekdays = [d for d in automation.get("weekdays") or [] if d in WEEKDAYS] or WEEKDAYS
    sv = language.startswith("sv")
    return {
        "id": uuid.uuid4().hex,
        "alias": str(automation.get("alias") or "THEsmartHome")[:100],
        "description": "Skapad av THEsmartHome efter ett förslag som ni sa ja till."
        if sv
        else "Created by THEsmartHome from a suggestion you said yes to.",
        "triggers": [{"trigger": "time", "at": f"{int(parts[0]):02d}:{int(parts[1]):02d}:00", "weekday": weekdays}],
        "conditions": [],
        "actions": [{"action": f"{domain}.{service}", "target": {"entity_id": targets}}],
        "mode": "single",
    }


def _append_automation(path: Path, config: dict[str, Any]) -> None:
    """Add the automation to automations.yaml, the file the automation editor uses."""
    current: list[Any] = []
    if path.exists():
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        if loaded is None:
            loaded = []
        if not isinstance(loaded, list):
            raise BrainError("automations.yaml is not a list")
        current = loaded
    current.append(config)
    path.write_text(yaml.safe_dump(current, allow_unicode=True, sort_keys=False), encoding="utf-8")


class BrainLink:
    """Sends the house to the brain and keeps its suggestion."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.url = str(entry.options[CONF_BRAIN_URL]).rstrip("/")
        self.token = str(entry.options.get(CONF_BRAIN_TOKEN, ""))
        self.suggestion: dict[str, Any] | None = None
        self.online = False
        self._queue: list[list[Any]] = []
        self._watched: set[str] = set()
        self._unsubs: list[Callable[[], None]] = []
        self._history_task: asyncio.Task | None = None
        self._house_later: Callable[[], None] | None = None  # a new or moved entity: the house is sent soon
        self._answering = False  # asking Home Assistant's AI task for the brain

    # -------------------------------------------------------------- talking to the brain

    async def request(self, method: str, path: str, json: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.hass.is_stopping:
            # The shared session closes during the stop; asking now only fills the log.
            raise BrainError("Home Assistant is stopping")
        session = async_get_clientsession(self.hass)
        try:
            async with session.request(
                method, f"{self.url}{path}", json=json, headers={"Authorization": f"Bearer {self.token}"}, timeout=TIMEOUT
            ) as response:
                if response.status == 401:
                    raise BrainError("The brain does not accept the token")
                response.raise_for_status()
                data = await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            self._set_online(False)
            raise BrainError(f"The brain on {self.url} does not answer: {err}") from err
        self._set_online(True)
        return data

    async def request_bytes(self, method: str, path: str, body: bytes) -> dict[str, Any]:
        """Send audio (16 kHz 16-bit mono PCM) to the brain."""
        if self.hass.is_stopping:
            raise BrainError("Home Assistant is stopping")
        session = async_get_clientsession(self.hass)
        try:
            async with session.request(
                method,
                f"{self.url}{path}",
                data=body,
                headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/octet-stream"},
                timeout=TIMEOUT,
            ) as response:
                response.raise_for_status()
                return await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise BrainError(f"The brain on {self.url} does not answer: {err}") from err

    async def request_file(self, path: str) -> bytes:
        """A file from the brain, such as a new version of the wake word."""
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(
                f"{self.url}{path}", headers={"Authorization": f"Bearer {self.token}"}, timeout=TIMEOUT
            ) as response:
                response.raise_for_status()
                return await response.read()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise BrainError(f"The brain on {self.url} does not answer: {err}") from err

    def _set_online(self, online: bool) -> None:
        if online != self.online:
            self.online = online
            async_dispatcher_send(self.hass, SIGNAL_SUGGESTION)

    # -------------------------------------------------------------- start and stop

    async def async_start(self) -> None:
        self._unsubs.append(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._state_changed))
        self._unsubs.append(async_track_time_interval(self.hass, self._send_events, SEND_EVERY))
        self._unsubs.append(async_track_time_interval(self.hass, self._ask, ASK_EVERY))
        self._unsubs.append(async_track_time_interval(self.hass, self._send_house, HOUSE_EVERY))
        self._unsubs.append(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_updated))
        self.entry.async_create_background_task(self.hass, self._first_contact(), "thesmarthome brain")
        # Other integrations' entities may come after THEsmartHome: send the whole house once Home Assistant runs.
        self._unsubs.append(async_at_started(self.hass, self._started))

    @callback
    def _started(self, _hass: HomeAssistant) -> None:
        self.entry.async_create_background_task(self.hass, self._send_house(), "thesmarthome house")

    @callback
    def _send_house_soon(self) -> None:
        """Entities were added, removed or moved: send the house in a little while, once for all of them."""
        if self._house_later is not None:
            self._house_later()

        @callback
        def send(_now: Any) -> None:
            self._house_later = None
            self.entry.async_create_background_task(self.hass, self._send_house(), "thesmarthome house")

        self._house_later = async_call_later(self.hass, HOUSE_SOON, send)

    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._house_later is not None:
            self._house_later()
            self._house_later = None
        if self._history_task:
            self._history_task.cancel()

    async def _first_contact(self) -> None:
        try:
            await self._send_house()
            health = await self.request("GET", "/health")
        except BrainError as err:
            _LOGGER.warning("%s", err)
            return
        await self.update_voice_issues()
        if float(health.get("days", 0)) < 7:
            self._history_task = self.entry.async_create_background_task(self.hass, self._send_history(), "thesmarthome history")
        await self._ask()

    # -------------------------------------------------------------- voices

    @callback
    def _registry_updated(self, event: Event) -> None:
        """A new person: ask for their voice. A new, removed or moved entity: the brain gets the house again."""
        action = event.data.get("action")
        if action in ("create", "remove") and str(event.data.get("entity_id", "")).startswith("person."):
            self.entry.async_create_background_task(self.hass, self.update_voice_issues(), "thesmarthome voices")
        changes = event.data.get("changes") or {}
        if action in ("create", "remove") or (action == "update" and {"area_id", "device_id", "name", "entity_id", "options"} & set(changes)):
            self._send_house_soon()

    async def update_voice_issues(self) -> None:
        """A notice for every person whose voice the brain does not know yet."""
        from . import voice_id

        if not voice_id.enabled(self.entry):
            for issue_id in [i for i in ir.async_get(self.hass).issues if i[0] == DOMAIN and i[1].startswith(f"{ISSUE_ENROLL}_")]:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id[1])
            return
        try:
            data = await self.request("GET", "/voice/profiles")
        except BrainError:
            return
        known = {p["person"] for p in data.get("profiles", [])}
        people = {s.entity_id: s.name for s in self.hass.states.async_all("person")}
        registry = ir.async_get(self.hass)
        for issue_id, issue in list(registry.issues.items()):
            if issue_id[0] == DOMAIN and issue_id[1].startswith(f"{ISSUE_ENROLL}_"):
                person = f"person.{issue_id[1].removeprefix(f'{ISSUE_ENROLL}_')}"
                if person not in people or person in known:
                    ir.async_delete_issue(self.hass, DOMAIN, issue_id[1])
        for person, name in people.items():
            if person in known:
                continue
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"{ISSUE_ENROLL}_{person.split('.', 1)[1]}",
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_ENROLL,
                translation_placeholders={"name": name},
                data={"person": person},
            )

    async def async_forget_voices(self) -> None:
        """A new owner: forget every voice."""
        await self.request("DELETE", "/voice/profiles")
        await self.update_voice_issues()

    async def async_forget_memory(self) -> None:
        """A new owner: forget the history, habits and suggestions."""
        await self.request("DELETE", "/memory")

    # -------------------------------------------------------------- the house

    def catalog(self) -> list[dict[str, Any]]:
        """The entities the brain learns from, with name, room and role."""
        entities = er.async_get(self.hass)
        devices = dr.async_get(self.hass)
        areas = ar.async_get(self.hass)
        from homeassistant.components.homeassistant.exposed_entities import async_should_expose

        roles: dict[str, str] = {}
        for role, (domain, ref) in ROLES.items():
            entity_id = ref if "." in ref else entities.async_get_entity_id(domain, "template", ref)
            if entity_id and self.hass.states.get(entity_id) is not None:
                roles[entity_id] = role
        weather = sorted(s.entity_id for s in self.hass.states.async_all("weather"))
        if weather:
            roles[weather[0]] = "weather"
        alarm = sorted(s.entity_id for s in self.hass.states.async_all("alarm_control_panel"))
        if alarm:
            roles[alarm[0]] = "alarm"

        found: list[dict[str, Any]] = []
        for state in self.hass.states.async_all():
            entity_id = state.entity_id
            domain = state.domain
            device_class = state.attributes.get("device_class")
            if not (
                domain in DOMAINS
                or (domain == "binary_sensor" and device_class in SENSOR_CLASSES)
                or entity_id in roles
            ):
                continue
            entry = entities.async_get(entity_id)
            if entry is not None and (entry.hidden_by or entry.entity_category):
                continue
            area_id = entry.area_id if entry else None
            if area_id is None and entry and entry.device_id:
                device = devices.async_get(entry.device_id)
                area_id = device.area_id if device else None
            area = areas.async_get_area(area_id) if area_id else None
            found.append(
                {
                    "entity_id": entity_id,
                    "name": state.name,
                    "area": area.name if area else None,
                    "device_class": device_class,
                    "role": roles.get(entity_id),
                    "exposed": async_should_expose(self.hass, "conversation", entity_id),
                }
            )
        return found

    async def _send_house(self, _now: Any = None) -> None:
        catalog = self.catalog()
        self._watched = {e["entity_id"] for e in catalog}
        states: dict[str, Any] = {}
        for item in catalog:
            state = self.hass.states.get(item["entity_id"])
            if state is None:
                continue
            value: dict[str, Any] = {"s": state.state}
            keep = ROLE_ATTRIBUTES.get(item.get("role") or "", ())
            if keep:
                value["a"] = {k: state.attributes[k] for k in keep if k in state.attributes}
            states[item["entity_id"]] = value
        options = self.entry.options
        try:
            await self.request(
                "POST",
                "/house",
                {
                    "entities": catalog,
                    "states": states,
                    "time_zone": self.hass.config.time_zone,
                    "language": self.hass.config.language,
                    "quiet_start": int(options.get(CONF_QUIET_START, 23)),
                    "quiet_end": int(options.get(CONF_QUIET_END, 6)),
                    "paused": not options.get(CONF_SUGGESTIONS, True),
                    "ai": options.get(CONF_SUGGEST_AI, AI_BRAIN),
                },
            )
        except BrainError as err:
            _LOGGER.debug("%s", err)
        from . import voice_id

        await voice_id.async_sync_pipelines(self.hass, self.entry)  # a new assistant gets it too

    @callback
    def _state_changed(self, event: Event) -> None:
        new = event.data.get("new_state")
        if new is None or new.entity_id not in self._watched:
            return
        old = event.data.get("old_state")
        if old is not None and old.state == new.state:
            return  # only attributes changed
        self._queue.append([new.last_changed.timestamp(), new.entity_id, new.state])

    async def _send_events(self, _now: Any = None) -> None:
        if not self._queue:
            return
        events, self._queue = self._queue, []
        try:
            await self.request("POST", "/events", {"events": events})
        except BrainError:
            self._queue = (events + self._queue)[-5000:]  # keep them for the next try

    async def _send_history(self) -> None:
        """Once: the last four weeks from Home Assistant's history, a day at a time, so the brain can start."""
        try:
            from homeassistant.components.recorder import get_instance, history
        except ImportError:
            return
        if "recorder" not in self.hass.config.components:
            return
        import homeassistant.util.dt as dt_util

        entity_ids = sorted(self._watched)
        if not entity_ids:
            return
        end = dt_util.utcnow()
        # After a new owner, only what happened since: the old owner's habits are not learned again.
        since = self.entry.options.get(CONF_NEW_OWNER_SINCE)
        first = dt_util.utc_from_timestamp(since) if since else None
        for day in range(HISTORY_DAYS, 0, -1):
            start = end - timedelta(days=day)
            stop = start + timedelta(days=1)
            if first is not None:
                if stop <= first:
                    continue
                start = max(start, first)
            states = await get_instance(self.hass).async_add_executor_job(
                history.get_significant_states, self.hass, start, stop, entity_ids, None, day == HISTORY_DAYS, False, False, True
            )
            events = [
                [s.last_changed.timestamp(), entity_id, s.state]
                for entity_id, changes in states.items()
                for s in changes
                if hasattr(s, "last_changed")
            ]
            try:
                await self.request("POST", "/history", {"events": events, "last": day == 1})
            except BrainError as err:
                _LOGGER.warning("Could not send the history to the brain: %s", err)
                return
            await asyncio.sleep(1)  # be gentle with the database

    # -------------------------------------------------------------- the suggestion

    async def _ask(self, _now: Any = None) -> None:
        try:
            data = await self.request("GET", "/suggestion")
        except BrainError:
            return
        question = data.get("question")
        if question and self.entry.options.get(CONF_SUGGEST_AI) == AI_HOME_ASSISTANT and not self._answering:
            self._answering = True
            self.hass.async_create_task(self._answer_question(question))
        await self._show(data.get("suggestion"))

    async def _answer_question(self, question: dict[str, Any]) -> None:
        """Ask Home Assistant's AI task (a cloud agent, for example) what the brain asked, and give it the answer.

        The brain decides when there is something to suggest and what may be suggested; only the
        writing is done by the AI task. The voices and the wake word stay in the brain.
        """
        try:
            data: dict[str, Any] = {
                "task_name": "THEaiBrain suggestion",
                "instructions": f"{question['system']}\n\n{question['user']}",
                "structure": question["structure"],
            }
            if self.entry.options.get(CONF_AI_TASK):
                data["entity_id"] = self.entry.options[CONF_AI_TASK]
            try:
                response = await self.hass.services.async_call(
                    "ai_task", "generate_data", data, blocking=True, return_response=True
                )
            except (HomeAssistantError, vol.Invalid) as err:
                _LOGGER.warning("Home Assistant's AI task did not answer the brain: %s", err)
                return
            answer = (response or {}).get("data")
            if not isinstance(answer, dict):
                return
            ids = answer.get("entity_id")
            if isinstance(ids, str):
                answer["entity_id"] = [part.strip() for part in ids.split(",") if part.strip()]
            try:
                result = await self.request("POST", "/answer", {"id": question["id"], "answer": answer})
            except BrainError:
                return
            await self._show(result.get("suggestion"))
        finally:
            self._answering = False

    async def _show(self, suggestion: dict[str, Any] | None) -> None:
        new = suggestion is not None and (self.suggestion is None or self.suggestion.get("id") != suggestion.get("id"))
        if suggestion != self.suggestion:
            self.suggestion = suggestion
            async_dispatcher_send(self.hass, SIGNAL_SUGGESTION)
        if new and self.entry.options.get(CONF_SPEAK_SUGGESTIONS, False):
            await self._speak(suggestion["text"])

    async def _speak(self, text: str) -> None:
        """Say the new suggestion in the rooms where someone is."""
        entities = er.async_get(self.hass)
        devices = dr.async_get(self.hass)
        rooms: set[str] = set()
        for state in self.hass.states.async_all("binary_sensor"):
            if state.state != "on" or state.attributes.get("device_class") not in {"occupancy", "presence"}:
                continue
            entry = entities.async_get(state.entity_id)
            area_id = entry.area_id if entry else None
            if area_id is None and entry and entry.device_id:
                device = devices.async_get(entry.device_id)
                area_id = device.area_id if device else None
            if area_id:
                rooms.add(area_id)
        voice = speakers.voice_for(self.hass, None)
        if voice is None:
            return
        for area_id in rooms:
            speaker = speakers.room_speaker(self.hass, area_id)
            if speaker:
                await speakers.async_speak(self.hass, speaker, voice, text, self.hass.config.language)

    async def async_answer(self, suggestion_id: str, answer: str) -> None:
        """Gör det / Inte nu, from a panel or a button."""
        current = self.suggestion
        if current is None or current.get("id") != suggestion_id:
            raise BrainError("That suggestion is no longer shown")
        if answer == "accept":
            if current.get("automation"):
                await self._create_automation(current["automation"])
            elif current.get("action"):
                domain, service, targets = check_action(self.hass, current["action"])
                await self.hass.services.async_call(domain, service, {"entity_id": targets}, blocking=True)
        await self.request("POST", "/feedback", {"id": suggestion_id, "answer": answer})
        self.suggestion = None
        async_dispatcher_send(self.hass, SIGNAL_SUGGESTION)
        self.entry.async_create_background_task(self.hass, self._ask(), "thesmarthome next suggestion")

    async def _create_automation(self, automation: dict[str, Any]) -> None:
        config = automation_config(self.hass, automation, self.hass.config.language)
        path = Path(self.hass.config.path("automations.yaml"))
        await self.hass.async_add_executor_job(_append_automation, path, config)
        if self.hass.services.has_service("automation", "reload"):
            await self.hass.services.async_call("automation", "reload", blocking=True)


async def async_pair(hass: HomeAssistant, url: str) -> str:
    """POST /pair: the token, from a brain that was found on the network. Raises BrainError."""
    session = async_get_clientsession(hass)
    try:
        async with session.post(f"{url.rstrip('/')}/pair", timeout=TIMEOUT) as response:
            if response.status == 403:
                raise BrainError("pairing_closed")
            response.raise_for_status()
            token = (await response.json()).get("token")
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
        raise BrainError("cannot_connect") from err
    if not token:
        raise BrainError("cannot_connect")
    return str(token)


async def async_check(hass: HomeAssistant, url: str, token: str) -> dict[str, Any]:
    """GET /health, for the options form. Raises BrainError."""
    session = async_get_clientsession(hass)
    try:
        async with session.get(
            f"{url.rstrip('/')}/health", headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT
        ) as response:
            if response.status == 401:
                raise BrainError("invalid_token")
            response.raise_for_status()
            return await response.json()
    except (aiohttp.ClientError, asyncio.TimeoutError) as err:
        raise BrainError("cannot_connect") from err
