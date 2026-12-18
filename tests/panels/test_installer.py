"""Installer helpers."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.panels.installer import agent_config, mqtt_settings, panel_id_from_host


def test_panel_id_from_host() -> None:
    assert panel_id_from_host("Kitchen-Panel.local") == "kitchen-panel"
    assert panel_id_from_host("panel_kök") == "panel_kok"
    assert panel_id_from_host("10.0.50.21") == "panel-10-0-50-21"
    assert panel_id_from_host("...") == "panel"


async def test_mqtt_broker_reachable_from_panel(hass: HomeAssistant) -> None:
    assert mqtt_settings(hass, "http://192.168.50.10:8123") is None
    MockConfigEntry(
        domain="mqtt", data={"broker": "core-mosquitto", "port": 1883, "username": "u", "password": "p"}
    ).add_to_hass(hass)
    # The add-on's name only resolves inside Home Assistant: use Home Assistant's address.
    assert mqtt_settings(hass, "http://192.168.50.10:8123") == {
        "host": "192.168.50.10",
        "port": 1883,
        "username": "u",
        "password": "p",
    }


def test_agent_config() -> None:
    cfg = json.loads(agent_config("entre", "http://ha:8123", None))
    assert cfg == {"panel_id": "entre", "ha_url": "http://ha:8123", "mqtt": None}
