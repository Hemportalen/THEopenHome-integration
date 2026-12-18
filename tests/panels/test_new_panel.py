"""A new wall panel, added from another panel by touch: the house code, its room and name, and
the login to the new panel. Only the panel that started it sees the steps; the login is not kept."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_DHCP
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN
from custom_components.thesmarthome.panels.installer import InstallError, InstallResult


async def test_new_panel_from_a_panel(
    hass: HomeAssistant, hass_ws_client: Any, hass_read_only_access_token: str, hass_access_token: str
) -> None:
    await async_setup_component(hass, "http", {})
    hass.config.internal_url = "http://192.168.1.2:8123"
    kok = ar.async_get(hass).async_create("Kök")
    panel = MockConfigEntry(domain=ENTRY_DOMAIN, title="Entré", unique_id="panel-entre", data={"kind": "panel", "panel_id": "panel-entre", "host": "10.0.50.22"})
    panel.add_to_hass(hass)
    assert await hass.config_entries.async_setup(panel.entry_id)
    await hass.async_block_till_done()
    hass.data[DOMAIN]["store"].set_pin("0000", "4321")

    card = await hass.config_entries.flow.async_init(
        ENTRY_DOMAIN, context={"source": SOURCE_DHCP}, data=DhcpServiceInfo(ip="10.0.50.21", hostname="kok-panel", macaddress="2ccf67000001")
    )
    assert card["step_id"] == "panel_found"

    ws = await hass_ws_client(hass, hass_read_only_access_token)
    other = await hass_ws_client(hass, hass_access_token)

    async def call(client: Any, type_: str, **kw: Any) -> dict[str, Any]:
        await client.send_json_auto_id({"type": f"{DOMAIN}/{type_}", **kw})
        return await client.receive_json()

    res = await call(ws, "newpanel/list")
    assert res["result"] == {"found": [{"key": "kok-panel", "host": "10.0.50.21"}]}

    login = dict(name="Kök", room=kok.id, username="pi", password="hemligt")
    res = await call(ws, "newpanel/start", key="kok-panel", code="1111", **login)
    assert res["result"] == {"ok": False, "error": "wrong_code"}

    gate = asyncio.Event()
    seen: list[tuple] = []

    async def install(hass: HomeAssistant, host: str, user: str, password: str, panel_id: str, progress: Any) -> InstallResult:
        seen.append((host, user, password, panel_id))
        progress("installing")
        await gate.wait()
        progress("restarting")
        return InstallResult(host_key="SHA256:abc", mac="2c:cf:67:00:00:01", log_tail="")

    with patch("custom_components.thesmarthome.panels.panel_add.async_install", side_effect=install):
        res = await call(ws, "newpanel/start", key="kok-panel", code="4321", **login)
        assert res["result"] == {"ok": True}
        await asyncio.sleep(0)
        # The others stop asking about it, and cannot start it again or see its steps.
        assert (await call(other, "newpanel/list"))["result"] == {"found": []}
        assert (await call(other, "newpanel/status", key="kok-panel"))["result"] == {"status": None}
        assert (await call(ws, "newpanel/start", key="kok-panel", code="4321", **login))["result"]["ok"] is False
        res = await call(ws, "newpanel/status", key="kok-panel")
        assert res["result"]["status"]["step"] == "installing"
        gate.set()
        await hass.async_block_till_done()

    assert seen == [("10.0.50.21", "pi", "hemligt", "kok-panel")]
    res = await call(ws, "newpanel/status", key="kok-panel")
    assert res["result"]["status"] == {"step": "done", "error": "", "name": "Kök", "room": kok.id}
    entry = next(e for e in hass.config_entries.async_entries(ENTRY_DOMAIN) if e.unique_id == "kok-panel")
    assert entry.title == "Kök" and entry.data["host_key"] == "SHA256:abc"
    settings = hass.data[DOMAIN]["store"].panel("kok-panel")
    assert settings["name"] == "Kök" and settings["room"] == kok.id
    # The login is not kept anywhere, and the card in Home Assistant is gone.
    assert "hemligt" not in repr(hass.data[DOMAIN]["panel_add"].installs) and "hemligt" not in repr(entry.data)
    assert not [f for f in hass.config_entries.flow.async_progress() if f["flow_id"] == card["flow_id"]]

    # Install it again from Admin › Paneler: a wrong login is shown on the panel.
    res = await call(ws, "panel/reinstall", panel_id="kok-panel", username="pi", password="fel")
    assert res["error"]["code"] == "locked"
    assert (await call(ws, "admin/unlock", code="4321"))["result"]["ok"]
    with patch("custom_components.thesmarthome.panels.panel_add.async_install", side_effect=InstallError("invalid_auth")):
        res = await call(ws, "panel/reinstall", panel_id="kok-panel", username="pi", password="fel")
        assert res["result"] == {"ok": True}
        await hass.async_block_till_done()
    res = await call(ws, "newpanel/status", key="kok-panel")
    assert res["result"]["status"]["step"] == "failed" and res["result"]["status"]["error"] == "invalid_auth"
