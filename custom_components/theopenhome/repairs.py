"""Repairs for THEopenHome."""

from __future__ import annotations

from typing import Any

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult

from .const import ISSUE_RESTART


class RestartRepairFlow(ConfirmRepairFlow):
    """Restart Home Assistant to load the THEopenHome files."""

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> FlowResult:
        """Restart when the user confirms."""
        if user_input is not None:
            await self.hass.services.async_call("homeassistant", "restart")
        return await super().async_step_confirm(user_input)


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Create a fix flow for a THEopenHome issue."""
    if issue_id == ISSUE_RESTART:
        return RestartRepairFlow()
    return ConfirmRepairFlow()
