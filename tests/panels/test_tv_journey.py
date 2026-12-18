"""A new TV, start to end, the way a wall panel (touch only, not an administrator) does it:

found on the network without THEtv -> installed with the house code -> added with the code on
the TV and a room -> its power button learned on a chosen IR transmitter and tested -> later
restored from its backup (after the TV got a new address), and gone from Home Assistant.
"""

from __future__ import annotations

from ipaddress import ip_address
import sys
import types
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.panels import tv_scan
from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN
from custom_components.thesmarthome.panels.thetv_install import THETV
from custom_components.thesmarthome.panels.tvs import DATA_TVS

from .test_thetv_install import FakeTv, _connect
from .test_tvs import _fake_infrared

LAUNCHER = "com.google.android.apps.tv.launcherx/.home.HomeActivity"


class SerialTv(FakeTv):
    """A TV with a serial number (its backup follows it to a new address)."""

    async def shell(self, command: str, **kw: Any) -> str:
        if command == "getprop ro.serialno":
            return "GZ1234567"
        return await super().shell(command, **kw)


async def test_new_tv_from_found_to_restored(
    hass: HomeAssistant, hass_ws_client: Any, hass_read_only_access_token: str, aioclient_mock: Any, tmp_path: Any
) -> None:
    await async_setup_component(hass, "http", {})
    hass.config.internal_url = "http://192.168.1.2:8123"
    vardagsrum = ar.async_get(hass).async_create("Vardagsrum")
    kok = ar.async_get(hass).async_create("Kök")
    panel = MockConfigEntry(domain=ENTRY_DOMAIN, title="Entré", unique_id="panel-entre", data={"kind": "panel", "panel_id": "panel-entre", "host": "10.0.50.22"})
    panel.add_to_hass(hass)
    assert await hass.config_entries.async_setup(panel.entry_id)
    await hass.async_block_till_done()
    hass.data[DOMAIN]["store"].set_pin("0000", "4321")
    # Two IR transmitters: one in the kitchen (it cannot listen), one in the living room with a receiver.
    reg = er.async_get(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=panel.entry_id, identifiers={("esphome", "ir-vardagsrum")})
    for domain_id, uid, device in (("vardagsrum_ir", "ir-v", dev.id), ("vardagsrum_ir_mottagare", "ir-v-rx", dev.id), ("kok_ir", "ir-k", None)):
        reg.async_get_or_create("infrared", "esphome", uid, suggested_object_id=domain_id, device_id=device)
    dr.async_get(hass).async_update_device(dev.id, area_id=vardagsrum.id)
    reg.async_update_entity("infrared.kok_ir", area_id=kok.id)
    tv = SerialTv()
    apk = tmp_path / "THEtv.apk"
    apk.write_bytes(b"PK")

    # 1. The TV comes on the network: it announces Android TV Remote, THEtv does not answer.
    found = ZeroconfServiceInfo(
        ip_address=ip_address("192.168.1.51"), ip_addresses=[], port=6466, hostname="android-1.local.",
        type="_androidtvremote2._tcp.local.", name="Vardagsrum TV._androidtvremote2._tcp.local.", properties={"bt": "AA:BB"},
    )
    with patch.object(tv_scan, "PROBE_DELAYS", (0,)), patch.object(tv_scan, "thetv_answers", AsyncMock(return_value=False)):
        await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=found)
        await hass.async_block_till_done()

    # The panel (not an administrator) gets it with the house's data.
    ws = await hass_ws_client(hass, hass_read_only_access_token)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/subscribe"})
    assert (await ws.receive_json())["success"]
    plain = (await ws.receive_json())["event"]["plain_tvs"]["tvs"]
    assert [t["name"] for t in plain] == ["Vardagsrum TV"]
    key = plain[0]["key"]

    async def call(n: int, msg: dict[str, Any]) -> dict[str, Any]:
        await ws.send_json({"id": n, **msg, "type": f"{DOMAIN}/{msg['type']}"})
        while True:
            reply = await ws.receive_json()
            if reply.get("id") == n and reply["type"] == "result":
                return reply

    aioclient_mock.post("http://192.168.1.51:4940/api/ha/pair/start", json={"id": "ab12", "name": "Vardagsrum TV"})

    # 2. Install THEtv: a wrong house code does nothing, the right one starts it.
    assert (await call(2, {"type": "tv/plain_install", "key": key, "code": "1111"}))["result"] == {"ok": False, "error": "wrong_code"}
    with _connect(tv), patch("custom_components.thesmarthome.panels.thetv_install.apk_path", return_value=apk):
        assert (await call(3, {"type": "tv/plain_install", "key": key, "code": "4321"}))["result"]["started"]
        await hass.async_block_till_done(wait_background_tasks=True)
    # Straight on, THEtv shows its code on the TV: the panel shows its keypad.
    assert tv_scan.get(hass).installs[key]["step"] == "pair"
    assert tv.home == f"{THETV}/.MainActivity" and LAUNCHER.split("/")[0] in tv.disabled

    # THEtv starts and announces itself: the TV stays on the panel until it is added.
    thetv = ZeroconfServiceInfo(
        ip_address=ip_address("192.168.1.51"), ip_addresses=[], port=4940, hostname="thetv-app.local.",
        type="_thetv._tcp.local.", name="Vardagsrum TV._thetv._tcp.local.", properties={"id": "ab12", "name": "Vardagsrum TV"},
    )
    await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=thetv)
    await hass.async_block_till_done()
    assert [t["key"] for t in tv_scan.get(hass).visible()] == [key]

    # 3. Add the TV: the code on it, from the panel's keypad, and the room's chip.

    async def finish(method, url, data):  # noqa: ANN001, ANN202
        from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

        return AiohttpClientMockResponse(method, url, json={"ok": data["code"] == "482913"})

    aioclient_mock.post("http://192.168.1.51:4940/api/ha/pair/finish", side_effect=finish)
    # The house code again, for adding the TV.
    no_code = await call(5, {"type": "tv/plain_pair", "key": key, "code": "482913", "room": vardagsrum.id})
    assert no_code["result"] == {"ok": False, "error": "wrong_house_code"}
    wrong = await call(6, {"type": "tv/plain_pair", "key": key, "code": "000000", "room": vardagsrum.id, "house_code": "4321"})
    assert wrong["result"] == {"ok": False, "error": "wrong_code"}
    added = (await call(7, {"type": "tv/plain_pair", "key": key, "code": "482913", "room": vardagsrum.id, "house_code": "4321"}))["result"]
    assert added == {"ok": True, "tv_id": "ab12", "name": "Vardagsrum TV", "room": vardagsrum.id}
    await hass.async_block_till_done()
    entry = next(e for e in hass.config_entries.async_entries(ENTRY_DOMAIN) if e.unique_id == "tv-ab12")
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "tv-ab12")})
    assert device.area_id == vardagsrum.id
    assert tv_scan.get(hass).visible() == []
    # No card is left in Home Assistant for the same TV.
    assert not [f for f in hass.config_entries.flow.async_progress() if f["context"].get("unique_id") == "tv-ab12"]

    # 4. Its power button: the transmitters, the room's first; learned in five seconds; tested.
    sent: list = []
    listeners: dict = {}
    infrared = _fake_infrared(sent, listeners)
    infrared.async_get_emitters = lambda hass: ["infrared.kok_ir", "infrared.vardagsrum_ir"]
    infrared.async_get_receivers = lambda hass: ["infrared.vardagsrum_ir_mottagare"]
    hass.config.components.add("infrared")
    with patch.dict(sys.modules, {"homeassistant.components.infrared": infrared}):
        import homeassistant.components as comps

        setattr(comps, "infrared", infrared)
        ir = (await call(8, {"type": "tv/ir", "tv_id": "ab12"}))["result"]
        byid = {e["id"]: e for e in ir["emitters"]}
        assert byid["infrared.vardagsrum_ir"]["room"] == vardagsrum.id
        assert byid["infrared.vardagsrum_ir"]["receiver"] == {"id": "infrared.vardagsrum_ir_mottagare", "name": "infrared.vardagsrum_ir_mottagare", "same": True}
        assert byid["infrared.kok_ir"]["receiver"]["same"] is False  # learned with the house's receiver
        assert (await call(9, {"type": "tv/set", "tv_id": "ab12", "patch": {"emitter": "infrared.vardagsrum_ir"}}))["success"]
        await ws.send_json({"id": 10, "type": f"{DOMAIN}/tv/learn", "tv_id": "ab12"})
        for _ in range(20):
            if listeners:
                break
            await hass.async_block_till_done()
        timings = [9000, -4500, 560, -560, 560, -1690, 560, -560, 560]
        listeners["infrared.vardagsrum_ir_mottagare"](types.SimpleNamespace(timings=timings, modulation=38000))
        while (reply := await ws.receive_json()).get("id") != 10:
            pass
        assert reply["result"] == {"learned": True}
        with patch("custom_components.thesmarthome.panels.tvs.asyncio.sleep"):
            assert (await call(11, {"type": "tv/test", "tv_id": "ab12"}))["result"] == {"sent": True}
        assert [s[0] for s in sent] == ["infrared.vardagsrum_ir", "infrared.vardagsrum_ir"]
        assert sent[0][1] == timings
        delattr(comps, "infrared")

    # 5. Months later the TV has a new address. THEtv announces it, and Restore TV puts the TV back.
    moved = ZeroconfServiceInfo(
        ip_address=ip_address("192.168.1.77"), ip_addresses=[], port=4940, hostname="thetv-app.local.",
        type="_thetv._tcp.local.", name="Vardagsrum TV._thetv._tcp.local.", properties={"id": "ab12", "name": "Vardagsrum TV"},
    )
    await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=moved)
    await hass.async_block_till_done()
    assert hass.config_entries.async_get_entry(entry.entry_id).data["host"] == "192.168.1.77"
    button = next(
        e.entity_id for e in er.async_entries_for_config_entry(reg, entry.entry_id) if e.translation_key == "tv_restore_home"
    )
    hosts: list[str] = []

    async def connect(hass: HomeAssistant, host: str, on_approve: Any = None) -> Any:
        from custom_components.thesmarthome.panels.thetv_install import Tv

        hosts.append(host)
        return Tv(tv)

    with patch("custom_components.thesmarthome.panels.thetv_install.connect", connect):
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
        await hass.async_block_till_done()
    assert hosts == ["192.168.1.77"]
    assert tv.home == LAUNCHER and tv.disabled == set() and tv.uninstalled
    assert tv.settings["screensaver_components"] == "com.google.android.backdrop/.Backdrop"
    # The TV and its login are gone from Home Assistant.
    assert hass.config_entries.async_get_entry(entry.entry_id) is None
    assert not [t for u in await hass.auth.async_get_users() if u.name == "THEtv" for t in u.refresh_tokens.values() if "ab12" in (t.client_name or "")]
    assert "ab12" not in hass.data[DOMAIN][DATA_TVS].tvs


async def test_installed_tv_is_still_offered_after_a_restart(hass: HomeAssistant, tmp_path: Any) -> None:
    """THEtv installed, then Home Assistant restarts before the TV is added: the panel can still add it."""
    from custom_components.thesmarthome.panels.tv_scan import PlainTvs

    scan = PlainTvs(hass)
    await scan.async_load()
    saved: dict = {}
    scan.found["plaintv-aa:bb"] = {"key": "plaintv-aa:bb", "name": "Vardagsrum TV", "host": "192.168.1.51", "model": ""}
    with patch.object(scan._store, "async_delay_save", lambda data, _delay: saved.update(data())):
        scan._step("plaintv-aa:bb", "done")
    again = PlainTvs(hass)
    with patch.object(again._store, "async_load", AsyncMock(return_value=saved)):
        await again.async_load()
    assert [(t["key"], t["install"]["step"]) for t in again.visible()] == [("plaintv-aa:bb", "done")]
    # THEtv announcing itself does not hide it: it is waiting to be added.
    again.thetv_seen("192.168.1.51")
    assert again.visible()
    # Added from the card in Home Assistant instead: no longer offered on the panels.
    MockConfigEntry(domain=ENTRY_DOMAIN, unique_id="tv-ab12", data={"kind": "tv", "tv_id": "ab12", "host": "192.168.1.51"}).add_to_hass(hass)
    assert again.visible() == []


async def test_tv_with_thetv_added_and_restored_from_a_panel(
    hass: HomeAssistant, hass_ws_client: Any, hass_read_only_access_token: str, aioclient_mock: Any
) -> None:
    """THEtv installed with the computer: added from a panel's pop-up; later restored from Admin › Enheter."""
    await async_setup_component(hass, "http", {})
    hass.config.internal_url = "http://192.168.1.2:8123"
    sovrum = ar.async_get(hass).async_create("Sovrum")
    panel = MockConfigEntry(domain=ENTRY_DOMAIN, title="Entré", unique_id="panel-entre", data={"kind": "panel", "panel_id": "panel-entre", "host": "10.0.50.22"})
    panel.add_to_hass(hass)
    assert await hass.config_entries.async_setup(panel.entry_id)
    await hass.async_block_till_done()
    hass.data[DOMAIN]["store"].set_pin("0000", "4321")
    thetv = ZeroconfServiceInfo(
        ip_address=ip_address("192.168.1.60"), ip_addresses=[], port=4940, hostname="thetv-app.local.",
        type="_thetv._tcp.local.", name="Sovrum TV._thetv._tcp.local.", properties={"id": "cd34", "name": "Sovrum TV"},
    )
    await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=thetv)
    await hass.async_block_till_done()
    aioclient_mock.post("http://192.168.1.60:4940/api/ha/pair/start", json={"id": "cd34", "name": "Sovrum TV"})
    aioclient_mock.post("http://192.168.1.60:4940/api/ha/pair/finish", json={"ok": True})

    ws = await hass_ws_client(hass, hass_read_only_access_token)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/subscribe"})
    assert (await ws.receive_json())["success"]
    first = (await ws.receive_json())["event"]
    assert [(t["key"], t["install"]["step"]) for t in first["plain_tvs"]["tvs"]] == [("tv-cd34", "ready")]
    assert first["thetvs"] == []

    async def call(n: int, msg: dict[str, Any]) -> dict[str, Any]:
        await ws.send_json({"id": n, **msg, "type": f"{DOMAIN}/{msg['type']}"})
        while True:
            reply = await ws.receive_json()
            if reply.get("id") == n and reply["type"] == "result":
                return reply

    assert (await call(2, {"type": "tv/plain_pair_start", "key": "tv-cd34"}))["success"]
    added = (await call(3, {"type": "tv/plain_pair", "key": "tv-cd34", "code": "123456", "room": sovrum.id, "house_code": "4321"}))["result"]
    assert added == {"ok": True, "tv_id": "cd34", "name": "Sovrum TV", "room": sovrum.id}
    await hass.async_block_till_done()
    payload = hass.data[DOMAIN]
    from custom_components.thesmarthome.panels.websocket import _payload

    assert _payload(hass)["thetvs"] == [{"tv_id": "cd34", "name": "Sovrum TV", "room": "Sovrum"}]
    assert _payload(hass)["plain_tvs"]["tvs"] == []
    assert payload

    # Restore from the panel: only with Admin unlocked.
    assert (await call(4, {"type": "tv/restore", "tv_id": "cd34"}))["error"]["code"] == "locked"
    assert (await call(5, {"type": "admin/unlock", "code": "4321"}))["result"] == {"ok": True}
    tv = FakeTv()
    with _connect(tv):
        assert (await call(6, {"type": "tv/restore", "tv_id": "cd34"}))["result"] == {"ok": True}
        await hass.async_block_till_done()
    assert tv.uninstalled and LAUNCHER.split("/")[0] in "".join(tv.commands) or tv.uninstalled
    assert not [e for e in hass.config_entries.async_entries(ENTRY_DOMAIN) if e.unique_id == "tv-cd34"]
    assert _payload(hass)["thetvs"] == []

    # A TV that cannot be reached: the reason comes back.
    from custom_components.thesmarthome.panels.thetv_install import TvInstallError

    entry = MockConfigEntry(domain=ENTRY_DOMAIN, title="THEtv Kök", unique_id="tv-ef56", data={"kind": "tv", "tv_id": "ef56", "host": "192.168.1.61", "port": 4940})
    entry.add_to_hass(hass)

    async def refused(hass: HomeAssistant, host: str, on_approve: Any = None) -> Any:
        raise TvInstallError("adb_refused")

    with patch("custom_components.thesmarthome.panels.thetv_install.connect", refused):
        assert (await call(7, {"type": "tv/restore", "tv_id": "ef56"}))["result"] == {"ok": False, "error": "adb_refused"}
    assert hass.config_entries.async_get_entry(entry.entry_id)
