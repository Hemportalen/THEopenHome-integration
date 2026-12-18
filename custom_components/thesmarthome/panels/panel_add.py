"""A new wall panel, added from another panel (touch only).

A panel found on the network (DHCP, see config_flow) waits on the card in Home Assistant. The
panels ask for it too: the house code, its room and a name the user writes, and the login to
the new panel (the one chosen when its card was written). The install runs here; only the
panel that started it shows the steps, and the others stop asking about that panel at once.
The login is used for the install and then forgotten. When it is done the panel has its
entry, its room and its name, and the card in Home Assistant goes if nothing is left on it.

Installing a panel again (a new SSD, a broken install) works the same way, from
Admin › Paneler.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.core import HomeAssistant, callback

from . import group
from .const import CONF_HOST, CONF_MAC, CONF_PANEL_ID, DATA_STORE, DOMAIN, ENTRY_DOMAIN
from .installer import InstallError, async_install

_LOGGER = logging.getLogger(__name__)

DATA_PANEL_ADD = "panel_add"
SOURCE_ADD_PANEL = "add_panel"  # config_flow.SOURCE_ADD_PANEL


class PanelAdder:
    """The installs started from a panel: {key: {step, error, owner, name, room}}."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.installs: dict[str, dict[str, Any]] = {}
        self._tasks: set[asyncio.Task] = set()

    @callback
    def found(self) -> list[dict[str, Any]]:
        """Panels found and not added, except those being installed: [{key, host}]."""
        busy = {k for k, v in self.installs.items() if v["step"] not in ("done", "failed")}
        return [
            {"key": key, "host": info[CONF_HOST]}
            for key, info in sorted(group.pending(self.hass, group.KIND_PANEL).items())
            if key not in busy
        ]

    @callback
    def status(self, key: str, owner: str) -> dict[str, Any] | None:
        """The install's steps, for the panel that started it only."""
        info = self.installs.get(key)
        if info is None or info["owner"] != owner:
            return None
        return {k: info[k] for k in ("step", "error", "name", "room")}

    @callback
    def start(self, key: str, name: str, room: str | None, username: str, password: str, owner: str) -> bool:
        """Install a found panel (key: its panel ID). False: not found, or already running."""
        info = group.pending(self.hass, group.KIND_PANEL).get(key)
        running = self.installs.get(key, {}).get("step") not in (None, "done", "failed")
        if info is None or running:
            return False
        return self._run(key, dict(info), name, room, username, password, owner, reinstall=False)

    @callback
    def reinstall(self, panel_id: str, username: str, password: str, owner: str) -> bool:
        """Install a panel that is in the house again, at the address it has now."""
        entry = next(
            (e for e in self.hass.config_entries.async_entries(ENTRY_DOMAIN) if e.data.get(CONF_PANEL_ID) == panel_id), None
        )
        running = self.installs.get(panel_id, {}).get("step") not in (None, "done", "failed")
        if entry is None or running:
            return False
        info = {CONF_PANEL_ID: panel_id, CONF_HOST: entry.data[CONF_HOST], CONF_MAC: entry.data.get(CONF_MAC)}
        return self._run(panel_id, info, entry.title, None, username, password, owner, reinstall=True)

    def _run(
        self, key: str, info: dict[str, Any], name: str, room: str | None,
        username: str, password: str, owner: str, *, reinstall: bool,
    ) -> bool:
        state = {"step": "connecting", "error": "", "owner": owner, "name": name, "room": room}
        self.installs[key] = state

        def progress(step: str) -> None:
            state["step"] = step

        async def run() -> None:
            try:
                result = await async_install(self.hass, info[CONF_HOST], username, password, info[CONF_PANEL_ID], progress)
            except InstallError as err:
                state.update(step="failed", error=err.key)
                self._changed()
                return
            except Exception:  # noqa: BLE001 -- shown on the panel as a failed install
                _LOGGER.exception("Installing panel %s failed", key)
                state.update(step="failed", error="install_failed")
                self._changed()
                return
            if reinstall:
                entry = next(e for e in self.hass.config_entries.async_entries(ENTRY_DOMAIN) if e.data.get(CONF_PANEL_ID) == key)
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_MAC: result.mac or entry.data.get(CONF_MAC), "host_key": result.host_key}
                )
            else:
                await self._add(info, result, name, room)
            state["step"] = "done"
            self._changed()

        # The login lives only in this task.
        task = self.hass.async_create_background_task(run(), f"thesmarthome_panels install {key}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True

    async def _add(self, info: dict[str, Any], result: Any, name: str, room: str | None) -> None:
        from .config_flow import _panel_data  # noqa: PLC0415

        panel_id = info[CONF_PANEL_ID]
        await self.hass.config_entries.flow.async_init(
            ENTRY_DOMAIN, context={"source": SOURCE_ADD_PANEL}, data={**_panel_data(info, result), "name": name}
        )
        group.forget(self.hass, group.KIND_PANEL, panel_id)
        store = self.hass.data[DOMAIN][DATA_STORE]
        store.ensure_panel(panel_id, name)
        store.update_panel(panel_id, {"name": name, "room": room})
        # The card in Home Assistant goes when nothing is left on it.
        if not group.pending(self.hass, group.KIND_PANEL):
            for flow in self.hass.config_entries.flow.async_progress_by_handler(ENTRY_DOMAIN):
                if flow["context"].get(group.CONF_GROUP) == group.KIND_PANEL:
                    self.hass.config_entries.flow.async_abort(flow["flow_id"])

    @callback
    def _changed(self) -> None:
        from homeassistant.helpers.dispatcher import async_dispatcher_send  # noqa: PLC0415

        from .const import SIGNAL_SETTINGS  # noqa: PLC0415

        async_dispatcher_send(self.hass, SIGNAL_SETTINGS, None)


@callback
def adder(hass: HomeAssistant) -> PanelAdder:
    data = hass.data.setdefault(DOMAIN, {})
    if DATA_PANEL_ADD not in data:
        data[DATA_PANEL_ADD] = PanelAdder(hass)
    return data[DATA_PANEL_ADD]
