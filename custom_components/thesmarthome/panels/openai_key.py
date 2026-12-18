"""The OpenAI key from the admin panel: sets up ChatGPT (OpenAI) in Home Assistant.

The key goes to Home Assistant's own OpenAI integration (openai_conversation), which checks
it with OpenAI before it is kept. A new key for a house that has ChatGPT already replaces
the old one. THEsmartHome never keeps the key itself, and the panels only ever see its last
four characters.

With "use", THEsmartHome lets ChatGPT write the suggestions (Configure › Assistant: Home
Assistant's AI task, ChatGPT's). The brain still decides what is suggested, and the voices
and the wake word stay in THEaiBrain.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

from ..const import AI_BRAIN, AI_HOME_ASSISTANT, CONF_AI_TASK, CONF_SUGGEST_AI
from ..devices import house_entry

OPENAI = "openai_conversation"
CONF_API_KEY = "api_key"
# What the OpenAI integration's form says, as the admin panel shows it.
ERRORS = ("invalid_auth", "cannot_connect", "unknown", "empty")


def _openai(hass: HomeAssistant) -> ConfigEntry | None:
    entries = hass.config_entries.async_entries(OPENAI)
    return entries[0] if entries else None


def _ai_task(hass: HomeAssistant, entry: ConfigEntry | None) -> str | None:
    if entry is None:
        return None
    return next(
        (e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id) if e.domain == "ai_task"),
        None,
    )


def status(hass: HomeAssistant) -> dict[str, Any]:
    """What the admin panel shows: never the key, only its last four characters."""
    entry = _openai(hass)
    key = str(entry.data.get(CONF_API_KEY) or "") if entry else ""
    task = _ai_task(hass, entry)
    house = house_entry(hass)
    options = house.options if house else {}
    return {
        "set": bool(key),
        "hint": f"…{key[-4:]}" if len(key) >= 8 else "",
        "ok": bool(entry and entry.state is ConfigEntryState.LOADED),
        "ai_task": task,
        "can_use": bool(task and house),
        "used": bool(
            task and options.get(CONF_SUGGEST_AI) == AI_HOME_ASSISTANT and options.get(CONF_AI_TASK) == task
        ),
    }


async def async_set_key(hass: HomeAssistant, key: str) -> dict[str, Any]:
    """Check the key with OpenAI and keep it in Home Assistant's OpenAI integration."""
    key = key.strip()
    if not key:
        return {"ok": False, "error": "empty", **status(hass)}
    entry = _openai(hass)
    flows = hass.config_entries.flow
    if entry is None:
        result = await flows.async_init(OPENAI, context={"source": SOURCE_USER}, data={CONF_API_KEY: key})
    else:
        result = await flows.async_init(
            OPENAI, context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id}, data=dict(entry.data)
        )
        if result["type"] is FlowResultType.FORM and result["step_id"] == "reauth_confirm":
            result = await flows.async_configure(result["flow_id"], {CONF_API_KEY: key})
    error = None
    if result["type"] is FlowResultType.FORM:
        error = (result.get("errors") or {}).get("base") or "unknown"
        # No card about it in Home Assistant: the admin panel shows what went wrong.
        flows.async_abort(result["flow_id"])
    elif result["type"] is FlowResultType.ABORT and result.get("reason") not in ("reauth_successful", "already_configured"):
        error = "unknown"
    await hass.async_block_till_done()
    return {"ok": error is None, "error": error if error in ERRORS else ("unknown" if error else None), **status(hass)}


async def async_use(hass: HomeAssistant, use: bool) -> dict[str, Any]:
    """Let ChatGPT write the suggestions, or give the writing back to the brain."""
    house = house_entry(hass)
    task = _ai_task(hass, _openai(hass))
    if house is None or (use and not task):
        return {"ok": False, **status(hass)}
    options = dict(house.options)
    if use:
        options[CONF_SUGGEST_AI] = AI_HOME_ASSISTANT
        options[CONF_AI_TASK] = task
    elif options.get(CONF_AI_TASK) == task:
        options[CONF_SUGGEST_AI] = AI_BRAIN
        options.pop(CONF_AI_TASK, None)
    hass.config_entries.async_update_entry(house, options=options)
    return {"ok": True, **status(hass)}
