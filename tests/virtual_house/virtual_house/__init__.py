"""A kitchen with a ceiling light and a presence sensor, and a cloud AI behind Home Assistant's AI task.

Only for scripts/virtual_house.py: it writes what THEsmartHome shows to virtual_house_seen.jsonl, so the
script can check it without logging in.
"""

from __future__ import annotations

import json
from pathlib import Path

from homeassistant.components.ai_task import DATA_COMPONENT as AI_TASKS
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.discovery import async_load_platform

from .ai_task import CloudAI

DOMAIN = "virtual_house"
SENSOR = "sensor.thesmarthome_assistant_suggestion"


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """virtual_house: in configuration.yaml."""
    seen = Path(hass.config.path("virtual_house_seen.jsonl"))

    def write(line: str) -> None:
        with seen.open("a", encoding="utf-8") as out:
            out.write(line + "\n")

    @callback
    def changed(event: Event) -> None:
        if event.data["entity_id"] != SENSOR or event.data["new_state"] is None:
            return
        state = event.data["new_state"]
        line = json.dumps({"text": state.state, "attributes": dict(state.attributes)}, ensure_ascii=False, default=str)
        hass.async_add_executor_job(write, line)

    hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
    for platform in ("light", "binary_sensor"):
        hass.async_create_task(async_load_platform(hass, platform, DOMAIN, {}, config))
    await hass.data[AI_TASKS].async_add_entities([CloudAI()])
    return True
