"""A Satellite1 and the assistant's roles from a wall panel (touch only, not an administrator),
and writing with the phone through the QR code.

THEsmartHome does the work (its panel_api); here a fake stands in for it.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN


class PanelApiError(Exception):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


class FakePanelApi:
    def __init__(self) -> None:
        self.pending = {"aa:bb": "satellite1-aabb"}
        self.added: list[dict[str, Any]] = []
        self.saved: list[Any] = []
        self.people: dict[str, Any] = {}

    def found(self, kind: str = "satellite1") -> list[dict[str, Any]]:
        if kind == "wallswitch":
            return [{"mac": "cc:dd", "name": "thewallswitch-ccdd"}]
        if kind == "presence_pro":
            return [{"mac": "ee:ff", "name": "everything-presence-pro-eeff"}]
        return [{"mac": m, "name": n} for m, n in self.pending.items()]

    async def add(self, mac: str, name: str, area: str | None, kind: str = "satellite1") -> str:
        if kind == "wallswitch":
            return "w1"
        if kind == "presence_pro":
            return "p1"
        if mac not in self.pending:
            raise PanelApiError("not_found")
        if not name.strip():
            raise PanelApiError("no_name")
        del self.pending[mac]
        self.added.append({"entry_id": "e1", "name": name, "area": area, "room": "Kök"})
        return "e1"

    def satellites(self) -> list[dict[str, Any]]:
        return self.added

    def settings(self, entry_id: str) -> dict[str, Any]:
        if entry_id != "e1":
            raise PanelApiError("not_found")
        return {"name": "Köket", "area": "kok", "online": True, "voice": {}, "reply": {"value": "room", "options": ["room"], "speaker": None}, "role": {}}

    async def save(self, entry_id: str, patch: dict[str, Any]) -> None:
        self.saved.append((entry_id, patch))

    def wallswitches(self) -> list[dict[str, Any]]:
        return [{"entry_id": "w1", "name": "Brytare hall", "area": "hall", "room": "Hall"}]

    def wallswitch(self, entry_id: str) -> dict[str, Any]:
        return {"name": "Brytare hall", "area": "hall", "online": True, "modules": [{"slot": 1, "type": "knob", "settings": {}}]}

    async def save_wallswitch(self, entry_id: str, patch: dict[str, Any]) -> None:
        self.saved.append((entry_id, patch))

    def entities(self, domains: list[str]) -> list[dict[str, Any]]:
        return [{"entity_id": "light.hall", "name": "Hall", "area": "hall"}] if "light" in domains else []

    def presences(self) -> list[dict[str, Any]]:
        return [{"entry_id": "p1", "name": "Vardagsrummet", "area": "vardagsrum", "room": "Vardagsrum"}]

    def presence(self, entry_id: str) -> dict[str, Any]:
        if entry_id != "p1":
            raise PanelApiError("not_found")
        return {"name": "Vardagsrummet", "area": "vardagsrum", "room": [], "online": True, "zones": {}, "settings": {}, "live": {}, "co2": True}

    async def save_presence(self, entry_id: str, patch: dict[str, Any]) -> None:
        self.saved.append((entry_id, patch))

    async def calibrate_co2(self, entry_id: str) -> None:
        self.saved.append((entry_id, "co2"))

    def person_role(self, name: str) -> dict[str, Any]:
        return self.people.get(name, {"child": False})

    def set_person_role(self, name: str, role: dict[str, Any]) -> None:
        self.people[name] = role


async def _setup(hass: HomeAssistant) -> FakePanelApi:
    await async_setup_component(hass, "http", {})
    hass.config.internal_url = "http://192.168.1.2:8123"
    panel = MockConfigEntry(domain=ENTRY_DOMAIN, title="Kök", unique_id="panel-kok", data={"kind": "panel", "panel_id": "panel-kok", "host": "10.0.50.21"})
    panel.add_to_hass(hass)
    assert await hass.config_entries.async_setup(panel.entry_id)
    await hass.async_block_till_done()
    hass.data[DOMAIN]["store"].set_pin("0000", "4321")
    api = FakePanelApi()
    hass.data.setdefault("thesmarthome", {})["panel_api"] = api
    return api


async def test_add_satellite_and_roles(hass: HomeAssistant, hass_ws_client: Any, hass_read_only_access_token: str) -> None:
    api = await _setup(hass)
    ws = await hass_ws_client(hass, hass_read_only_access_token)

    async def call(type_: str, **kw: Any) -> dict[str, Any]:
        await ws.send_json_auto_id({"type": f"{DOMAIN}/{type_}", **kw})
        return await ws.receive_json()

    res = await call("sat/list")
    assert res["result"] == {"available": True, "found": [{"mac": "aa:bb", "name": "satellite1-aabb"}], "added": []}

    # The house code is needed: wrong code first.
    res = await call("sat/add", mac="aa:bb", name="Köket", area="kok", code="1111")
    assert res["result"] == {"ok": False, "error": "wrong_code"}
    assert api.pending
    # No name: the panel never names it.
    res = await call("sat/add", mac="aa:bb", name=" ", area="kok", code="4321")
    assert res["result"] == {"ok": False, "error": "no_name"}
    res = await call("sat/add", mac="aa:bb", name="Köket", area="kok", code="4321")
    assert res["result"] == {"ok": True, "entry_id": "e1"}
    assert api.added[0]["name"] == "Köket" and api.added[0]["area"] == "kok"

    # Settings and roles need Admin unlocked.
    res = await call("sat/settings", entry_id="e1")
    assert res["error"]["code"] == "locked"
    res = await call("person/set_role", name="Måns", role={"child": True, "age": 9, "roles": ["homework"], "control": False})
    assert res["error"]["code"] == "locked"
    res = await call("admin/unlock", code="4321")
    assert res["result"]["ok"]

    res = await call("sat/settings", entry_id="e1")
    assert res["result"]["ok"] and res["result"]["name"] == "Köket"
    res = await call("sat/settings", entry_id="nope")
    assert res["result"] == {"ok": False, "error": "not_found"}
    res = await call("sat/save", entry_id="e1", patch={"voice": {"sensitivity": "Slightly sensitive"}, "reply": "room", "role": {"child": True, "age": 7, "person": "Barnen"}})
    assert res["result"] == {"ok": True}
    assert api.saved[0][1]["role"]["age"] == 7

    res = await call("person/set_role", name="Måns", role={"child": True, "age": 9, "roles": ["homework"], "control": False})
    assert res["result"] == {"ok": True}
    res = await call("person/role", name="Måns")
    assert res["result"]["role"]["age"] == 9
    # An age out of range is refused before it reaches THEsmartHome.
    res = await call("person/set_role", name="Måns", role={"age": 40})
    assert not res["success"]


async def test_without_thesmarthome(hass: HomeAssistant, hass_ws_client: Any, hass_read_only_access_token: str) -> None:
    await _setup(hass)
    del hass.data["thesmarthome"]["panel_api"]
    ws = await hass_ws_client(hass, hass_read_only_access_token)
    await ws.send_json_auto_id({"type": f"{DOMAIN}/sat/list"})
    assert (await ws.receive_json())["result"] == {"available": False, "found": [], "added": []}


async def test_write_with_phone(hass: HomeAssistant, hass_ws_client: Any, hass_read_only_access_token: str, hass_client_no_auth: Any) -> None:
    await _setup(hass)
    ws = await hass_ws_client(hass, hass_read_only_access_token)
    await ws.send_json_auto_id({
        "type": f"{DOMAIN}/phone/start", "title": "Namn på Satellite1",
        "fields": [{"key": "name", "label": "Namn"}, {"key": "note", "label": "Egna instruktioner", "multiline": True, "value": "<b>"}],
    })
    start = (await ws.receive_json())["result"]
    assert start["url"].startswith("http://192.168.1.2:8123/thesmarthome-panel/skriv/")
    assert start["seconds"] == 600
    path = start["url"].removeprefix("http://192.168.1.2:8123")

    await ws.send_json_auto_id({"type": f"{DOMAIN}/phone/get", "token": start["token"]})
    assert (await ws.receive_json())["result"] == {"values": None, "expired": False}

    phone = await hass_client_no_auth()
    page = await phone.get(path)
    text = await page.text()
    assert page.status == 200 and "Namn på Satellite1" in text and "&lt;b&gt;" in text and "<b>" not in text.split("<body>")[1]
    sent = await phone.post(path, data={"name": "  Köket ", "note": "Svara kort\r\nPå svenska"})
    assert sent.status == 200
    # One answer only.
    again = await phone.post(path, data={"name": "Annat"})
    assert "Redan skickat" in await again.text()

    await ws.send_json_auto_id({"type": f"{DOMAIN}/phone/get", "token": start["token"]})
    assert (await ws.receive_json())["result"] == {"values": {"name": "Köket", "note": "Svara kort\nPå svenska"}, "expired": False}
    # Read once: then the link is gone.
    await ws.send_json_auto_id({"type": f"{DOMAIN}/phone/get", "token": start["token"]})
    assert (await ws.receive_json())["result"] == {"values": None, "expired": True}
    assert (await phone.get(path)).status == 404
    assert (await phone.get("/thesmarthome-panel/skriv/guess")).status == 404


async def test_wallswitch_from_a_panel(hass: HomeAssistant, hass_ws_client: Any, hass_read_only_access_token: str) -> None:
    api = await _setup(hass)
    ws = await hass_ws_client(hass, hass_read_only_access_token)

    async def call(type_: str, **kw: Any) -> dict[str, Any]:
        await ws.send_json_auto_id({"type": f"{DOMAIN}/{type_}", **kw})
        return await ws.receive_json()

    res = await call("wallswitch/list")
    assert res["result"]["found"] == [{"mac": "cc:dd", "name": "thewallswitch-ccdd"}]
    res = await call("sat/add", kind="wallswitch", mac="cc:dd", name="Brytare hall", area="hall", code="4321")
    assert res["result"] == {"ok": True, "entry_id": "w1"}
    assert (await call("wallswitch/get", entry_id="w1"))["error"]["code"] == "locked"
    assert (await call("admin/unlock", code="4321"))["result"]["ok"]
    res = await call("wallswitch/get", entry_id="w1")
    assert res["result"]["modules"][0]["type"] == "knob"
    # Admin is unlocked now, and still the next device found takes the house code.
    res = await call("sat/add", kind="wallswitch", mac="cc:de", name="Brytare kök", area="kok")
    assert res["result"] == {"ok": False, "error": "wrong_code"}
    res = await call("entities", domains=["light"])
    assert res["result"]["entities"][0]["entity_id"] == "light.hall"
    res = await call("wallswitch/save", entry_id="w1", patch={"modules": {"1": {"type": "knob", "category": "light", "entity": "light.hall"}}})
    assert res["result"] == {"ok": True}
    assert api.saved[-1] == ("w1", {"modules": {"1": {"type": "knob", "category": "light", "entity": "light.hall"}}})


async def test_phone_password_field(hass: HomeAssistant, hass_ws_client: Any, hass_read_only_access_token: str, hass_client_no_auth: Any) -> None:
    await _setup(hass)
    ws = await hass_ws_client(hass, hass_read_only_access_token)
    await ws.send_json_auto_id({
        "type": f"{DOMAIN}/phone/start", "title": "Inloggning",
        "fields": [{"key": "user", "label": "Användarnamn"}, {"key": "pw", "label": "Lösenord", "secret": True}],
    })
    start = (await ws.receive_json())["result"]
    page = await (await hass_client_no_auth()).get(start["url"].removeprefix("http://192.168.1.2:8123"))
    text = await page.text()
    assert 'name="pw" type="password"' in text and 'name="user" type="text"' in text


async def test_presence_pro_from_a_panel(hass: HomeAssistant, hass_ws_client: Any, hass_read_only_access_token: str) -> None:
    api = await _setup(hass)
    ws = await hass_ws_client(hass, hass_read_only_access_token)

    async def call(type_: str, **kw: Any) -> dict[str, Any]:
        await ws.send_json_auto_id({"type": f"{DOMAIN}/{type_}", **kw})
        return await ws.receive_json()

    res = await call("presence/list")
    assert res["result"]["found"] == [{"mac": "ee:ff", "name": "everything-presence-pro-eeff"}]
    assert res["result"]["added"][0]["entry_id"] == "p1"
    res = await call("sat/add", kind="presence_pro", mac="ee:ff", name="Vardagsrummet", area="vardagsrum", code="4321")
    assert res["result"] == {"ok": True, "entry_id": "p1"}
    assert (await call("presence/get", entry_id="p1"))["error"]["code"] == "locked"
    assert (await call("admin/unlock", code="4321"))["result"]["ok"]
    res = await call("presence/get", entry_id="p1")
    assert res["result"]["ok"] and res["result"]["co2"]
    assert (await call("presence/get", entry_id="nope"))["result"] == {"ok": False, "error": "not_found"}
    patch = {"room": [[-2000, 0], [2000, 0], [2000, 4000]], "zones": {"zone_1": [[0, 500], [800, 500], [800, 1500]]},
             "settings": {"occupancy_timeout": 60, "upside_down": True, "relay_mode": "Motion Only"}}
    res = await call("presence/save", entry_id="p1", patch=patch)
    assert res["result"] == {"ok": True}
    assert api.saved[-1] == ("p1", {"room": [[-2000.0, 0.0], [2000.0, 0.0], [2000.0, 4000.0]],
                                    "zones": {"zone_1": [[0.0, 500.0], [800.0, 500.0], [800.0, 1500.0]]},
                                    "settings": {"occupancy_timeout": 60, "upside_down": True, "relay_mode": "Motion Only"}})
    # Only the firmware's zones.
    assert not (await call("presence/save", entry_id="p1", patch={"zones": {"zone_9": []}})).get("success")
    res = await call("presence/calibrate_co2", entry_id="p1")
    assert res["result"] == {"ok": True} and api.saved[-1] == ("p1", "co2")
