"""Repairs for THEsmartHome."""

from __future__ import annotations

from typing import Any

import asyncio
import logging

import voluptuous as vol

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.selector import EntitySelector, EntitySelectorConfig

from . import speakers, voice_id
from .const import DOMAIN, ISSUE_ENROLL, ISSUE_PREFER_LOCAL, ISSUE_RESTART
from .panels.migrate import ISSUE_RESTART as ISSUE_PANELS_RESTART
from .rename import ISSUE_RESTART as ISSUE_RENAMED_RESTART

_LOGGER = logging.getLogger(__name__)
ENOUGH = 8  # phrases needed for a first voice profile


class RestartRepairFlow(ConfirmRepairFlow):
    """Restart Home Assistant to load the THEsmartHome files."""

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> FlowResult:
        """Restart when the user confirms."""
        if user_input is not None:
            await self.hass.services.async_call("homeassistant", "restart")
        return await super().async_step_confirm(user_input)


class PreferLocalRepairFlow(ConfirmRepairFlow):
    """Let THEsmartHome answer simple commands itself, so the answers come from the ceiling speakers."""

    def __init__(self, agent_id: str) -> None:
        super().__init__()
        self.agent_id = agent_id

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> FlowResult:
        """Turn off "Prefer handling commands locally" when the user confirms."""
        if user_input is not None:
            await speakers.async_fix_pipelines(self.hass, self.agent_id)
        return await super().async_step_confirm(user_input)


class EnrollRepairFlow(RepairsFlow):
    """Learn a person's voice: they read phrases aloud to a Satellite1."""

    def __init__(self, person: str) -> None:
        self.person = person
        self.satellite: str | None = None
        self.task: asyncio.Task | None = None
        self.done = 0

    def _placeholders(self) -> dict[str, str]:
        name = voice_id.person_name(self.hass, self.person) or self.person
        lines = "\n".join(f"{n}. {p}" for n, p in enumerate(voice_id.phrases(self.hass.config.language), 1))
        return {"name": name, "phrases": lines, "count": str(self.done)}

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> FlowResult:
        if user_input is not None:
            self.satellite = user_input["satellite"]
            return await self.async_step_record()
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {vol.Required("satellite"): EntitySelector(EntitySelectorConfig(domain="assist_satellite"))}
            ),
            description_placeholders=self._placeholders(),
        )

    async def async_step_record(self, user_input: dict[str, str] | None = None) -> FlowResult:
        if self.task is None:
            self.task = self.hass.async_create_task(self._record())
        if not self.task.done():
            return self.async_show_progress(
                step_id="record",
                progress_action="record",
                progress_task=self.task,
                description_placeholders=self._placeholders(),
            )
        return self.async_show_progress_done(next_step_id="finish")

    async def _record(self) -> None:
        """Ask for each phrase on the Satellite1; the speech-to-text adds what it hears to the profile."""
        sv = self.hass.config.language.startswith("sv")
        enrolling = {"person": self.person, "done": 0}
        self.hass.data.setdefault(DOMAIN, {})["enrolling"] = enrolling
        try:
            for phrase in voice_id.phrases(self.hass.config.language):
                question = f"Säg: {phrase}" if sv else f"Say: {phrase}"
                try:
                    await self.hass.services.async_call(
                        "assist_satellite",
                        "ask_question",
                        {"entity_id": self.satellite, "question": question, "preannounce": False},
                        blocking=True,
                        return_response=True,
                    )
                except Exception as err:  # noqa: BLE001 - one missed phrase is fine
                    _LOGGER.debug("No answer to a phrase: %s", err)
        finally:
            self.done = enrolling.get("done", 0)
            self.hass.data.get(DOMAIN, {}).pop("enrolling", None)

    async def async_step_finish(self, user_input: dict[str, str] | None = None) -> FlowResult:
        if self.done < ENOUGH:
            return self.async_abort(reason="too_few", description_placeholders=self._placeholders())
        if self.satellite and self.hass.services.has_service("assist_satellite", "announce"):
            name = voice_id.person_name(self.hass, self.person) or ""
            sv = self.hass.config.language.startswith("sv")
            message = f"Tack {name}, nu känner jag igen din röst." if sv else f"Thank you {name}, now I know your voice."
            try:
                await self.hass.services.async_call(
                    "assist_satellite", "announce", {"entity_id": self.satellite, "message": message, "preannounce": False}
                )
            except Exception:  # noqa: BLE001
                pass
        return self.async_create_entry(data={})


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Create a fix flow for a THEsmartHome issue."""
    if issue_id in (ISSUE_RESTART, ISSUE_PANELS_RESTART, ISSUE_RENAMED_RESTART):
        return RestartRepairFlow()
    if issue_id.startswith(ISSUE_ENROLL) and data and data.get("person"):
        return EnrollRepairFlow(str(data["person"]))
    if issue_id == ISSUE_PREFER_LOCAL and data and data.get("agent_id"):
        return PreferLocalRepairFlow(str(data["agent_id"]))
    return ConfirmRepairFlow()
