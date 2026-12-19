"""Websocket commands used by the panel UI.

The UI runs as the panel user (not an administrator) and gets:

  thesmarthome_panels/subscribe   settings + the resolved house, pushed again on change
  thesmarthome_panels/update_house, /update_panel
  thesmarthome_panels/verify_code  the house code, for opening the gate, door, garage
  thesmarthome_panels/admin/unlock, /admin/lock, /admin/set_pin
  thesmarthome_panels/admin/set_people, /admin/set_plates  (only while unlocked)
  thesmarthome_panels/command     restart, shutdown, reload a panel (sent to its agent)
  thesmarthome_panels/wled_colors primary and secondary colour for the room's WLED lights
  thesmarthome_panels/admin/weather_query, /admin/weather_save  add the weather station
                                 to THEsmartHome (only while unlocked)
  thesmarthome_panels/admin/handover_start, _accounts, _owner, _step, _finish
                                 the owner change (see handover.py; only while unlocked)
  thesmarthome_panels/handled     someone dealt with the doorbell or a detection on a panel;
                                 the TVs take the camera away and play again
  thesmarthome_panels/tv/...      the THEtv TVs (THEtv): hello, screen, done, and pairing the
                                 TV's power button with an IR device (ir, set, learn, test)
  thesmarthome_panels/tv/plain_later, /tv/plain_never  a TV without THEtv (see tv_scan): ask
                                 again in a week, or never ask about it again
  thesmarthome_panels/tv/plain_install  install THEtv on it over ADB (house code, unless unlocked)
  thesmarthome_panels/tv/plain_pair_start, /tv/plain_pair  then add it: its code and room
  thesmarthome_panels/sat/list, /sat/add  a Satellite1 found on the network: add it with its
                                 room and a name the user writes (house code, unless unlocked)
  thesmarthome_panels/sat/settings, /sat/save  a Satellite1's settings (only while unlocked)
  thesmarthome_panels/person/role, /person/set_role  the assistant's role for a person, which
                                 follows their voice (only while unlocked)
  thesmarthome_panels/phone/start, /phone/get  write with the phone (see phone_input.py)
  thesmarthome_panels/newpanel/list, /start, /status  a new wall panel found on the network:
                                 installed from this panel (see panel_add.py; house code)
  thesmarthome_panels/panel/reinstall  install a panel again (only while unlocked)
  thesmarthome_panels/wallswitch/list, /get, /save, /entities  a THEwallSwitch: add it (with
                                 sat/add, kind wallswitch) and set up its modules
  thesmarthome_panels/presence/list, /get, /save, /calibrate_co2  an Everything Presence Pro:
                                 add it (sat/add, kind presence_pro), draw its room and zones
                                 and set it up (only while unlocked)
  thesmarthome_panels/admin/keepalive  the admin panel on a computer: someone is working there,
                                 so admin stays unlocked another ten minutes (only while unlocked)
  thesmarthome_panels/admin/openai_get, /admin/openai_set, /admin/openai_use  the OpenAI key:
                                 sets up ChatGPT in Home Assistant, and lets it write the
                                 suggestions (see openai_key.py; only while unlocked)

Admin is unlocked per login with the house code and locks again after
ten minutes or when the UI asks.
"""

from __future__ import annotations

import time
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.util import dt as dt_util

from . import openai_key, phone_input
from .panel_add import adder
from .const import (
    OLD_DOMAIN,
    CONF_HOST,
    CONF_KIND,
    CONF_PANEL_ID,
    DATA_HOUSE,
    DATA_STORE,
    DOMAIN,
    ENTRY_DOMAIN,
    KIND_PANEL,
    SIGNAL_HANDLED,
    SIGNAL_SETTINGS,
)
from .thetv_install import TvInstallError
from .tv_entities import async_restore_tv
from .tv_flow import CONF_TV_ID, TvPairError, is_tv
from .tv_scan import DATA_PLAIN_TVS
from .tvs import DATA_TVS, TvManager

UNLOCK_SECONDS = 600
MAX_TRIES = 5
TRY_WINDOW = 60


def async_register(hass: HomeAssistant) -> None:
    for handler in (
        ws_subscribe,
        ws_update_house,
        ws_update_panel,
        ws_verify_code,
        ws_unlock,
        ws_lock,
        ws_set_pin,
        ws_set_people,
        ws_set_plates,
        ws_command,
        ws_wled_colors,
        ws_weather_query,
        ws_weather_save,
        ws_handover_start,
        ws_handover_accounts,
        ws_handover_owner,
        ws_handover_step,
        ws_handover_finish,
        ws_handled,
        ws_tv_hello,
        ws_tv_screen,
        ws_tv_done,
        ws_tv_ir,
        ws_tv_set,
        ws_tv_learn,
        ws_tv_test,
        ws_tv_restore,
        ws_tv_plain_later,
        ws_tv_plain_never,
        ws_tv_plain_install,
        ws_tv_plain_pair_start,
        ws_tv_plain_pair,
        ws_sat_list,
        ws_sat_add,
        ws_sat_settings,
        ws_sat_save,
        ws_person_role,
        ws_person_set_role,
        ws_phone_start,
        ws_phone_get,
        ws_newpanel_list,
        ws_newpanel_start,
        ws_newpanel_status,
        ws_panel_reinstall,
        ws_wallswitch_list,
        ws_wallswitch_get,
        ws_wallswitch_save,
        ws_entities,
        ws_presence_list,
        ws_presence_get,
        ws_presence_save,
        ws_presence_calibrate_co2,
        ws_keepalive,
        ws_openai_get,
        ws_openai_set,
        ws_openai_use,
    ):
        websocket_api.async_register_command(hass, handler)
        _register_old_name(hass, handler)


def _register_old_name(hass: HomeAssistant, handler: Any) -> None:
    """Also answer the command under its name from before the rename to THEsmartHome.

    THEtv's pages are built into the app on each TV. The app from before the rename
    (Nova) sends theopenhome_panels/... until THEtv is installed on the TV.
    """
    command: str = handler._ws_command  # noqa: SLF001
    if not command.startswith(f"{DOMAIN}/"):
        return
    old = OLD_DOMAIN + command[len(DOMAIN) :]
    schema = handler._ws_schema  # noqa: SLF001
    if schema is False:
        websocket_api.async_register_command(hass, old, handler, False)
        return
    fields = {key: value for key, value in schema.schema.items() if str(key) != "type"}
    fields[vol.Required("type")] = old
    websocket_api.async_register_command(hass, old, handler, vol.Schema(fields, extra=schema.extra))


def _state(connection: websocket_api.ActiveConnection) -> dict[str, Any]:
    """Admin state per login (refresh token): one per panel, as each panel logs in once."""
    admin = connection.hass.data[DOMAIN].setdefault("admin", {})
    return admin.setdefault(connection.refresh_token_id, {"until": 0.0, "tries": []})


def _unlocked(connection: websocket_api.ActiveConnection) -> bool:
    return connection.user.is_admin or _state(connection)["until"] > time.monotonic()


def _payload(hass: HomeAssistant) -> dict[str, Any]:
    data = hass.data[DOMAIN]
    from .agent_link import bt_proxy_name  # noqa: PLC0415

    agents = {
        entry.data[CONF_PANEL_ID]: {
            **entry.runtime_data.public(),
            "bt_name": bt_proxy_name(hass, entry.data[CONF_PANEL_ID]),
        }
        for entry in hass.config_entries.async_loaded_entries(ENTRY_DOMAIN)
        if entry.data.get(CONF_KIND) == KIND_PANEL
    }
    from .plates import recent  # noqa: PLC0415

    return {
        "settings": data[DATA_STORE].public(),
        "house": data[DATA_HOUSE].model,
        "agents": agents,
        "plates_seen": recent(hass),
        "handled": data.get("handled"),
        "unknown_car": data.get("unknown_car"),
        # TVs on the network without THEtv: the panels ask for it to be installed.
        "plain_tvs": data[DATA_PLAIN_TVS].public() if DATA_PLAIN_TVS in data else {"tvs": []},
        # The house's TVs with THEtv (Admin › Enheter on the panels: restore).
        "thetvs": _thetvs(hass),
        # Every other TV: on the network without THEtv, or in Home Assistant (any make).
        "other_tvs": _other_tvs(hass),
    }


def _thetvs(hass: HomeAssistant) -> list[dict[str, Any]]:
    from homeassistant.helpers import area_registry as ar, device_registry as dr  # noqa: PLC0415

    out = []
    for entry in hass.config_entries.async_entries(ENTRY_DOMAIN):
        if not is_tv(entry.data):
            continue
        device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, f"tv-{entry.data[CONF_TV_ID]}")})
        area = ar.async_get(hass).async_get_area(device.area_id) if device and device.area_id else None
        out.append({
            "tv_id": entry.data[CONF_TV_ID], "name": entry.title.removeprefix("THEtv ").strip() or "TV",
            "room": area.name if area else "",
        })
    return sorted(out, key=lambda t: (t["room"], t["name"]))


def _other_tvs(hass: HomeAssistant) -> list[dict[str, Any]]:
    """The house's TVs without THEtv, for Admin › Enheter: the Android TVs and Google TVs found on
    the network (THEtv can be installed on them), and the media players Home Assistant calls a TV
    (Samsung, LG, Sony ...). One TV found both ways is listed once, with its room from Home Assistant.
    A TV with THEtv is left out, also when Home Assistant has it from another integration too."""
    from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er  # noqa: PLC0415

    devices, areas = dr.async_get(hass), ar.async_get(hass)
    thetv_hosts = {
        e.data.get(CONF_HOST) for e in hass.config_entries.async_entries(ENTRY_DOMAIN) if is_tv(e.data)
    } - {None}
    net = hass.data.get(DOMAIN, {}).get(DATA_PLAIN_TVS)
    out: dict[str, dict[str, Any]] = {}
    by_host: dict[str, str] = {}
    for tv in net.everything() if net else []:
        out[tv["key"]] = {
            "key": tv["key"], "name": tv["name"], "room": "", "host": tv["host"], "model": tv.get("model", ""),
            "can_install": True, "ready": (tv.get("install") or {}).get("step") == "ready",
        }
        by_host[tv["host"]] = tv["key"]
    for entry in er.async_get(hass).entities.values():
        if entry.domain != "media_player" or entry.disabled_by or entry.platform in (DOMAIN, ENTRY_DOMAIN):
            continue
        state = hass.states.get(entry.entity_id)
        dc = entry.device_class or entry.original_device_class or (state.attributes.get("device_class") if state else None)
        if dc != "tv":
            continue
        device = devices.async_get(entry.device_id) if entry.device_id else None
        if device and any(i[0] in (DOMAIN, ENTRY_DOMAIN) for i in device.identifiers):
            continue
        cfg = hass.config_entries.async_get_entry(entry.config_entry_id) if entry.config_entry_id else None
        host = (cfg.data.get(CONF_HOST) if cfg else None) or ""
        if host and host in thetv_hosts:
            continue
        area_id = entry.area_id or (device.area_id if device else None)
        area = areas.async_get_area(area_id) if area_id else None
        name = (device.name_by_user or device.name if device else None) or (state.name if state else entry.entity_id)
        key = by_host.get(host) if host else None
        if key:
            out[key].update({"room": area.name if area else "", "entity_id": entry.entity_id})
            continue
        dkey = f"ha-{entry.device_id or entry.entity_id}"
        if dkey in out:
            continue
        out[dkey] = {
            "key": dkey, "name": name, "room": area.name if area else "", "host": host, "model": (device.model or "") if device else "",
            "can_install": False, "ready": False, "entity_id": entry.entity_id,
        }
    return sorted(out.values(), key=lambda t: (t["room"], t["name"].lower()))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/subscribe"})
@callback
def ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    @callback
    def push(_panel_id: str | None = None) -> None:
        connection.send_message(websocket_api.event_message(msg["id"], _payload(hass)))

    unsubs = [async_dispatcher_connect(hass, SIGNAL_SETTINGS, push), async_dispatcher_connect(hass, SIGNAL_HANDLED, push)]
    connection.subscriptions[msg["id"]] = lambda: [u() for u in unsubs]
    connection.send_result(msg["id"])
    push()


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/update_house", vol.Required("patch"): dict})
@callback
def ws_update_house(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    try:
        hass.data[DOMAIN][DATA_STORE].update_house(msg["patch"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/update_panel", vol.Required("panel_id"): str, vol.Required("patch"): dict}
)
@callback
def ws_update_panel(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    store = hass.data[DOMAIN][DATA_STORE]
    if msg["panel_id"] not in store.data["panels"]:
        connection.send_error(msg["id"], "not_found", "Unknown panel")
        return
    try:
        store.update_panel(msg["panel_id"], msg["patch"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"])


def _check(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    code: str,
    first_setup: bool = False,
) -> bool | None:
    """Check the house code, at most MAX_TRIES wrong codes a minute per login. None: too many tries."""
    st = _state(connection)
    now = time.monotonic()
    st["tries"] = [t for t in st["tries"] if now - t < TRY_WINDOW]
    if len(st["tries"]) >= MAX_TRIES:
        connection.send_error(msg["id"], "too_many_tries", "Wait a minute and try again")
        return None
    if hass.data[DOMAIN][DATA_STORE].check_pin(code, first_setup):
        st["tries"] = []
        return True
    st["tries"].append(now)
    return False


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/verify_code", vol.Required("code"): str})
@callback
def ws_verify_code(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    # Opens doors, the gate and the garage: never without a house code that is set.
    ok = _check(hass, connection, msg, msg["code"])
    if ok is not None:
        connection.send_result(msg["id"], {"ok": ok})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/admin/unlock", vol.Required("code"): str})
@callback
def ws_unlock(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    # Before a house code is set, any 4 digits unlock admin, where the code is set.
    ok = _check(hass, connection, msg, msg["code"], first_setup=True)
    if ok is None:
        return
    if ok:
        _state(connection)["until"] = time.monotonic() + UNLOCK_SECONDS
    connection.send_result(msg["id"], {"ok": ok})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/admin/lock"})
@callback
def ws_lock(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    _state(connection)["until"] = 0.0
    connection.send_result(msg["id"])


def _admin(handler):  # type: ignore[no-untyped-def]
    """Refuse the command unless admin is unlocked for this login."""

    @callback
    def wrapper(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
        if not _unlocked(connection):
            connection.send_error(msg["id"], "locked", "Admin is locked")
            return
        handler(hass, connection, msg)

    wrapper.__name__ = handler.__name__
    return wrapper


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/admin/set_pin", vol.Required("old"): str, vol.Required("new"): str}
)
@_admin
def ws_set_pin(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    # The old code counts as a try, so set_pin cannot be used to guess it.
    ok = _check(hass, connection, msg, msg["old"], first_setup=True)
    if ok is None:
        return
    if ok:
        ok = hass.data[DOMAIN][DATA_STORE].set_pin(msg["old"], msg["new"])
    connection.send_result(msg["id"], {"ok": ok})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/admin/set_people", vol.Required("people"): list})
@_admin
def ws_set_people(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    try:
        hass.data[DOMAIN][DATA_STORE].set_people(msg["people"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/admin/set_plates", vol.Required("plates"): list})
@_admin
def ws_set_plates(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    try:
        hass.data[DOMAIN][DATA_STORE].set_plates(msg["plates"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/command",
        vol.Required("panel_id"): str,
        vol.Required("command"): vol.In(["restart", "shutdown", "reload", "bt_proxy_on", "bt_proxy_off"]),
    }
)
@_admin
def ws_command(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    from .agent_link import async_send_command  # noqa: PLC0415

    hass.async_create_task(async_send_command(hass, msg["panel_id"], msg["command"]))
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/wled_colors",
        vol.Required("entity_ids"): [str],
        vol.Required("primary"): vol.All([vol.Coerce(float)], vol.Length(min=2, max=2)),
        vol.Required("secondary"): vol.All([vol.Coerce(float)], vol.Length(min=2, max=2)),
    }
)
@websocket_api.async_response
async def ws_wled_colors(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The colours for WLED effects. Only lights from the WLED integration are touched."""
    from .wled import async_set_colors  # noqa: PLC0415

    done = await async_set_colors(hass, msg["entity_ids"][:20], msg["primary"], msg["secondary"])
    connection.send_result(msg["id"], {"controllers": done})


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/admin/weather_query", vol.Required("brand"): str}
)
@websocket_api.async_response
async def ws_weather_query(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The weather stations Home Assistant has for a brand."""
    from .weather import WeatherError, async_query  # noqa: PLC0415

    if not _unlocked(connection):
        connection.send_error(msg["id"], "locked", "Admin is locked")
        return
    try:
        connection.send_result(msg["id"], await async_query(hass, msg["brand"]))
    except WeatherError as err:
        connection.send_error(msg["id"], str(err), str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/admin/weather_save",
        vol.Required("brand"): str,
        vol.Required("devices"): [str],
        vol.Required("name"): vol.All(str, vol.Length(max=40)),
    }
)
@websocket_api.async_response
async def ws_weather_save(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Add the weather station to THEsmartHome."""
    from .weather import WeatherError, async_save  # noqa: PLC0415

    if not _unlocked(connection):
        connection.send_error(msg["id"], "locked", "Admin is locked")
        return
    try:
        connection.send_result(msg["id"], await async_save(hass, msg["brand"], msg["devices"], msg["name"]))
    except WeatherError as err:
        connection.send_error(msg["id"], str(err), str(err))


# ------------------------------------------------------------------ the owner change (handover.py)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/admin/handover_start", vol.Required("code"): str})
@websocket_api.async_response
async def ws_handover_start(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Hand the house over. The house code is asked for again; the one-time code comes back once."""
    from .handover import HandoverError, async_hand_over  # noqa: PLC0415

    if not _unlocked(connection):
        connection.send_error(msg["id"], "locked", "Admin is locked")
        return
    ok = _check(hass, connection, msg, msg["code"])
    if ok is None:
        return
    if not ok:
        connection.send_error(msg["id"], "wrong_code", "Wrong house code")
        return
    try:
        code = await async_hand_over(hass, connection.user.id)
    except HandoverError as err:
        connection.send_error(msg["id"], err.key, str(err))
        return
    hass.data[DOMAIN]["admin"] = {}  # every panel locks: the seller's unlocked admin ends here
    connection.send_result(msg["id"], {"ok": True, "code": code})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/admin/handover_accounts"})
@_admin
def ws_handover_accounts(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    from .handover import accounts, phone_url  # noqa: PLC0415

    connection.send_result(msg["id"], {"accounts": accounts(hass), "phone_url": phone_url(hass)})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/admin/handover_owner",
        vol.Required("name"): vol.All(str, vol.Length(min=1, max=40)),
        vol.Required("username"): vol.All(str, vol.Length(max=40)),
        vol.Required("password"): vol.All(str, vol.Length(max=128)),
    }
)
@websocket_api.async_response
async def ws_handover_owner(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The new owner's Home Assistant administrator, only while Välkommen hem runs and only once."""
    from .handover import HandoverError, async_make_owner  # noqa: PLC0415

    if not _unlocked(connection):
        connection.send_error(msg["id"], "locked", "Admin is locked")
        return
    try:
        result = await async_make_owner(hass, msg["name"], msg["username"], msg["password"])
    except HandoverError as err:
        connection.send_error(msg["id"], err.key, str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/admin/handover_step", vol.Required("step"): str, vol.Optional("done", default=True): bool}
)
@_admin
def ws_handover_step(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    try:
        hass.data[DOMAIN][DATA_STORE].handover_step(msg["step"], msg["done"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/admin/handover_finish"})
@_admin
def ws_handover_finish(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    store = hass.data[DOMAIN][DATA_STORE]
    if store.data["handover"]["tempPin"]:
        connection.send_error(msg["id"], "temp_pin", "Choose a new house code first")
        return
    store.handover_finish()
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/handled"})
@callback
def ws_handled(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """A panel closed the doorbell or a detection, or someone made a choice there."""
    hass.data[DOMAIN]["handled"] = dt_util.utcnow().isoformat()
    async_dispatcher_send(hass, SIGNAL_HANDLED)
    connection.send_result(msg["id"])


# --- THEtv ---------------------------------------------------------------------------

TV_ID = vol.All(str, vol.Match(r"^[A-Za-z0-9-]{1,40}$"))


def _tvs(hass: HomeAssistant) -> TvManager:
    return hass.data[DOMAIN][DATA_TVS]


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/tv/hello",
        vol.Required("tv_id"): TV_ID,
        vol.Optional("name", default=""): vol.All(str, vol.Length(max=40)),
        vol.Optional("room", default=""): vol.All(str, vol.Length(max=80)),
        vol.Optional("screen", default=True): bool,
    }
)
@callback
def ws_tv_hello(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """A TV is here. Pushed back: its infrared settings, and the doorbell if we turned it on for it."""

    @callback
    def push(info: dict[str, Any]) -> None:
        connection.send_message(websocket_api.event_message(msg["id"], info))

    tvs = _tvs(hass)
    connection.subscriptions[msg["id"]] = lambda: tvs.bye(msg["tv_id"], push)
    connection.send_result(msg["id"])
    tvs.hello(msg["tv_id"], msg["name"], msg["room"], msg["screen"], push)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/tv/screen", vol.Required("tv_id"): TV_ID, vol.Required("on"): bool})
@callback
def ws_tv_screen(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    _tvs(hass).screen(msg["tv_id"], msg["on"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/tv/done", vol.Required("tv_id"): TV_ID, vol.Optional("off", default=True): bool}
)
@websocket_api.async_response
async def ws_tv_done(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The TV's camera went away; a TV we turned on is turned off again unless off is false."""
    connection.send_result(msg["id"])
    await _tvs(hass).done(msg["tv_id"], msg["off"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/tv/ir", vol.Required("tv_id"): TV_ID})
@callback
def ws_tv_ir(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The IR transmitters in the house (each with the receiver its learning listens on), and what this TV uses."""
    tvs = _tvs(hass)
    connection.send_result(msg["id"], {**tvs.ir_devices(), "tv": tvs.public(msg["tv_id"])})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/tv/set",
        vol.Required("tv_id"): TV_ID,
        vol.Required("patch"): {
            vol.Optional("emitter"): vol.Any(None, str),
        },
    }
)
@callback
def ws_tv_set(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    _tvs(hass).set(msg["tv_id"], msg["patch"])
    connection.send_result(msg["id"], _tvs(hass).public(msg["tv_id"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/tv/learn", vol.Required("tv_id"): TV_ID, vol.Optional("receiver"): str})
@websocket_api.async_response
async def ws_tv_learn(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Waits five seconds for the power button of the TV's own remote, pointed at the TV's IR transmitter."""
    try:
        ok = await _tvs(hass).learn(msg["tv_id"], msg.get("receiver"))
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "failed", str(err))
        return
    connection.send_result(msg["id"], {"learned": ok})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/tv/test", vol.Required("tv_id"): TV_ID})
@websocket_api.async_response
async def ws_tv_test(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Turns the TV off and on again, to see that the code and the IR device work."""
    connection.send_result(msg["id"], {"sent": await _tvs(hass).test(msg["tv_id"])})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/tv/restore", vol.Required("tv_id"): TV_ID})
@websocket_api.async_response
async def ws_tv_restore(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Admin (unlocked): the TV back as it was before THEtv, from its backup, and removed from the house.
    Can take up to two minutes, when the TV asks "Allow USB debugging?" again."""
    if not _unlocked(connection):
        connection.send_error(msg["id"], "locked", "Admin is locked")
        return
    entry = next((e for e in hass.config_entries.async_entries(ENTRY_DOMAIN) if e.unique_id == f"tv-{msg['tv_id']}"), None)
    if entry is None:
        connection.send_error(msg["id"], "not_found", "No such TV")
        return
    try:
        await async_restore_tv(hass, entry)
    except TvInstallError as err:
        connection.send_result(msg["id"], {"ok": False, "error": err.key})
        return
    connection.send_result(msg["id"], {"ok": True})


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/tv/plain_later", vol.Required("keys"): [vol.All(str, vol.Length(max=120))]}
)
@callback
def ws_tv_plain_later(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Ask again in a week about these TVs without THEtv."""
    hass.data[DOMAIN][DATA_PLAIN_TVS].later(msg["keys"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/tv/plain_never", vol.Required("keys"): [vol.All(str, vol.Length(max=120))]}
)
@callback
def ws_tv_plain_never(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """These TVs keep their own home screen: never ask about them again."""
    hass.data[DOMAIN][DATA_PLAIN_TVS].never_on(msg["keys"])
    connection.send_result(msg["id"])


KEY = vol.All(str, vol.Length(max=120))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/tv/plain_install", vol.Required("key"): KEY, vol.Optional("code", default=""): str}
)
@callback
def ws_tv_plain_install(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Install THEtv on a TV that runs its own home screen. Takes the house code.
    The progress comes with the panels' payload (plain_tvs.tvs[].install)."""
    if not _code_ok(hass, connection, msg):
        return
    started = hass.data[DOMAIN][DATA_PLAIN_TVS].install_task(msg["key"]) is not None
    connection.send_result(msg["id"], {"ok": True, "started": started})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/tv/plain_pair_start", vol.Required("key"): KEY})
@websocket_api.async_response
async def ws_tv_plain_pair_start(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """THEtv was installed from here: the TV shows its code."""
    scan = hass.data[DOMAIN][DATA_PLAIN_TVS]
    if not scan.can_pair(msg["key"]):
        connection.send_error(msg["id"], "not_installed", "THEtv does not run on this TV")
        return
    try:
        await scan.pair_start(msg["key"])
    except TvInstallError as err:
        connection.send_error(msg["id"], err.key, str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/tv/plain_pair",
        vol.Required("key"): KEY,
        vol.Required("code"): vol.All(str, vol.Length(max=12)),
        vol.Optional("room"): vol.Any(None, vol.All(str, vol.Length(max=80))),
        vol.Optional("house_code", default=""): str,
    }
)
@websocket_api.async_response
async def ws_tv_plain_pair(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Add the TV with the code on its screen and the room chosen on the panel. Takes the house code too."""
    scan = hass.data[DOMAIN][DATA_PLAIN_TVS]
    if not _code_ok(hass, connection, msg, "house_code", "wrong_house_code"):
        return
    if scan.installs.get(msg["key"], {}).get("step") != "pair":
        connection.send_error(msg["id"], "not_installed", "The TV does not show a code")
        return
    try:
        tv = await scan.pair(msg["key"], msg["code"].strip(), msg.get("room"))
    except (TvInstallError, TvPairError) as err:
        connection.send_result(msg["id"], {"ok": False, "error": err.key})
        return
    # Next, the panel pairs the TV's power button with an IR transmitter (tv/ir, tv/set, tv/learn, tv/test).
    connection.send_result(msg["id"], {"ok": True, **tv})


# -- THEsmartHome: Satellite1 and the assistant's roles ------------------------------------------
# THEsmartHome (the other integration) does the work; see its panel_api.py.

ROLE = vol.Schema(
    {
        vol.Optional("child"): bool,
        vol.Optional("age"): vol.Any(None, vol.All(int, vol.Range(min=2, max=18))),
        vol.Optional("roles"): [vol.All(str, vol.Length(max=20))],
        vol.Optional("instructions"): vol.All(str, vol.Length(max=2000)),
        vol.Optional("control"): bool,
        vol.Optional("person"): vol.All(str, vol.Length(max=80)),
    }
)
NAME = vol.All(str, vol.Length(max=60))
AREA = vol.Any(None, vol.All(str, vol.Length(max=80)))


def _panel_api(connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> Any:
    api = connection.hass.data.get("thesmarthome", {}).get("panel_api")
    if api is None:
        connection.send_error(msg["id"], "no_thesmarthome", "THEsmartHome is not set up")
    return api


def _api_error(connection: websocket_api.ActiveConnection, msg: dict[str, Any], err: Exception) -> None:
    connection.send_result(msg["id"], {"ok": False, "error": getattr(err, "key", "failed")})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/sat/list"})
@callback
def ws_sat_list(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """New Satellite1 on the network (the panels ask to add them) and those in the house."""
    api = hass.data.get("thesmarthome", {}).get("panel_api")
    if api is None:
        connection.send_result(msg["id"], {"available": False, "found": [], "added": []})
        return
    connection.send_result(msg["id"], {"available": True, "found": api.found(), "added": api.satellites()})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/sat/add",
        vol.Required("mac"): vol.All(str, vol.Length(max=40)),
        vol.Optional("kind", default="satellite1"): vol.In(["satellite1", "wallswitch", "presence_pro"]),
        vol.Required("name"): NAME,
        vol.Optional("area"): AREA,
        vol.Optional("code", default=""): str,
    }
)
@websocket_api.async_response
async def ws_sat_add(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Add a Satellite1 with the room and the name chosen on the panel. Takes the house code."""
    if (api := _panel_api(connection, msg)) is None:
        return
    if not _code_ok(hass, connection, msg):
        return
    try:
        entry_id = await api.add(msg["mac"], msg["name"], msg.get("area"), msg["kind"])
    except Exception as err:  # noqa: BLE001 -- PanelApiError or a failing add, shown on the panel
        _api_error(connection, msg, err)
        return
    connection.send_result(msg["id"], {"ok": True, "entry_id": entry_id})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/sat/settings", vol.Required("entry_id"): str})
@_admin
def ws_sat_settings(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (api := _panel_api(connection, msg)) is None:
        return
    try:
        settings = api.settings(msg["entry_id"])
    except Exception as err:  # noqa: BLE001
        _api_error(connection, msg, err)
        return
    connection.send_result(msg["id"], {"ok": True, **settings})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/sat/save",
        vol.Required("entry_id"): str,
        vol.Required("patch"): {
            vol.Optional("name"): NAME,
            vol.Optional("area"): AREA,
            vol.Optional("voice"): {str: vol.Any(str, int, float, bool)},
            vol.Optional("reply"): vol.All(str, vol.Length(max=20)),
            vol.Optional("role"): ROLE,
        },
    }
)
@_admin
def ws_sat_save(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (api := _panel_api(connection, msg)) is None:
        return

    async def save() -> None:
        try:
            await api.save(msg["entry_id"], msg["patch"])
        except Exception as err:  # noqa: BLE001
            _api_error(connection, msg, err)
            return
        connection.send_result(msg["id"], {"ok": True})

    hass.async_create_task(save())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/person/role", vol.Required("name"): NAME})
@_admin
def ws_person_role(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (api := _panel_api(connection, msg)) is None:
        return
    connection.send_result(msg["id"], {"ok": True, "role": api.person_role(msg["name"])})


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/person/set_role", vol.Required("name"): NAME, vol.Required("role"): ROLE}
)
@_admin
def ws_person_set_role(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (api := _panel_api(connection, msg)) is None:
        return
    try:
        api.set_person_role(msg["name"], msg["role"])
    except Exception as err:  # noqa: BLE001
        _api_error(connection, msg, err)
        return
    connection.send_result(msg["id"], {"ok": True})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/phone/start",
        vol.Required("title"): vol.All(str, vol.Length(max=80)),
        vol.Required("fields"): vol.All(
            [{
                vol.Required("key"): vol.All(str, vol.Length(max=40)),
                vol.Required("label"): vol.All(str, vol.Length(max=80)),
                vol.Optional("value"): vol.All(str, vol.Length(max=2000)),
                vol.Optional("multiline"): bool,
                vol.Optional("secret"): bool,
            }],
            vol.Length(min=1, max=phone_input.MAX_FIELDS),
        ),
        vol.Optional("origin"): vol.All(str, vol.Length(max=200)),
    }
)
@callback
def ws_phone_start(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    connection.send_result(msg["id"], phone_input.start(hass, msg["title"], msg["fields"], msg.get("origin")))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/phone/get", vol.Required("token"): vol.All(str, vol.Length(max=64))})
@callback
def ws_phone_get(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    res = phone_input.result(hass, msg["token"])
    if res["values"] is not None:
        phone_input.forget(hass, msg["token"])  # read once
    connection.send_result(msg["id"], res)


def _code_ok(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    key: str = "code",
    error: str = "wrong_code",
) -> bool:
    """The house code, for every device found and added from a panel, also with Admin unlocked.
    Sends the answer itself when it is not. (With no house code set yet, as for Admin: any four digits.)"""
    ok = _check(hass, connection, msg, msg.get(key, ""), first_setup=True)
    if ok is False:
        connection.send_result(msg["id"], {"ok": False, "error": error})
    return bool(ok)


# -- A new wall panel ---------------------------------------------------------------------

@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/newpanel/list"})
@callback
def ws_newpanel_list(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    connection.send_result(msg["id"], {"found": adder(hass).found()})


LOGIN = vol.All(str, vol.Length(min=1, max=200))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/newpanel/start",
        vol.Required("key"): vol.All(str, vol.Length(max=80)),
        vol.Required("name"): vol.All(str, vol.Strip, vol.Length(min=1, max=40)),
        vol.Optional("room"): AREA,
        vol.Required("username"): LOGIN,
        vol.Required("password"): LOGIN,
        vol.Optional("code", default=""): str,
    }
)
@callback
def ws_newpanel_start(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Install a new panel. Only this login sees the steps (newpanel/status)."""
    if not _code_ok(hass, connection, msg):
        return
    started = adder(hass).start(
        msg["key"], msg["name"], msg.get("room"), msg["username"], msg["password"], connection.refresh_token_id or ""
    )
    connection.send_result(msg["id"], {"ok": started, **({} if started else {"error": "not_found"})})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/newpanel/status", vol.Required("key"): vol.All(str, vol.Length(max=80))})
@callback
def ws_newpanel_status(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    connection.send_result(msg["id"], {"status": adder(hass).status(msg["key"], connection.refresh_token_id or "")})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/panel/reinstall",
        vol.Required("panel_id"): vol.All(str, vol.Length(max=80)),
        vol.Required("username"): LOGIN,
        vol.Required("password"): LOGIN,
    }
)
@_admin
def ws_panel_reinstall(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    started = adder(hass).reinstall(msg["panel_id"], msg["username"], msg["password"], connection.refresh_token_id or "")
    connection.send_result(msg["id"], {"ok": started})


# -- THEwallSwitch --------------------------------------------------------------------------

@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/wallswitch/list"})
@callback
def ws_wallswitch_list(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    api = hass.data.get("thesmarthome", {}).get("panel_api")
    if api is None or not hasattr(api, "wallswitches"):
        connection.send_result(msg["id"], {"available": False, "found": [], "added": []})
        return
    connection.send_result(msg["id"], {"available": True, "found": api.found("wallswitch"), "added": api.wallswitches()})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/wallswitch/get", vol.Required("entry_id"): str})
@_admin
def ws_wallswitch_get(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (api := _panel_api(connection, msg)) is None:
        return
    try:
        got = api.wallswitch(msg["entry_id"])
    except Exception as err:  # noqa: BLE001
        _api_error(connection, msg, err)
        return
    connection.send_result(msg["id"], {"ok": True, **got})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/wallswitch/save",
        vol.Required("entry_id"): str,
        vol.Required("patch"): {
            vol.Optional("name"): NAME,
            vol.Optional("area"): AREA,
            vol.Optional("modules"): vol.All({vol.Coerce(str): dict}, vol.Length(max=8)),
        },
    }
)
@_admin
def ws_wallswitch_save(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (api := _panel_api(connection, msg)) is None:
        return

    async def save() -> None:
        try:
            await api.save_wallswitch(msg["entry_id"], msg["patch"])
        except Exception as err:  # noqa: BLE001
            _api_error(connection, msg, err)
            return
        connection.send_result(msg["id"], {"ok": True})

    hass.async_create_task(save())


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/entities", vol.Required("domains"): vol.All([vol.All(str, vol.Length(max=30))], vol.Length(max=10))}
)
@_admin
def ws_entities(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """What a THEwallSwitch module can control: [{entity_id, name, area, options}]."""
    if (api := _panel_api(connection, msg)) is None:
        return
    connection.send_result(msg["id"], {"entities": api.entities(msg["domains"])})


# -- Everything Presence Pro ----------------------------------------------------------------

POINT = vol.All([vol.Coerce(float)], vol.Length(min=2, max=2))
POLYGON = vol.All([POINT], vol.Length(max=20))
ZONE_KEYS = ("zone_1", "zone_2", "zone_3", "zone_4", "exclusion_1", "exclusion_2")


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/presence/list"})
@callback
def ws_presence_list(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    api = hass.data.get("thesmarthome", {}).get("panel_api")
    if api is None or not hasattr(api, "presences"):
        connection.send_result(msg["id"], {"available": False, "found": [], "added": []})
        return
    connection.send_result(msg["id"], {"available": True, "found": api.found("presence_pro"), "added": api.presences()})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/presence/get", vol.Required("entry_id"): str})
@_admin
def ws_presence_get(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (api := _panel_api(connection, msg)) is None:
        return
    try:
        got = api.presence(msg["entry_id"])
    except Exception as err:  # noqa: BLE001
        _api_error(connection, msg, err)
        return
    connection.send_result(msg["id"], {"ok": True, **got})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/presence/save",
        vol.Required("entry_id"): str,
        vol.Required("patch"): {
            vol.Optional("name"): NAME,
            vol.Optional("area"): AREA,
            vol.Optional("room"): POLYGON,
            vol.Optional("zones"): {vol.In(ZONE_KEYS): POLYGON},
            vol.Optional("settings"): vol.All({vol.All(str, vol.Length(max=40)): vol.Any(bool, int, float, vol.All(str, vol.Length(max=60)))}, vol.Length(max=40)),
        },
    }
)
@_admin
def ws_presence_save(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (api := _panel_api(connection, msg)) is None:
        return

    async def save() -> None:
        try:
            await api.save_presence(msg["entry_id"], msg["patch"])
        except Exception as err:  # noqa: BLE001
            _api_error(connection, msg, err)
            return
        connection.send_result(msg["id"], {"ok": True})

    hass.async_create_task(save())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/presence/calibrate_co2", vol.Required("entry_id"): str})
@_admin
def ws_presence_calibrate_co2(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (api := _panel_api(connection, msg)) is None:
        return

    async def calibrate() -> None:
        try:
            await api.calibrate_co2(msg["entry_id"])
        except Exception as err:  # noqa: BLE001
            _api_error(connection, msg, err)
            return
        connection.send_result(msg["id"], {"ok": True})

    hass.async_create_task(calibrate())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/admin/keepalive"})
@_admin
def ws_keepalive(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    st = _state(connection)
    if st["until"] > time.monotonic():
        st["until"] = time.monotonic() + UNLOCK_SECONDS
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/admin/openai_get"})
@_admin
def ws_openai_get(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    connection.send_result(msg["id"], openai_key.status(hass))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/admin/openai_set", vol.Required("api_key"): vol.All(str, vol.Length(max=400))}
)
@_admin
def ws_openai_set(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    async def save() -> None:
        connection.send_result(msg["id"], await openai_key.async_set_key(hass, msg["api_key"]))

    hass.async_create_task(save())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/admin/openai_use", vol.Required("use"): bool})
@_admin
def ws_openai_use(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    async def use() -> None:
        connection.send_result(msg["id"], await openai_key.async_use(hass, msg["use"]))

    hass.async_create_task(use())
