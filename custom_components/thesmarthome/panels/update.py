"""Panel agent update: the agent shipped with this integration vs the one on the panel."""

from __future__ import annotations

from typing import Any

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .agent_link import async_send_command
from .const import AGENT_VERSION
from .entity import PanelEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([AgentUpdate(entry)])


class AgentUpdate(PanelEntity, UpdateEntity):
    _attr_supported_features = UpdateEntityFeature.INSTALL
    _attr_title = "THEsmartHome panel agent"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "agent")

    @property
    def installed_version(self) -> str | None:
        return self.device.state.get("version")

    @property
    def latest_version(self) -> str:
        return AGENT_VERSION

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        # The agent downloads its new files from Home Assistant and restarts itself.
        await async_send_command(self.hass, self.panel_id, "update")
