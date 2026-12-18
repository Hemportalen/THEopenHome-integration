"""Keeps the resolved house up to date when rooms or devices change."""

from __future__ import annotations

from typing import Any

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import SIGNAL_SETTINGS
from .house import build_house


class HouseModel:
    """The current house model, rebuilt (debounced) on registry changes."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.model: dict[str, Any] = {"rooms": [], "house": {}}
        self._unsubs: list = []
        self._debouncer = Debouncer(hass, None, cooldown=2, immediate=False, function=self._rebuild)  # type: ignore[arg-type]

    @callback
    def async_start(self) -> None:
        self.model = build_house(self.hass)
        for event in (
            ar.EVENT_AREA_REGISTRY_UPDATED,
            dr.EVENT_DEVICE_REGISTRY_UPDATED,
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            "label_registry_updated",
        ):
            self._unsubs.append(self.hass.bus.async_listen(event, self._schedule))

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._debouncer.async_cancel()

    @callback
    def _schedule(self, _event: Event) -> None:
        self.hass.async_create_task(self._debouncer.async_call())

    async def _rebuild(self) -> None:
        model = build_house(self.hass)
        if model != self.model:
            self.model = model
            async_dispatcher_send(self.hass, SIGNAL_SETTINGS, None)
