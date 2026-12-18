"""The panel agent over MQTT: state in, settings and commands out."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import call

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_mqtt_message

from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN


async def test_agent_state_settings_and_commands(hass: HomeAssistant, mqtt_mock: Any) -> None:
    await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(domain=ENTRY_DOMAIN, title="Kök", unique_id="panel-kok", data={"kind": "panel", "panel_id": "panel-kok", "host": "x"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    ent = er.async_get(hass)

    # Settings are published retained for the agent.
    settings = [c for c in mqtt_mock.async_publish.call_args_list if c.args[0] == "thesmarthome/panel/panel-kok/settings"]
    assert settings and settings[-1].args[3] is True
    assert json.loads(settings[-1].args[1])["orient"] == "port"

    # The agent comes online and reports its state.
    async_fire_mqtt_message(hass, "thesmarthome/panel/panel-kok/status", "online")
    async_fire_mqtt_message(
        hass,
        "thesmarthome/panel/panel-kok/state",
        json.dumps({"screen": True, "cpu_temp": 48.2, "booted": "2026-12-16T03:00:00+00:00", "ip": "10.0.50.23", "version": "0.0.9"}),
    )
    await hass.async_block_till_done()
    assert hass.states.get(ent.async_get_entity_id("binary_sensor", ENTRY_DOMAIN, "panel-kok_online")).state == "on"
    assert hass.states.get(ent.async_get_entity_id("switch", ENTRY_DOMAIN, "panel-kok_screen")).state == "on"
    assert hass.states.get(ent.async_get_entity_id("sensor", ENTRY_DOMAIN, "panel-kok_cpu_temperature")).state == "48.2"
    update = hass.states.get(ent.async_get_entity_id("update", ENTRY_DOMAIN, "panel-kok_agent"))
    assert update.state == "on"
    assert update.attributes["installed_version"] == "0.0.9"

    mqtt_mock.async_publish.reset_mock()
    restart = ent.async_get_entity_id("button", ENTRY_DOMAIN, "panel-kok_restart")
    await hass.services.async_call("button", "press", {"entity_id": restart}, blocking=True)
    # On both topic bases: an agent from before the rename to THEsmartHome listens on the old one.
    assert mqtt_mock.async_publish.call_args_list == [
        call("thesmarthome/panel/panel-kok/command", json.dumps({"cmd": "restart"}), 1, False),
        call("theopenhome/panel/panel-kok/command", json.dumps({"cmd": "restart"}), 1, False),
    ]

    # Brightness changes go out as settings.
    mqtt_mock.async_publish.reset_mock()
    bri = ent.async_get_entity_id("number", ENTRY_DOMAIN, "panel-kok_brightness")
    await hass.services.async_call("number", "set_value", {"entity_id": bri, "value": 40}, blocking=True)
    await hass.async_block_till_done()
    sent = [c for c in mqtt_mock.async_publish.call_args_list if c.args[0].endswith("/settings")]
    assert json.loads(sent[-1].args[1])["bri"] == 40

    # An agent from before the rename reports on the old base; online if either says so.
    async_fire_mqtt_message(hass, "theopenhome/panel/panel-kok/status", "online")
    async_fire_mqtt_message(hass, "thesmarthome/panel/panel-kok/status", "offline")
    await hass.async_block_till_done()
    assert hass.states.get(ent.async_get_entity_id("switch", ENTRY_DOMAIN, "panel-kok_screen")).state == "on"
    async_fire_mqtt_message(hass, "theopenhome/panel/panel-kok/status", "offline")
    await hass.async_block_till_done()
    assert hass.states.get(ent.async_get_entity_id("switch", ENTRY_DOMAIN, "panel-kok_screen")).state == "unavailable"
    assert hass.states.get(bri).state == "40"
