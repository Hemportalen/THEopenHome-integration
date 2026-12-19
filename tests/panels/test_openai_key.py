"""The OpenAI key from the admin panel: ChatGPT set up in Home Assistant, a new key replaces the
old one, a wrong key is shown on the panel, and ChatGPT can write the suggestions."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import httpx
import openai
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN

KEY = "sk-test-0000000000001234"
NEW_KEY = "sk-test-0000000000005678"


def _wrong_key(*_args: Any, **_kwargs: Any) -> None:
    request = httpx.Request("GET", "https://api.openai.com/v1/models")
    raise openai.AuthenticationError("Incorrect API key", response=httpx.Response(401, request=request), body=None)


async def test_openai_key_from_the_admin_panel(
    hass: HomeAssistant, hass_ws_client: Any, hass_read_only_access_token: str
) -> None:
    await async_setup_component(hass, "http", {})
    # ChatGPT's AI task needs media_source, which adds web routes: set up before the websocket
    # client starts the web server, as Home Assistant does at boot.
    assert await async_setup_component(hass, "ai_task", {})
    house = MockConfigEntry(domain=ENTRY_DOMAIN, unique_id="house", options={"suggest_ai": "brain"})
    house.add_to_hass(hass)
    panel = MockConfigEntry(domain=ENTRY_DOMAIN, title="Entré", unique_id="panel-entre", data={"kind": "panel", "panel_id": "panel-entre", "host": "10.0.50.22"})
    panel.add_to_hass(hass)
    assert await hass.config_entries.async_setup(panel.entry_id)
    await hass.async_block_till_done()
    hass.data[DOMAIN]["store"].set_pin("0000", "4321")

    ws = await hass_ws_client(hass, hass_read_only_access_token)

    async def call(type_: str, **kw: Any) -> dict[str, Any]:
        await ws.send_json_auto_id({"type": f"{DOMAIN}/{type_}", **kw})
        return await ws.receive_json()

    # Only while admin is unlocked.
    assert (await call("admin/openai_get"))["error"]["code"] == "locked"
    assert (await call("admin/openai_set", api_key=KEY))["error"]["code"] == "locked"
    assert (await call("admin/keepalive"))["error"]["code"] == "locked"
    assert (await call("admin/unlock", code="4321"))["result"]["ok"]
    # The admin panel keeps admin open while someone works there.
    state = hass.data[DOMAIN]["admin"]
    before = next(iter(state.values()))["until"]
    with patch("custom_components.thesmarthome.panels.websocket.time.monotonic", return_value=before - 300):
        assert (await call("admin/keepalive"))["success"]
    assert next(iter(state.values()))["until"] == before + 300
    res = (await call("admin/openai_get"))["result"]
    assert res == {"set": False, "hint": "", "ok": False, "ai_task": None, "can_use": False, "used": False}

    # A wrong key: nothing is kept and no card is left in Home Assistant.
    with patch("openai.resources.models.AsyncModels.list", side_effect=_wrong_key):
        res = (await call("admin/openai_set", api_key=KEY))["result"]
    assert res["ok"] is False and res["error"] == "invalid_auth" and res["set"] is False
    assert not hass.config_entries.async_entries("openai_conversation")
    assert not hass.config_entries.flow.async_progress()
    assert (await call("admin/openai_set", api_key="  "))["result"]["error"] == "empty"

    # The right key: ChatGPT is set up in Home Assistant with its AI task.
    with patch("openai.resources.models.AsyncModels.list"):
        res = (await call("admin/openai_set", api_key=KEY))["result"]
        assert res["ok"] is True and res["error"] is None
        assert res["set"] and res["hint"] == "…1234" and res["ok"]
        assert res["ai_task"] and res["ai_task"].startswith("ai_task.") and res["can_use"] and not res["used"]
        entry = hass.config_entries.async_entries("openai_conversation")[0]
        assert entry.data["api_key"] == KEY
        # The panels never see the key.
        assert KEY not in repr(res)

        # ChatGPT writes the suggestions, and the brain gets them back.
        res = (await call("admin/openai_use", use=True))["result"]
        assert res["used"] and house.options["suggest_ai"] == "home_assistant" and house.options["ai_task"] == res["ai_task"]
        res = (await call("admin/openai_use", use=False))["result"]
        assert not res["used"] and house.options["suggest_ai"] == "brain" and "ai_task" not in house.options

        # A new key replaces the old one in the same ChatGPT.
        res = (await call("admin/openai_set", api_key=NEW_KEY))["result"]
        assert res["ok"] and res["hint"] == "…5678"
        assert len(hass.config_entries.async_entries("openai_conversation")) == 1
        assert entry.data["api_key"] == NEW_KEY

    # A wrong new key keeps the old one.
    with patch("openai.resources.models.AsyncModels.list", side_effect=_wrong_key):
        res = (await call("admin/openai_set", api_key=KEY))["result"]
    assert res["error"] == "invalid_auth" and entry.data["api_key"] == NEW_KEY
    assert not hass.config_entries.flow.async_progress()
