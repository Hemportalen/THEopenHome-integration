"""Primary and secondary colour for WLED lights, sent to the controller's JSON API."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN


@pytest.fixture
async def panel(hass: HomeAssistant) -> MockConfigEntry:
    await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(domain=ENTRY_DOMAIN, title="Sovrum", unique_id="panel-master",
                            data={"kind": "panel", "panel_id": "panel-master", "host": "10.0.50.23", "mac": "2c:cf:67:00:00:03"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_wled_colors(hass: HomeAssistant, panel: MockConfigEntry, hass_ws_client: Any, aioclient_mock: AiohttpClientMocker) -> None:
    wled = MockConfigEntry(domain="wled", data={"host": "10.0.40.30"})
    wled.add_to_hass(hass)
    reg = er.async_get(hass)
    reg.async_get_or_create("light", "wled", "aabbccddeeff", config_entry=wled, suggested_object_id="sang")
    reg.async_get_or_create("light", "wled", "aabbccddeeff_1", config_entry=wled, suggested_object_id="sang_hylla")
    reg.async_get_or_create("light", "hue", "taklampa", suggested_object_id="tak")
    aioclient_mock.post("http://10.0.40.30/json/state", json={"success": True})

    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/wled_colors", "entity_ids": ["light.sang", "light.sang_hylla", "light.tak"],
                        "primary": [0, 100], "secondary": [240, 100]})
    msg = await ws.receive_json()
    assert msg["success"] and msg["result"] == {"controllers": 1}

    # One call to the one controller, the main segment and segment 1; the Hue light is left alone.
    assert aioclient_mock.call_count == 1
    body = aioclient_mock.mock_calls[0][2]
    assert body == {"seg": [{"col": [[255, 0, 0], [0, 0, 255]]}, {"id": 1, "col": [[255, 0, 0], [0, 0, 255]]}]}


async def test_wled_colors_bad_input(hass: HomeAssistant, panel: MockConfigEntry, hass_ws_client: Any) -> None:
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/wled_colors", "entity_ids": ["light.x"], "primary": [0], "secondary": [1, 2]})
    assert (await ws.receive_json())["error"]["code"] == "invalid_format"
