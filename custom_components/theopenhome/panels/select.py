"""Panel settings as selects: orientation, room and layout."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import PanelEntity

ORIENTATIONS = {"port": "portrait", "land": "landscape"}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([Orientation(entry), Room(entry), Layout(entry)])


class Orientation(PanelEntity, SelectEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(ORIENTATIONS.values())
    local = True

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "orientation")

    @property
    def current_option(self) -> str:
        return ORIENTATIONS[self.store.panel(self.panel_id)["orient"]]

    async def async_select_option(self, option: str) -> None:
        key = next(k for k, v in ORIENTATIONS.items() if v == option)
        self.store.update_panel(self.panel_id, {"orient": key})


class Layout(PanelEntity, SelectEntity):
    """Standard, the entrance layout (outdoor, music and security in the menu) or the
    bedroom layout (Standard plus colour and effects for the room's RGB lights)."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = ["standard", "entre", "sovrum"]
    local = True

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "layout")

    @property
    def current_option(self) -> str:
        return self.store.panel(self.panel_id).get("layout") or "standard"

    async def async_select_option(self, option: str) -> None:
        self.store.update_panel(self.panel_id, {"layout": option})


class Room(PanelEntity, SelectEntity):
    """The panel's own room, one of Home Assistant's areas."""

    _attr_entity_category = EntityCategory.CONFIG
    local = True

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__(entry, "room")

    def _areas(self) -> dict[str, str]:
        return {a.id: a.name for a in ar.async_get(self.hass).async_list_areas()}

    @property
    def options(self) -> list[str]:
        return sorted(self._areas().values(), key=str.casefold)

    @property
    def current_option(self) -> str | None:
        return self._areas().get(self.store.panel(self.panel_id)["room"] or "")

    async def async_select_option(self, option: str) -> None:
        area_id = next((k for k, v in self._areas().items() if v == option), None)
        self.store.update_panel(self.panel_id, {"room": area_id})
