"""TVs on the network that do not run THEtv yet, so the house can ask for it.

Every Android TV and Google TV (also a Chromecast with Google TV) announces itself as
_androidtvremote2._tcp, with or without THEtv. A TV that runs THEtv also answers on
THEtv's own port (4940) and announces _thetv._tcp. So a TV that announces the first and
does not answer on THEtv's port runs its own home screen. It is checked a few times over
a couple of minutes first, so that a THEtv TV that is just starting is not reported.

Such a TV:
- gets a card in Home Assistant ("TV without THEtv"), one card for all of them, with
  the steps to install THEtv;
- is shown on the wall panels as a pop-up with the same steps.

"Later" (on a panel, or the card's Submit) asks again after a week. "Not on this TV"
never asks again about that TV. When THEtv starts on the TV, it is no longer asked about,
and the normal THEtv card (code and room) takes over.

THEtv can also be installed from here, over ADB (see thetv_install): from the card, or from
a panel (with the house code). The progress is shared, so the card and every panel show the
same step. After the install a panel can add the TV right away: the TV shows its code, and
the panel sends the code and the room (pair_start, pair).
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import SOURCE_INTEGRATION_DISCOVERY
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import group, thetv_install
from ..rename import async_load_store
from .const import CONF_HOST, DOMAIN, ENTRY_DOMAIN, SIGNAL_SETTINGS
from .thetv_install import TvInstallError

_LOGGER = logging.getLogger(__name__)

DATA_PLAIN_TVS = "plain_tvs"
SERVICE_TYPE = "_androidtvremote2._tcp.local."
THETV_PORT = 4940
# When to try THEtv's port after the TV is found: at once, then 30 s and 2 min later.
PROBE_DELAYS = (0, 30, 90)
PROBE_TIMEOUT = 3
SNOOZE = timedelta(days=7)
RECHECK = timedelta(hours=6)
# Where the install steps live (also shown as a QR code on the panels).
INSTALL_URL = "https://github.com/Hemportalen/THEsmartHome/tree/main/THEtv#install-for-users"


def key_for(name: str, props: dict[str, Any]) -> str:
    """The TV's key: its Bluetooth address when it gives one (does not change), else its name."""
    bt = str(props.get("bt") or "").strip().lower()
    return f"plaintv-{bt or name.strip().lower()}"


def service_name(full: str) -> str:
    """'Vardagsrum TV._androidtvremote2._tcp.local.' -> 'Vardagsrum TV'."""
    return full.split("._androidtvremote2", 1)[0].strip() or "TV"


async def thetv_answers(host: str, port: int = THETV_PORT) -> bool:
    """True if something listens on THEtv's port: the TV runs THEtv."""
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), PROBE_TIMEOUT)
    except (OSError, TimeoutError):
        return False
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return True


class PlainTvs:
    """The TVs found without THEtv, and what the house said about each."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}_plain_tvs")
        self.found: dict[str, dict[str, Any]] = {}
        self.never: dict[str, str] = {}  # key: the TV's name, so the list makes sense later
        self.snoozed: dict[str, str] = {}  # key: until (ISO time)
        self._checking: set[str] = set()
        # Installs from Home Assistant: key -> {"step", "error", "detail"} (see thetv_install.STEPS;
        # also "failed" and "pair": the TV shows its code), and the running tasks.
        self.installs: dict[str, dict[str, Any]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._loaded = False
        self._unsub: Any = None

    async def async_load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        data = await async_load_store(self.hass, self._store) or {}
        self.never = dict(data.get("never", {}))
        self.snoozed = dict(data.get("snoozed", {}))
        # TVs with THEtv installed from here but not added yet: still offered after a restart.
        for key, info in data.get("installed", {}).items():
            self.found.setdefault(key, info)
            self.installs.setdefault(key, {"step": "done", "error": "", "detail": ""})
        self._unsub = async_track_time_interval(self.hass, self._recheck, RECHECK)

    def _save(self) -> None:
        def data() -> dict[str, Any]:
            installed = {
                key: {k: v for k, v in self.found[key].items() if k in ("key", "name", CONF_HOST, "model")}
                for key, inst in self.installs.items()
                if inst.get("step") in ("done", "pair") and key in self.found
            }
            return {"never": self.never, "snoozed": self.snoozed, "installed": installed}

        self._store.async_delay_save(data, 1)

    # -- What to ask about ---------------------------------------------------------------

    def _asked_now(self, key: str) -> bool:
        if key in self.never:
            return False
        until = dt_util.parse_datetime(self.snoozed.get(key, "") or "")
        return until is None or until <= dt_util.utcnow()

    @callback
    def visible(self) -> list[dict[str, Any]]:
        """The TVs to ask about now, for the panels and the card (not one added meanwhile, from the card in
        Home Assistant)."""
        added = {
            e.data.get(CONF_HOST) for e in self.hass.config_entries.async_entries(ENTRY_DOMAIN) if e.data.get("kind") == "tv"
        }
        return [
            {
                "key": key, "name": info["name"], "host": info[CONF_HOST], "model": info.get("model", ""),
                "install": self.installs.get(key),
            }
            for key, info in sorted(self.found.items(), key=lambda kv: kv[1]["name"].lower())
            if info[CONF_HOST] not in added and (key in self.installs or self._asked_now(key))
        ] + [
            # TVs that run THEtv already (installed with the computer) and are not added: the panels
            # can add them the same way ("ready": nothing to install).
            {
                "key": key, "name": info["name"], "host": info[CONF_HOST], "model": "",
                "install": self.installs.get(key) or {"step": "ready", "error": "", "detail": ""},
            }
            for key, info in sorted(self._thetv().items(), key=lambda kv: kv[1]["name"].lower())
            if key in self.installs or self._asked_now(key)
        ]

    @callback
    def everything(self) -> list[dict[str, Any]]:
        """Every TV on the network without THEtv that is not added, also one the panels no longer ask
        about (Later, Not on this TV): the admin panel lists them all."""
        added = {
            e.data.get(CONF_HOST) for e in self.hass.config_entries.async_entries(ENTRY_DOMAIN) if e.data.get("kind") == "tv"
        }
        return [
            {"key": key, "name": info["name"], "host": info[CONF_HOST], "model": info.get("model", ""), "install": self.installs.get(key)}
            for key, info in sorted(self.found.items(), key=lambda kv: kv[1]["name"].lower())
            if info[CONF_HOST] not in added
        ] + [
            {"key": key, "name": info["name"], "host": info[CONF_HOST], "model": "",
             "install": self.installs.get(key) or {"step": "ready", "error": "", "detail": ""}}
            for key, info in sorted(self._thetv().items(), key=lambda kv: kv[1]["name"].lower())
        ]

    def _thetv(self) -> dict[str, dict[str, Any]]:
        """THEtv TVs found on the network and not added yet (the card in Home Assistant), except the
        ones installed from here (they are in found already)."""
        here = {info[CONF_HOST] for info in self.found.values()}
        return {k: v for k, v in group.pending(self.hass, group.KIND_TV).items() if v[CONF_HOST] not in here}

    def can_pair(self, key: str) -> bool:
        """THEtv runs on the TV: installed from here, or found with it."""
        return self.installs.get(key, {}).get("step") in ("done", "pair") or key in self._thetv()

    def public(self) -> dict[str, Any]:
        return {"tvs": self.visible(), "url": INSTALL_URL}

    # -- Found on the network ------------------------------------------------------------

    @callback
    def candidate(self, key: str, name: str, host: str, model: str = "") -> None:
        """An Android TV or Google TV was seen: check whether it runs THEtv."""
        info = {"key": key, "name": name, CONF_HOST: host, "model": model}
        if key in self.found:
            self.found[key].update(info)
            return
        if key in self._checking or self._is_thetv_host(host):
            return
        self._checking.add(key)
        self.hass.async_create_background_task(self._check(info), f"{DOMAIN} check {name}")

    def _is_thetv_host(self, host: str) -> bool:
        """A THEtv already added or found at this address."""
        for entry in self.hass.config_entries.async_entries(ENTRY_DOMAIN):
            if entry.data.get("kind") == "tv" and entry.data.get(CONF_HOST) == host:
                return True
        return any(info.get(CONF_HOST) == host for info in group.pending(self.hass, group.KIND_TV).values())

    async def _check(self, info: dict[str, Any]) -> None:
        key, host = info["key"], info[CONF_HOST]
        try:
            for delay in PROBE_DELAYS:
                if delay:
                    await asyncio.sleep(delay)
                if self._is_thetv_host(host) or await thetv_answers(host):
                    return
            self.found[key] = info
            _LOGGER.info("TV without THEtv found: %s (%s)", info["name"], host)
            self._changed()
        finally:
            self._checking.discard(key)

    @callback
    def thetv_seen(self, host: str) -> None:
        """THEtv announced itself at this address: stop asking about that TV (a TV installed from
        here stays until it is added, so the panel can add it)."""
        gone = [
            key for key, info in self.found.items()
            if info.get(CONF_HOST) == host and self.installs.get(key, {}).get("step") not in ("done", "pair")
        ]
        for key in gone:
            self.found.pop(key)
            group.forget(self.hass, group.KIND_PLAIN_TV, key)
        if gone:
            async_dispatcher_send(self.hass, SIGNAL_SETTINGS, None)

    @callback
    def adding(self, host: str) -> bool:
        """THEtv was installed on the TV at this address from here and is being added (by a panel or
        the card in Home Assistant): it gets no "THEtv found" card of its own."""
        return any(
            info.get(CONF_HOST) == host and self.installs.get(key, {}).get("step") in ("starting", "done", "pair")
            for key, info in self.found.items()
        )

    # -- Installing from Home Assistant -----------------------------------------------------

    def _step(self, key: str, step: str, error: str = "", detail: str = "") -> None:
        self.installs[key] = {"step": step, "error": error, "detail": detail}
        if step == "done":
            self._save()
        async_dispatcher_send(self.hass, SIGNAL_SETTINGS, None)

    @callback
    def install_task(self, key: str) -> asyncio.Task[None] | None:
        """Start installing THEtv on the TV (or return the install already running)."""
        if key not in self.found:
            return None
        task = self._tasks.get(key)
        if task is None or task.done():
            self._step(key, "connecting")
            task = self._tasks[key] = self.hass.async_create_background_task(self._install(key), f"{DOMAIN} install THEtv")
        return task

    async def _install(self, key: str) -> None:
        host = self.found[key][CONF_HOST]
        try:
            await thetv_install.get(self.hass).install(host, lambda step: self._step(key, step))
        except TvInstallError as err:
            _LOGGER.warning("Installing THEtv on %s failed: %s", host, err)
            self._step(key, "failed", err.key, err.detail)
            return
        # Straight on: THEtv starts and shows its code, so the panels can add the TV at once.
        # If it does not answer, the panels offer "Lägg till TV:n" to try again.
        self._step(key, "starting")
        try:
            await self.pair_start(key)
        except TvInstallError:
            self._step(key, "done")

    async def pair_start(self, key: str) -> None:
        """THEtv shows its code on the TV. It may still be starting: tried for 30 s."""
        from .tv_flow import TV_PORT, TvPairError, tv_post  # noqa: PLC0415

        if key not in self.found and key in self._thetv():
            ready = self._thetv()[key]
            self.found[key] = {"key": key, "name": ready["name"], CONF_HOST: ready[CONF_HOST], "model": ""}
        info = self.found[key]
        for _ in range(10):
            try:
                answer = await tv_post(self.hass, info[CONF_HOST], TV_PORT, "/api/ha/pair/start", {})
            except TvPairError:
                await asyncio.sleep(3)
                continue
            if answer.get("id"):
                info["tv_id"], info["tv_name"] = str(answer["id"]), str(answer.get("name") or info["name"])
                self._step(key, "pair")
                return
        raise TvInstallError("tv_cannot_connect")

    async def pair(self, key: str, code: str, room: str | None) -> dict[str, Any]:
        """Add the TV with the code on its screen, in the room chosen on the panel. Returns its
        ID, name and room, for pairing its power button next."""
        from .tv_flow import CONF_ROOM, CONF_TOKEN_ID, CONF_TV_ID, SOURCE_ADD_TV, TV_PORT, async_link, entry_args  # noqa: PLC0415

        info = self.found[key]
        if "tv_id" not in info:
            raise TvInstallError("tv_cannot_connect")
        token_id = await async_link(self.hass, info[CONF_HOST], TV_PORT, info["tv_id"], info["tv_name"], code)
        tv = {CONF_TV_ID: info["tv_id"], CONF_HOST: info[CONF_HOST], "name": info["tv_name"], CONF_TOKEN_ID: token_id, CONF_ROOM: room}
        await self.hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ADD_TV}, data=entry_args(tv))
        self.installs.pop(key, None)
        self.found.pop(key, None)
        self._save()
        group.forget(self.hass, group.KIND_PLAIN_TV, key)
        group.forget(self.hass, group.KIND_TV, f"tv-{info['tv_id']}")
        async_dispatcher_send(self.hass, SIGNAL_SETTINGS, None)
        return {"tv_id": info["tv_id"], "name": info["tv_name"], "room": room}

    # -- The house's answer ------------------------------------------------------------------

    @callback
    def later(self, keys: list[str]) -> None:
        until = (dt_util.utcnow() + SNOOZE).isoformat()
        thetv = self._thetv()
        for key in keys:
            if key in self.found or key in thetv:
                self.snoozed[key] = until
        self._answered()

    @callback
    def never_on(self, keys: list[str]) -> None:
        thetv = self._thetv()
        for key in keys:
            if key in self.found or key in thetv:
                self.never[key] = (self.found.get(key) or thetv[key])["name"]
                self.snoozed.pop(key, None)
        self._answered()

    def _answered(self) -> None:
        for key in [k for k, v in self.installs.items() if v.get("step") == "failed"]:
            self.installs.pop(key)
        self._save()
        self._sync_card_list()
        async_dispatcher_send(self.hass, SIGNAL_SETTINGS, None)

    # -- The card ------------------------------------------------------------------------------

    def _sync_card_list(self) -> None:
        """The card lists the TVs to ask about now, nothing else."""
        now = {tv["key"] for tv in self.visible()}
        for key in list(group.pending(self.hass, group.KIND_PLAIN_TV)):
            if key not in now:
                group.forget(self.hass, group.KIND_PLAIN_TV, key)
        for tv in self.visible():
            group.remember(self.hass, group.KIND_PLAIN_TV, {group.KEY: tv["key"], **tv})

    @callback
    def _changed(self) -> None:
        self._sync_card_list()
        async_dispatcher_send(self.hass, SIGNAL_SETTINGS, None)
        if group.pending(self.hass, group.KIND_PLAIN_TV):
            self.hass.async_create_task(
                self.hass.config_entries.flow.async_init(
                    ENTRY_DOMAIN,
                    context={"source": SOURCE_INTEGRATION_DISCOVERY},
                    data={group.CONF_GROUP: group.KIND_PLAIN_TV},
                )
            )

    @callback
    def _recheck(self, _now: Any = None) -> None:
        """A week has passed for a TV that was put off: ask again (card and panels)."""
        if self.visible():
            self._changed()


@callback
def get(hass: HomeAssistant) -> PlainTvs:
    data = hass.data.setdefault(DOMAIN, {})
    if DATA_PLAIN_TVS not in data:
        data[DATA_PLAIN_TVS] = PlainTvs(hass)
    return data[DATA_PLAIN_TVS]


async def async_get(hass: HomeAssistant) -> PlainTvs:
    scan = get(hass)
    await scan.async_load()
    return scan
