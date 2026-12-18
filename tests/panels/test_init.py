"""Setting up a panel: its device, entities, settings and the websocket API."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN


@pytest.fixture
async def panel(hass: HomeAssistant) -> MockConfigEntry:
    await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(
        domain=ENTRY_DOMAIN,
        title="Entré",
        unique_id="panel-entre",
        data={"kind": "panel", "panel_id": "panel-entre", "host": "10.0.50.22", "mac": "2c:cf:67:00:00:02"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_panel_is_a_device_with_entities(hass: HomeAssistant, panel: MockConfigEntry) -> None:
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "panel-entre")})
    assert device is not None
    assert device.name == "Entré"
    assert device.manufacturer == "THEsmartHome"
    assert (dr.CONNECTION_NETWORK_MAC, "2c:cf:67:00:00:02") in device.connections

    entities = {e.unique_id: e for e in er.async_entries_for_device(er.async_get(hass), device.id)}
    assert set(entities) == {
        "panel-entre_online",
        "panel-entre_restart",
        "panel-entre_shutdown",
        "panel-entre_reload",
        "panel-entre_brightness",
        "panel-entre_orientation",
        "panel-entre_room",
        "panel-entre_layout",
        "panel-entre_cpu_temperature",
        "panel-entre_booted",
        "panel-entre_ip_address",
        "panel-entre_thread",
        "panel-entre_screen",
        "panel-entre_bt_proxy",
        "panel-entre_bt_proxy_name",
        "panel-entre_agent",
    }
    # Settings kept in Home Assistant work without the agent; the agent's own do not.
    assert hass.states.get(entities["panel-entre_brightness"].entity_id).state == "80"
    assert hass.states.get(entities["panel-entre_orientation"].entity_id).state == "portrait"
    assert hass.states.get(entities["panel-entre_screen"].entity_id).state == "unavailable"
    assert hass.states.get(entities["panel-entre_online"].entity_id).state == "off"


async def test_brightness_and_orientation_are_panel_settings(hass: HomeAssistant, panel: MockConfigEntry) -> None:
    ent = er.async_get(hass)
    bri = ent.async_get_entity_id("number", ENTRY_DOMAIN, "panel-entre_brightness")
    orient = ent.async_get_entity_id("select", ENTRY_DOMAIN, "panel-entre_orientation")
    await hass.services.async_call("number", "set_value", {"entity_id": bri, "value": 35}, blocking=True)
    await hass.services.async_call("select", "select_option", {"entity_id": orient, "option": "landscape"}, blocking=True)
    store = hass.data[DOMAIN]["store"]
    assert store.panel("panel-entre")["bri"] == 35
    assert store.panel("panel-entre")["orient"] == "land"


async def test_ui_is_served(hass: HomeAssistant, panel: MockConfigEntry, hass_client_no_auth: Any) -> None:
    client = await hass_client_no_auth()
    resp = await client.get("/thesmarthome-panel/")
    assert resp.status == 200
    html = await resp.text()
    assert "thesmarthome-panel" in html
    assert "./assets/panel.js" in html
    resp = await client.get("/thesmarthome-panel/assets/panel.js")
    assert resp.status == 200
    resp = await client.get("/thesmarthome-panel/agent/manifest.json")
    assert resp.status == 200


async def test_websocket_settings_and_house(hass: HomeAssistant, panel: MockConfigEntry, hass_ws_client: Any) -> None:
    area = ar.async_get(hass).async_create("Kök")
    er.async_get(hass).async_get_or_create("light", "demo", "kitchen_ceiling", suggested_object_id="kitchen_ceiling")
    er.async_get(hass).async_update_entity("light.kitchen_ceiling", area_id=area.id)
    await hass.data[DOMAIN]["house"]._rebuild()

    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/subscribe"})
    assert (await ws.receive_json())["success"]
    event = (await ws.receive_json())["event"]
    assert event["settings"]["panels"]["panel-entre"]["name"] == "Entré"
    assert event["settings"]["hasPin"] is False
    kok = next(r for r in event["house"]["rooms"] if r["name"] == "Kök")
    assert kok["lights"] == ["light.kitchen_ceiling"]

    await ws.send_json({"id": 2, "type": f"{DOMAIN}/update_panel", "panel_id": "panel-entre", "patch": {"vy": "kompakt"}})
    msgs = {m["type"]: m for m in [await ws.receive_json(), await ws.receive_json()]}
    assert msgs["result"]["success"]
    assert msgs["event"]["event"]["settings"]["panels"]["panel-entre"]["vy"] == "kompakt"

    await ws.send_json({"id": 3, "type": f"{DOMAIN}/update_house", "patch": {"theme": "pink"}})
    assert (await ws.receive_json())["error"]["code"] == "invalid"

    # A panel closed the doorbell: the TVs (subscribed the same way) hear when.
    assert event["handled"] is None
    await ws.send_json({"id": 4, "type": f"{DOMAIN}/handled"})
    msgs = {m["type"]: m for m in [await ws.receive_json(), await ws.receive_json()]}
    assert msgs["result"]["success"]
    assert msgs["event"]["event"]["handled"]


async def test_admin_lock(hass: HomeAssistant, panel: MockConfigEntry, hass_ws_client: Any, hass_read_only_access_token: str) -> None:
    # The panel user is not an administrator.
    ws = await hass_ws_client(hass, hass_read_only_access_token)
    people = [{"id": 1, "name": "Alex", "room": None, "role": "vuxen"}]

    await ws.send_json({"id": 1, "type": f"{DOMAIN}/admin/set_people", "people": people})
    assert (await ws.receive_json())["error"]["code"] == "locked"

    # With no house code set, nothing opens a door...
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/verify_code", "code": "1234"})
    assert (await ws.receive_json())["result"] == {"ok": False}
    # ...and the code can only be set from an unlocked admin.
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/admin/set_pin", "old": "0000", "new": "4321"})
    assert (await ws.receive_json())["error"]["code"] == "locked"
    # First setup: any four digits unlock admin, where the code is set. Then it is required.
    await ws.send_json({"id": 4, "type": f"{DOMAIN}/admin/unlock", "code": "0000"})
    assert (await ws.receive_json())["result"] == {"ok": True}
    await ws.send_json({"id": 5, "type": f"{DOMAIN}/admin/set_pin", "old": "0000", "new": "4321"})
    assert (await ws.receive_json())["result"] == {"ok": True}
    await ws.send_json({"id": 6, "type": f"{DOMAIN}/admin/set_pin", "old": "0000", "new": "1111"})
    assert (await ws.receive_json())["result"] == {"ok": False}
    await ws.send_json({"id": 7, "type": f"{DOMAIN}/verify_code", "code": "4321"})
    assert (await ws.receive_json())["result"] == {"ok": True}
    await ws.send_json({"id": 8, "type": f"{DOMAIN}/admin/lock"})
    assert (await ws.receive_json())["success"]
    await ws.send_json({"id": 9, "type": f"{DOMAIN}/admin/unlock", "code": "1234"})
    assert (await ws.receive_json())["result"] == {"ok": False}
    await ws.send_json({"id": 10, "type": f"{DOMAIN}/admin/unlock", "code": "4321"})
    assert (await ws.receive_json())["result"] == {"ok": True}

    await ws.send_json({"id": 11, "type": f"{DOMAIN}/admin/set_people", "people": people})
    assert (await ws.receive_json())["success"]
    assert hass.data[DOMAIN]["store"].data["people"] == people

    await ws.send_json({"id": 12, "type": f"{DOMAIN}/admin/lock"})
    assert (await ws.receive_json())["success"]
    await ws.send_json({"id": 13, "type": f"{DOMAIN}/admin/set_plates", "plates": [{"id": 1, "plate": "ABC123"}]})
    assert (await ws.receive_json())["error"]["code"] == "locked"


async def test_too_many_wrong_codes(hass: HomeAssistant, panel: MockConfigEntry, hass_ws_client: Any) -> None:
    hass.data[DOMAIN]["store"].set_pin("0000", "4321")
    ws = await hass_ws_client(hass)
    for i in range(5):
        await ws.send_json({"id": i + 1, "type": f"{DOMAIN}/admin/unlock", "code": "1111"})
        assert (await ws.receive_json())["result"] == {"ok": False}
    await ws.send_json({"id": 9, "type": f"{DOMAIN}/admin/unlock", "code": "4321"})
    assert (await ws.receive_json())["error"]["code"] == "too_many_tries"


async def test_removing_panel_forgets_settings(hass: HomeAssistant, panel: MockConfigEntry) -> None:
    await hass.config_entries.async_remove(panel.entry_id)
    await hass.async_block_till_done()
    assert "panel-entre" not in hass.data[DOMAIN]["store"].data["panels"]


async def test_bluetooth_proxy_name(hass: HomeAssistant, panel: MockConfigEntry) -> None:
    from custom_components.thesmarthome.panels.agent_link import effective_settings  # noqa: PLC0415

    entity_id = er.async_get(hass).async_get_entity_id("text", ENTRY_DOMAIN, "panel-entre_bt_proxy_name")
    assert hass.states.get(entity_id).state == "Entré Bluetooth"
    assert effective_settings(hass, "panel-entre")["bt_name"] == "Entré Bluetooth"

    await hass.services.async_call("text", "set_value", {"entity_id": entity_id, "value": " Lisas rum "}, blocking=True)
    await hass.async_block_till_done()
    assert hass.data[DOMAIN]["store"].panel("panel-entre")["btName"] == "Lisas rum"
    assert hass.states.get(entity_id).state == "Lisas rum"
    assert effective_settings(hass, "panel-entre")["bt_name"] == "Lisas rum"


async def test_panel_menu(hass: HomeAssistant, panel: MockConfigEntry, hass_ws_client: Any) -> None:
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/subscribe"})
    assert (await ws.receive_json())["success"]
    event = (await ws.receive_json())["event"]
    assert event["settings"]["panels"]["panel-entre"]["menu"] is None

    menu = ["hem", "hus", "pool", "sak", "spot", "set"]
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/update_panel", "panel_id": "panel-entre", "patch": {"menu": menu}})
    msgs = {m["type"]: m for m in [await ws.receive_json(), await ws.receive_json()]}
    assert msgs["result"]["success"]
    assert msgs["event"]["event"]["settings"]["panels"]["panel-entre"]["menu"] == menu

    # Without Inställningar, or with an unknown item, the menu is refused.
    for i, bad in enumerate((["hem", "rum"], ["hem", "tv", "set"]), start=3):
        await ws.send_json({"id": i, "type": f"{DOMAIN}/update_panel", "panel_id": "panel-entre", "patch": {"menu": bad}})
        assert not (await ws.receive_json())["success"]
