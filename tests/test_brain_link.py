"""Tests for the link to THEopenHome's brain on the Mac Studio."""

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

from custom_components.theopenhome.brain_link import BrainError, automation_config, check_action
from custom_components.theopenhome.const import CONF_MODULES, DOMAIN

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


def brain(aioclient_mock: AiohttpClientMocker, suggestion: dict | None = SUGGESTION) -> None:
    aioclient_mock.post(f"{URL}/house", json={"ok": True})
    aioclient_mock.get(f"{URL}/health", json={"ok": True, "days": 30, "habits": 4})
    aioclient_mock.get(f"{URL}/suggestion", json={"suggestion": suggestion})
    aioclient_mock.post(f"{URL}/events", json={"ok": True})
    aioclient_mock.post(f"{URL}/feedback", json={"ok": True})


async def _setup(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    (Path(hass.config.config_dir) / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    hass.states.async_set("light.kok", "on", {"friendly_name": "Kök tak"})
    entry = MockConfigEntry(domain=DOMAIN, unique_id="house", options=options or OPTIONS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _sensor(hass: HomeAssistant):
    return hass.states.get("sensor.theopenhome_assistant_suggestion")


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
        "alias": "THEopenHome: Kök tak 22:50",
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
    assert saved[0]["alias"] == "THEopenHome: Kök tak 22:50"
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
    await hass.async_block_till_done()
    assert hass.data[DOMAIN][entry.entry_id].get("brain") is not None  # reloaded with the brain


async def test_the_old_template_sensor_makes_room(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from homeassistant.helpers import entity_registry as er

    old = er.async_get(hass).async_get_or_create(
        "sensor", "template", "theopenhome_assistant_suggestion", suggested_object_id="theopenhome_assistant_suggestion"
    )
    assert old.entity_id == "sensor.theopenhome_assistant_suggestion"
    brain(aioclient_mock)
    await _setup(hass)
    entry = er.async_get(hass).async_get("sensor.theopenhome_assistant_suggestion")
    assert entry.platform == DOMAIN
    assert _sensor(hass).state == SUGGESTION["text"]
