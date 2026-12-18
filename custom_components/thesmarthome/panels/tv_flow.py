"""Add a THEtv TV (THEtv): found on the network, or entered by address.

1. Home Assistant finds the TV on the network (zeroconf _thetv._tcp) or the user enters its address.
2. The TV shows a six-digit code; the user types it here and chooses the room the TV stands in.
   Home Assistant gives the TV its own login (a long-lived token for the THEtv user), so the
   TV shows the doorbell and the cameras from then on. No QR code or password on the TV.
3. The TV's power button is paired, so that Home Assistant can start the TV and make it visible
   on the network: over the network for a Google TV / Android TV (Android TV Remote), or with an
   IR device and the TV's brand, or learned from the TV's own remote. After that the TV is
   controlled over the network.

An Android TV or Google TV without THEtv (zeroconf _androidtvremote2._tcp) gets a card of its
own instead, "TV without THEtv", with the steps to install it (see tv_scan).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.auth.models import TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url

from . import group, tv_scan
from .const import CONF_HOST, CONF_KIND, DOMAIN, ENTRY_DOMAIN, KIND_TV

SOURCE_ADD_TV = "add_tv"

_LOGGER = logging.getLogger(__name__)

CONF_TV_ID = "tv_id"
CONF_PORT = "port"
CONF_TOKEN_ID = "token_id"
CONF_ROOM = "room"
CONF_CODE = "code"
CONF_EMITTER = "emitter"
TV_PORT = 4940
TV_USER = "THEtv"


def is_tv(data: dict[str, Any]) -> bool:
    return data.get(CONF_KIND) == KIND_TV


class TvPairError(Exception):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


async def tv_post(hass: Any, host: str, port: int, path: str, body: dict[str, Any]) -> dict[str, Any]:
    url = f"http://{host}:{port}{path}"
    try:
        async with async_get_clientsession(hass).post(url, json=body, timeout=aiohttp.ClientTimeout(total=10)) as r:
            return await r.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise TvPairError("tv_cannot_connect") from err


async def async_link(hass: Any, host: str, port: int, tv_id: str, name: str, code: str) -> str:
    """Gives the TV its own login, if the code is the one it shows. Returns the login's ID."""
    try:
        base = get_url(hass, allow_external=False, allow_cloud=False, prefer_external=False)
    except NoURLAvailableError as err:
        raise TvPairError("no_ha_url") from err
    auth = hass.auth
    user = next((u for u in await auth.async_get_users() if u.name == TV_USER and not u.system_generated), None)
    if user is None:
        user = await auth.async_create_user(TV_USER, group_ids=[GROUP_ID_USER])
    refresh = await auth.async_create_refresh_token(
        user,
        client_name=f"THEtv {name} ({tv_id})",
        token_type=TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN,
        access_token_expiration=timedelta(days=3650),
    )
    token = auth.async_create_access_token(refresh)
    try:
        answer = await tv_post(hass, host, port, "/api/ha/pair/finish", {"code": code, "base": base, "token": token})
    except TvPairError:
        auth.async_remove_refresh_token(refresh)
        raise
    if not answer.get("ok"):
        auth.async_remove_refresh_token(refresh)
        raise TvPairError("wrong_code")
    return refresh.id


def entry_args(tv: dict[str, Any]) -> dict[str, Any]:
    """The THEtv entry: title and data."""
    return {
        "title": f"THEtv {tv.get('name', 'TV')}",
        "data": {
            CONF_KIND: KIND_TV,
            CONF_TV_ID: tv[CONF_TV_ID],
            CONF_HOST: tv[CONF_HOST],
            CONF_PORT: tv.get(CONF_PORT, TV_PORT),
            CONF_TOKEN_ID: tv.get(CONF_TOKEN_ID),
            CONF_ROOM: tv.get(CONF_ROOM),
        },
    }


class TvFlowMixin:
    """The TV steps of the config flow (mixed into the panels' flow: one integration, one list)."""

    _tv: dict[str, Any]

    def _tv_init(self) -> None:
        if not hasattr(self, "_tv"):
            self._tv = {}
        if not hasattr(self, "_tv_queue"):
            self._tv_queue = []

    async def _tv_post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return await tv_post(self.hass, self._tv[CONF_HOST], self._tv.get(CONF_PORT, TV_PORT), path, body)

    # -- Found on the network --------------------------------------------------------

    async def _tv_zeroconf(self, discovery_info: Any) -> ConfigFlowResult:
        """A THEtv, or an Android TV that may get THEtv (from THEsmartHome's zeroconf step)."""
        self._tv_init()
        props = discovery_info.properties or {}
        if discovery_info.type == tv_scan.SERVICE_TYPE:
            # An Android TV / Google TV: tv_scan checks whether it runs THEtv, and opens the
            # "TV without THEtv" card if not. This flow ends here, without a card of its own.
            name = tv_scan.service_name(discovery_info.name)
            scan = await tv_scan.async_get(self.hass)
            scan.candidate(tv_scan.key_for(name, props), name, discovery_info.host, str(props.get("md") or ""))
            return self.async_abort(reason="not_a_tv")
        tv_id = str(props.get("id") or "")
        if not tv_id:
            return self.async_abort(reason="not_a_tv")
        # THEtv runs on this TV now: stop asking for it to be installed there.
        scan = await tv_scan.async_get(self.hass)
        scan.thetv_seen(discovery_info.host)
        if scan.adding(discovery_info.host):
            return self.async_abort(reason="already_in_progress")
        await self.async_set_unique_id(f"tv-{tv_id}")
        self._abort_if_unique_id_configured(updates={CONF_HOST: discovery_info.host})
        group.remember(self.hass, group.KIND_TV, {
            group.KEY: f"tv-{tv_id}", CONF_TV_ID: tv_id, CONF_HOST: discovery_info.host,
            CONF_PORT: discovery_info.port or TV_PORT, "name": str(props.get("name") or "TV"),
        })
        if group.joined_other_card(self, group.KIND_TV):
            return self.async_abort(reason="already_in_progress")
        return await self.async_step_tv_found()

    async def async_step_tv_found(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The card. It has no fields, because more TVs can join it while it waits."""
        if user_input is not None:
            return await self.async_step_tv_pick()
        return self.async_show_form(step_id="tv_found", data_schema=vol.Schema({}))

    async def async_step_tv_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Every TV found now: which to add. Each one is paired in turn, with its own code."""
        self._tv_init()
        found = group.pending(self.hass, group.KIND_TV)
        if not found:
            return self.async_abort(reason="already_configured")
        if user_input is None and len(found) > 1:
            options = [
                selector.SelectOptionDict(value=key, label=f"{info['name']} ({info[CONF_HOST]})")
                for key, info in sorted(found.items())
            ]
            return self.async_show_form(
                step_id="tv_pick",
                data_schema=vol.Schema({
                    vol.Required("tvs", default=list(found)): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=options, multiple=True, mode=selector.SelectSelectorMode.LIST)
                    )
                }),
                description_placeholders={"count": str(len(found))},
            )
        chosen = user_input["tvs"] if user_input else list(found)
        self._tv_queue = [dict(found[key]) for key in chosen if key in found]
        if not self._tv_queue:
            return self.async_abort(reason="nothing_chosen")
        return await self._tv_next()

    async def _tv_next(self) -> ConfigFlowResult:
        """Start pairing the next TV from the card."""
        info = self._tv_queue.pop(0)
        self._tv = {CONF_TV_ID: info[CONF_TV_ID], CONF_HOST: info[CONF_HOST], CONF_PORT: info[CONF_PORT], "name": info["name"]}
        return await self.async_step_tv_pair()

    # -- A TV without THEtv: how to install it ---------------------------------------------

    async def async_step_plain_tv_found(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The card. It has no fields, because more TVs can join it while it waits."""
        if user_input is not None:
            return await self.async_step_plain_tv()
        return self.async_show_form(step_id="plain_tv_found", data_schema=vol.Schema({}))

    async def async_step_plain_tv(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Install from Home Assistant, or show the steps for the computer installer."""
        if not (await tv_scan.async_get(self.hass)).visible():
            return self.async_abort(reason="plain_tv_none")
        return self.async_show_menu(step_id="plain_tv", menu_options=["plain_tv_install", "plain_tv_steps"])

    async def async_step_plain_tv_install(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Which TV (if more than one), then the TV's own question, then the install with progress."""
        scan = await tv_scan.async_get(self.hass)
        tvs = scan.visible()
        if not tvs:
            return self.async_abort(reason="plain_tv_none")
        if user_input is None and len(tvs) > 1:
            options = [selector.SelectOptionDict(value=tv["key"], label=f"{tv['name']} ({tv['host']})") for tv in tvs]
            return self.async_show_form(
                step_id="plain_tv_install",
                data_schema=vol.Schema({vol.Required("tv"): selector.SelectSelector(selector.SelectSelectorConfig(options=options))}),
            )
        key = user_input["tv"] if user_input else tvs[0]["key"]
        self._plain_key = key
        return await self.async_step_plain_tv_run()

    async def async_step_plain_tv_run(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        scan = await tv_scan.async_get(self.hass)
        key = self._plain_key
        name = scan.found.get(key, {}).get("name", "TV")
        task = getattr(self, "_plain_task", None)
        if task is None:
            task = self._plain_task = scan.install_task(key)
        if task is not None and not task.done():
            return self.async_show_progress(
                step_id="plain_tv_run", progress_action="thetv_install", progress_task=task,
                description_placeholders={"name": name},
            )
        self._plain_task = None
        return self.async_show_progress_done(next_step_id="plain_tv_result")

    async def async_step_plain_tv_result(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        scan = await tv_scan.async_get(self.hass)
        state = scan.installs.get(self._plain_key, {})
        name = scan.found.get(self._plain_key, {}).get("name", "TV")
        if state.get("step") in ("done", "pair"):
            # Straight on in the same card: the code on the TV and its room, then its power button.
            return await self.async_step_plain_tv_pair()
        if user_input is not None and getattr(self, "_plain_failed_shown", False):
            # Submit on the failure form: try again.
            self._plain_failed_shown = False
            return await self.async_step_plain_tv_run()
        self._plain_failed_shown = True
        return self.async_show_form(
            step_id="plain_tv_result",
            data_schema=vol.Schema({}),
            errors={"base": state.get("error") or "install_failed"},
            description_placeholders={"name": name, "detail": state.get("detail", "")},
        )

    async def async_step_plain_tv_pair(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """THEtv runs on the TV now and shows a code: the code and the room. The power button comes next."""
        from .thetv_install import TvInstallError  # noqa: PLC0415

        scan = await tv_scan.async_get(self.hass)
        key = self._plain_key
        info = scan.found.get(key)
        if info is None:
            return self.async_abort(reason="plain_tv_none")
        if scan.installs.get(key, {}).get("step") != "pair":
            try:
                await scan.pair_start(key)
            except TvInstallError:
                return self.async_abort(reason="tv_cannot_connect")
        errors: dict[str, str] = {}
        if user_input is not None:
            host = info[CONF_HOST]
            try:
                tv = await scan.pair(key, user_input[CONF_CODE].strip(), user_input.get(CONF_ROOM))
            except (TvInstallError, TvPairError) as err:
                errors["base"] = err.key
            else:
                # The TV is added; its power button is set like under Reconfigure.
                self._tv_init()
                self._tv = {
                    CONF_TV_ID: tv["tv_id"], CONF_HOST: host, CONF_PORT: TV_PORT, "name": tv["name"],
                    CONF_ROOM: tv["room"], "reconfigure": True, "added": True,
                }
                return await self.async_step_tv_power()
        return self.async_show_form(
            step_id="plain_tv_pair",
            data_schema=vol.Schema({vol.Required(CONF_CODE): str, vol.Optional(CONF_ROOM): selector.AreaSelector()}),
            description_placeholders={"name": info.get("tv_name") or info.get("name", "TV")},
            errors=errors,
        )

    async def async_step_plain_tv_steps(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The TVs, and the steps to install THEtv. Submit: ask again in a week, except the
        TVs ticked as "not on this TV", which are never asked about again."""
        scan = await tv_scan.async_get(self.hass)
        tvs = scan.visible()
        if not tvs:
            return self.async_abort(reason="plain_tv_none")
        if user_input is not None:
            never = [key for key in user_input.get("never", []) if any(tv["key"] == key for tv in tvs)]
            scan.never_on(never)
            scan.later([tv["key"] for tv in tvs if tv["key"] not in never])
            return self.async_abort(reason="plain_tv_later")
        options = [
            selector.SelectOptionDict(value=tv["key"], label=f"{tv['name']} ({tv['host']})") for tv in tvs
        ]
        return self.async_show_form(
            step_id="plain_tv_steps",
            data_schema=vol.Schema({
                vol.Optional("never", default=[]): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options, multiple=True, mode=selector.SelectSelectorMode.LIST)
                )
            }),
            description_placeholders={
                "tvs": "\n".join(f"- **{tv['name']}** ({tv['host']})" for tv in tvs),
                "url": tv_scan.INSTALL_URL,
            },
        )

    # -- Entered by hand ---------------------------------------------------------------

    async def async_step_tv(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._tv_init()
        errors: dict[str, str] = {}
        if user_input is not None:
            self._tv[CONF_HOST] = user_input[CONF_HOST].strip()
            return await self.async_step_tv_pair()
        return self.async_show_form(step_id="tv", data_schema=vol.Schema({vol.Required(CONF_HOST): str}), errors=errors)

    # -- The code on the TV, and the room --------------------------------------------------

    async def async_step_tv_pair(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is None:
            try:
                info = await self._tv_post("/api/ha/pair/start", {})
            except TvPairError as err:
                return self.async_abort(reason=err.key)
            if not info.get("id"):
                return self.async_abort(reason="tv_cannot_connect")
            self._tv[CONF_TV_ID] = str(info["id"])
            self._tv["name"] = str(info.get("name") or self._tv.get("name") or "TV")
            await self.async_set_unique_id(f"tv-{self._tv[CONF_TV_ID]}")
            self._abort_if_unique_id_configured(updates={CONF_HOST: self._tv[CONF_HOST]})
        else:
            try:
                await self._tv_link(user_input[CONF_CODE].strip())
            except TvPairError as err:
                errors["base"] = err.key
            else:
                self._tv[CONF_ROOM] = user_input.get(CONF_ROOM)
                return await self.async_step_tv_power()
        return self.async_show_form(
            step_id="tv_pair",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CODE): str,
                    vol.Optional(CONF_ROOM): selector.AreaSelector(),
                }
            ),
            description_placeholders={"name": self._tv.get("name", "TV"), "host": self._tv.get(CONF_HOST, "")},
            errors=errors,
        )

    async def _tv_link(self, code: str) -> None:
        """Gives the TV its own login, if the code is the one it shows."""
        self._tv[CONF_TOKEN_ID] = await async_link(
            self.hass, self._tv[CONF_HOST], self._tv.get(CONF_PORT, TV_PORT), self._tv[CONF_TV_ID], self._tv.get("name", "TV"), code
        )

    # -- The power button --------------------------------------------------------------------

    def _emitters(self) -> list[dict[str, Any]]:
        """The house's IR transmitters, the ones in the TV's room first."""
        from .tvs import DATA_TVS  # noqa: PLC0415

        tvs = self.hass.data[DOMAIN][DATA_TVS]
        room = self._tv.get(CONF_ROOM) or tvs.room(self._tv[CONF_TV_ID])
        return sorted(tvs.ir_devices()["emitters"], key=lambda d: (not room or d["room"] != room, d["name"].lower()))

    async def async_step_tv_power(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Which IR transmitter turns the TV on. Its power button is then learned from the TV's own remote."""
        from .tvs import DATA_TVS  # noqa: PLC0415

        tvs = self.hass.data[DOMAIN][DATA_TVS]
        tv_id = self._tv[CONF_TV_ID]
        emitters = self._emitters()
        errors: dict[str, str] = {}
        if user_input is not None:
            emitter = user_input.get(CONF_EMITTER) or "none"
            if emitter == "none":
                return await self.async_step_tv_finish()
            found = next((e for e in emitters if e["id"] == emitter), None)
            if not found or not found["receiver"]:
                errors[CONF_EMITTER] = "no_receiver"
            else:
                tvs.tvs.setdefault(tv_id, {})["name"] = self._tv.get("name")
                tvs.set(tv_id, {"emitter": emitter})
                self._tv["receiver"] = found["receiver"]
                return await self.async_step_tv_learn_ready()
        current = tvs.tvs.get(tv_id, {}).get("emitter")
        ids = [e["id"] for e in emitters]
        options = [
            selector.SelectOptionDict(value=e["id"], label=e["name"] + (f" ({e['roomName']})" if e["roomName"] else ""))
            for e in emitters
        ] + [selector.SelectOptionDict(value="none", label="Hoppa över (gör det senare)")]
        schema = {
            vol.Required(CONF_EMITTER, default=current if current in ids else (ids or ["none"])[0]): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.LIST)
            )
        }
        return self.async_show_form(
            step_id="tv_power", data_schema=vol.Schema(schema), errors=errors,
            description_placeholders={"name": self._tv.get("name", "TV")},
        )

    async def async_step_tv_learn_ready(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Remote in hand: the five seconds start when this is sent."""
        if user_input is not None:
            return await self.async_step_tv_learn()
        receiver = self._tv["receiver"]
        return self.async_show_form(
            step_id="tv_learn_ready", data_schema=vol.Schema({}),
            description_placeholders={"name": self._tv.get("name", "TV"), "device": receiver["name"]},
        )

    async def async_step_tv_learn(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Waits five seconds for the power button of the TV's own remote."""
        from .tvs import DATA_TVS  # noqa: PLC0415

        task = self._tv.get("learn_task")
        if task is None:
            tvs = self.hass.data[DOMAIN][DATA_TVS]
            task = self._tv["learn_task"] = self.hass.async_create_task(tvs.learn(self._tv[CONF_TV_ID], self._tv["receiver"]["id"]))
        if not task.done():
            return self.async_show_progress(
                step_id="tv_learn", progress_action="tv_learn", progress_task=task,
                description_placeholders={"device": self._tv["receiver"]["name"]},
            )
        self._tv.pop("learn_task")
        learned = not task.cancelled() and task.exception() is None and task.result()
        return self.async_show_progress_done(next_step_id="tv_check" if learned else "tv_learn_failed")

    async def async_step_tv_learn_failed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="tv_learn_failed", menu_options=["tv_learn_ready", "tv_power", "tv_finish"])

    # -- Try it ----------------------------------------------------------------------

    async def async_step_tv_check(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="tv_check", menu_options=["tv_test", "tv_finish", "tv_power"],
            description_placeholders={"name": self._tv.get("name", "TV")},
        )

    async def async_step_tv_test(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Turns the TV off, and on again ten seconds later."""
        from .tvs import DATA_TVS  # noqa: PLC0415

        task = self._tv.get("test_task")
        if task is None:
            tvs = self.hass.data[DOMAIN][DATA_TVS]
            task = self._tv["test_task"] = self.hass.async_create_task(tvs.test(self._tv[CONF_TV_ID]))
        if not task.done():
            return self.async_show_progress(step_id="tv_test", progress_action="tv_test", progress_task=task)
        self._tv.pop("test_task")
        sent = not task.cancelled() and task.exception() is None and task.result()
        return self.async_show_progress_done(next_step_id="tv_tested" if sent else "tv_test_failed")

    async def async_step_tv_tested(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="tv_tested", menu_options=["tv_finish", "tv_test", "tv_power"])

    async def async_step_tv_test_failed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="tv_test_failed", menu_options=["tv_power", "tv_test", "tv_finish"])

    async def async_step_tv_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._tv.get("added"):
            return self.async_abort(reason="plain_tv_added", description_placeholders={"name": self._tv.get("name", "TV")})
        if self._tv.get("reconfigure"):
            return self.async_abort(reason="tv_power_saved")
        group.forget(self.hass, group.KIND_TV, f"tv-{self._tv[CONF_TV_ID]}")
        if getattr(self, "_tv_queue", None):
            # More TVs from the card: add this one and pair the next. Take the next TV's ID
            # first: adding an entry ends every flow with the same ID.
            await self.async_set_unique_id(f"tv-{self._tv_queue[0][CONF_TV_ID]}", raise_on_progress=False)
            await self.hass.config_entries.flow.async_init(
                ENTRY_DOMAIN, context={"source": SOURCE_ADD_TV}, data=self._tv_entry_args()
            )
            return await self._tv_next()
        if group.pending(self.hass, group.KIND_TV):
            group.show_again_later(self.hass, group.KIND_TV)
        return self._tv_create()

    async def async_step_add_tv(self, data: dict[str, Any]) -> ConfigFlowResult:
        """A TV paired from a card that had more TVs."""
        await self.async_set_unique_id(f"tv-{data['data'][CONF_TV_ID]}", raise_on_progress=False)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=data["title"], data=data["data"])

    # -- Pairing the power button again, on a TV that is already added --------------------

    async def _tv_reconfigure(self, entry: Any) -> ConfigFlowResult:
        self._tv_init()
        name = entry.title.removeprefix("THEtv ").strip() or "TV"
        self._tv.update({**entry.data, "name": name, "reconfigure": True})
        return await self.async_step_tv_power()

    def _tv_entry_args(self) -> dict[str, Any]:
        return entry_args(self._tv)

    def _tv_create(self) -> ConfigFlowResult:
        return self.async_create_entry(**self._tv_entry_args())
