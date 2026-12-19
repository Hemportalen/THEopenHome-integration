"""One panel at runtime: what its agent reports over MQTT."""

from __future__ import annotations

from collections.abc import Callable
import json
import logging
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import OLD_TOPIC_BASE, SIGNAL_SETTINGS, TOPIC_BASE

_LOGGER = logging.getLogger(__name__)


class PanelDevice:
    """Agent state for one panel, with listeners for its entities."""

    def __init__(self, hass: HomeAssistant, panel_id: str) -> None:
        self.hass = hass
        self.panel_id = panel_id
        self.online = False
        # Online per topic base: an agent from before the rename uses the old one until it
        # has updated itself, and the old base keeps its last retained status afterwards.
        self._online: dict[str, bool] = {}
        self.state: dict[str, Any] = {}
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], None]] = []

    async def async_start(self) -> None:
        if "mqtt" not in self.hass.config.components:
            return
        from homeassistant.components import mqtt  # noqa: PLC0415

        if not await mqtt.async_wait_for_mqtt_client(self.hass):
            return
        for topic_base in (TOPIC_BASE, OLD_TOPIC_BASE):
            base = f"{topic_base}/{self.panel_id}"
            self._unsubs.append(await mqtt.async_subscribe(self.hass, f"{base}/status", self._on_status))
            self._unsubs.append(await mqtt.async_subscribe(self.hass, f"{base}/state", self._on_state))

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    @callback
    def _on_status(self, msg: Any) -> None:
        self._online[msg.topic.rsplit("/", 2)[0]] = msg.payload == "online"
        self.online = any(self._online.values())
        self._notify()

    @callback
    def _on_state(self, msg: Any) -> None:
        try:
            data = json.loads(msg.payload)
        except ValueError:
            _LOGGER.debug("Bad state from panel %s: %s", self.panel_id, msg.payload)
            return
        if isinstance(data, dict):
            self.state = data
            self._notify()
            self._maybe_add_border_router()
            self._maybe_add_bt_proxy()

    @callback
    def _maybe_add_border_router(self) -> None:
        """Once per address: add the panel's Thread border router to Home Assistant."""
        ip = self.state.get("ip")
        if self.state.get("thread") != "running" or not ip or ip == getattr(self, "_otbr_ip", None):
            return
        self._otbr_ip = ip
        from .thread import async_add_border_router  # noqa: PLC0415

        async def add() -> None:
            if not await async_add_border_router(self.hass, self.panel_id, ip):
                self._otbr_ip = None  # try again with the next state report

        self.hass.async_create_task(add())

    @callback
    def _maybe_add_bt_proxy(self) -> None:
        """Once per address: add the panel's Bluetooth proxy to Home Assistant with its key."""
        ip, key = self.state.get("ip"), self.state.get("bt_key")
        if not self.state.get("bt_proxy") or not ip or not key or ip == getattr(self, "_bt_ip", None):
            return
        self._bt_ip = ip
        from .bt_proxy import async_add_bt_proxy  # noqa: PLC0415

        async def add() -> None:
            if not await async_add_bt_proxy(self.hass, self.panel_id, ip, key):
                self._bt_ip = None  # try again with the next state report

        self.hass.async_create_task(add())

    @callback
    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def public(self) -> dict[str, Any]:
        """What the panel UI sees of the agent (Admin shows it)."""
        return {"online": self.online, "bt_proxy": self.state.get("bt_proxy")}

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()
        # The panels' UI only hears about what it shows, not every CPU temperature.
        public = self.public()
        if public != getattr(self, "_public", None):
            self._public = public
            async_dispatcher_send(self.hass, SIGNAL_SETTINGS, self.panel_id)
