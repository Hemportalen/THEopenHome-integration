"""Admin › Enheter › TV: every TV in the house, also the ones without THEtv."""

from __future__ import annotations

from ipaddress import ip_address
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.panels import tv_scan
from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN
from custom_components.thesmarthome.panels.websocket import _payload


def _media_player(hass: HomeAssistant, domain: str, host: str, name: str, area_id: str | None, dc: str | None) -> str:
    cfg = MockConfigEntry(domain=domain, title=name, data={"host": host} if host else {})
    cfg.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=cfg.entry_id, identifiers={(domain, name)}, name=name, model="Model X")
    if area_id:
        dr.async_get(hass).async_update_device(dev.id, area_id=area_id)
    ent = er.async_get(hass).async_get_or_create(
        "media_player", domain, name, config_entry=cfg, device_id=dev.id, original_device_class=dc,
    )
    return ent.entity_id


async def test_admin_lists_tvs_without_thetv(hass: HomeAssistant) -> None:
    areas = ar.async_get(hass)
    vardagsrum, sovrum, kok = areas.async_create("Vardagsrum"), areas.async_create("Sovrum"), areas.async_create("Kök")
    panel = MockConfigEntry(domain=ENTRY_DOMAIN, title="Entré", unique_id="panel-entre", data={"kind": "panel", "panel_id": "panel-entre", "host": "10.0.50.22"})
    panel.add_to_hass(hass)
    assert await hass.config_entries.async_setup(panel.entry_id)
    await hass.async_block_till_done()
    # A TV with THEtv at .60.
    MockConfigEntry(domain=ENTRY_DOMAIN, title="THEtv Gästrum TV", unique_id="tv-ef56", data={"kind": "tv", "tv_id": "ef56", "host": "192.168.1.60"}).add_to_hass(hass)

    # An Android TV on the network without THEtv, that the panels were told never to ask about again.
    found = ZeroconfServiceInfo(
        ip_address=ip_address("192.168.1.51"), ip_addresses=[], port=6466, hostname="android-1.local.",
        type="_androidtvremote2._tcp.local.", name="Vardagsrum TV._androidtvremote2._tcp.local.", properties={"bt": "AA:BB"},
    )
    with patch.object(tv_scan, "PROBE_DELAYS", (0,)), patch.object(tv_scan, "thetv_answers", AsyncMock(return_value=False)):
        await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=found)
        await hass.async_block_till_done()
    scan = tv_scan.get(hass)
    key = next(iter(scan.found))
    scan.never[key] = True
    assert _payload(hass)["plain_tvs"]["tvs"] == []

    # Home Assistant has the same TV (Android TV Remote), a Samsung TV, THEtv's TV again (Google Cast), a speaker.
    _media_player(hass, "androidtv_remote", "192.168.1.51", "Vardagsrum TV", vardagsrum.id, "tv")
    samsung = _media_player(hass, "samsungtv", "192.168.1.70", "Sovrum Samsung", sovrum.id, "tv")
    _media_player(hass, "cast", "192.168.1.60", "Gästrum TV", None, "tv")
    _media_player(hass, "sonos", "192.168.1.80", "Kök Sonos", kok.id, "speaker")

    other = _payload(hass)["other_tvs"]
    assert [(t["name"], t["room"], t["can_install"]) for t in other] == [
        ("Sovrum Samsung", "Sovrum", False),
        ("Vardagsrum TV", "Vardagsrum", True),
    ]
    assert other[1]["key"] == key
    assert other[0]["entity_id"] == samsung and other[0]["model"] == "Model X"
    assert DOMAIN in hass.data
