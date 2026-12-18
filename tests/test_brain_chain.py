"""The whole way with a cloud agent: the real THEaiBrain asks, Home Assistant's AI task writes, the brain checks.

THEaiBrain runs here as it does on a computer (its own aiohttp server on localhost), so the question,
the AI task's structure and the answer go over HTTP exactly as they do in a house. Only the cloud AI
itself is a stand-in, which answers like ChatGPT does through ai_task.generate_data.
"""

import asyncio
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from pytest_homeassistant_custom_component.common import MockConfigEntry
from theaibrain.engine import Brain
from theaibrain.server import make_app
from theaibrain.store import Store

from custom_components.thesmarthome.const import CONF_MODULES, DOMAIN

TZ = ZoneInfo("Europe/Stockholm")
LIGHT = "light.kok_tak"
SENSOR = "binary_sensor.kok_narvaro"
TOKEN = "hemligt"


def _at(day: datetime, hour: int, minute: int = 0) -> float:
    return day.replace(hour=hour, minute=minute).timestamp()


def _kitchen_weeks(start: datetime) -> list[tuple[float, str, str]]:
    """The kitchen light goes off about 22:40 every weekday; nobody is in the kitchen in the evening."""
    events = [(_at(start - timedelta(days=1), 12), LIGHT, "off"), (_at(start - timedelta(days=1), 12), SENSOR, "off")]
    for n in range(21):
        day = start + timedelta(days=n)
        if day.weekday() < 5:
            events += [
                (_at(day, 6, 30), LIGHT, "on"),
                (_at(day, 6, 25), SENSOR, "on"),
                (_at(day, 8, 10), SENSOR, "off"),
                (_at(day, 22, 35 + (n % 3) * 5), LIGHT, "off"),
            ]
    return sorted(events)


def _no_own_ai(*_args):
    raise AssertionError("THEaiBrain must leave the writing to Home Assistant's AI task")


async def test_a_cloud_agent_writes_for_the_real_brain(hass: HomeAssistant, tmp_path: Path, socket_enabled: None) -> None:
    # The brain, with three weeks of habits and its question ready one Monday evening at 23:20.
    brain = Brain(Store(tmp_path / "brain.db"), _no_own_ai)
    start = datetime(2026, 11, 2, tzinfo=TZ)
    brain.update_house(
        {
            "entities": [
                {"entity_id": LIGHT, "name": "Kök tak", "area": "Kök"},
                {"entity_id": SENSOR, "name": "Kök närvaro", "area": "Kök", "device_class": "occupancy"},
            ],
            "states": {LIGHT: "on", SENSOR: "off"},
            "time_zone": "Europe/Stockholm",
            "quiet_start": 0,
            "quiet_end": 0,
            "ai": "home_assistant",
        }
    )
    brain.store.add_events(_kitchen_weeks(start))
    evening = _at(start + timedelta(days=21), 23, 20)
    brain.count_habits(evening)
    assert await brain.think(evening) is None  # nothing written yet: the question waits for Home Assistant
    assert brain.pending is not None
    brain.pending["at"] = brain.last_ask = time.time()  # the question is fresh, and not asked again

    server = TestServer(make_app(brain, TOKEN))
    await server.start_server()
    try:
        # Home Assistant: the kitchen, and a cloud AI behind ai_task.generate_data.
        asked: list[dict] = []

        async def generate(call: ServiceCall) -> dict:
            asked.append(dict(call.data))
            assert "Kök tak" in call.data["instructions"]
            return {
                "conversation_id": "moln",
                "data": {
                    "suggest": True,
                    "key": f"[off:{LIGHT}]",
                    "text": "Ingen är i köket och lampan är tänd. Släcka?",
                    "why": "Den brukar släckas runt 22:40.",
                    "button": "Släck",
                    "service": "light.turn_off",
                    "entity_id": LIGHT,  # a cloud AI often answers one entity as text
                },
            }

        hass.services.async_register("ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY)
        (Path(hass.config.config_dir) / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
        hass.states.async_set(LIGHT, "on", {"friendly_name": "Kök tak"})
        hass.states.async_set(SENSOR, "off", {"friendly_name": "Kök närvaro", "device_class": "occupancy"})
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="house",
            options={
                CONF_MODULES: [],
                "brain_url": str(server.make_url("")).rstrip("/"),
                "brain_token": TOKEN,
                "suggest_ai": "home_assistant",
                "ai_task": "ai_task.chatgpt",
                "voice_id": False,
            },
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        # Real HTTP to the brain runs in background tasks that block_till_done does not wait for.
        for _ in range(200):
            await hass.async_block_till_done()
            if brain.pending is None and hass.states.get("sensor.thesmarthome_assistant_suggestion").state:
                break
            await asyncio.sleep(0.05)

        assert asked and asked[0]["entity_id"] == "ai_task.chatgpt"
        assert "suggest" in asked[0]["structure"]  # the brain's own structure reaches the AI task
        state = hass.states.get("sensor.thesmarthome_assistant_suggestion")
        assert state.state == "Ingen är i köket och lampan är tänd. Släcka?"
        assert state.attributes["has_action"] is True
        assert brain.current is not None and brain.current.action == {"service": "light.turn_off", "entity_id": [LIGHT]}
        assert brain.pending is None
        assert await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await server.close()
