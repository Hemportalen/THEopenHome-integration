"""Panels and TVs from THEhomeDisplay move into THEsmartHome by themselves (see panels/migrate.py)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.const import CONF_COMPANIONS, CONF_MODULES
from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN

OLD = "theopenhome_panels"


def _house(hass: HomeAssistant) -> MockConfigEntry:
    (Path(hass.config.config_dir) / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    entry = MockConfigEntry(
        domain=ENTRY_DOMAIN, data={"kind": "house"}, options={CONF_MODULES: ["panels"], CONF_COMPANIONS: False}
    )
    entry.add_to_hass(hass)
    return entry


async def _old_house(hass: HomeAssistant) -> dict[str, Any]:
    """What THEhomeDisplay left: a panel and a TV, their devices and entities, a TV login, settings."""
    panel = MockConfigEntry(
        domain=OLD, title="Entré", unique_id="panel-entre",
        data={"panel_id": "panel-entre", "host": "10.0.50.22", "mac": "2c:cf:67:00:00:02", "host_key": "SHA256:x"},
    )
    panel.add_to_hass(hass)
    user = await hass.auth.async_create_system_user("THEtv")
    token = await hass.auth.async_create_refresh_token(user, client_name="THEtv ab12")
    tv = MockConfigEntry(
        domain=OLD, title="THEtv Vardagsrum", unique_id="tv-ab12",
        data={"kind": "tv", "tv_id": "ab12", "host": "10.0.50.40", "port": 4940, "token_id": token.id, "room": None},
    )
    tv.add_to_hass(hass)
    ignored = MockConfigEntry(domain=OLD, source="ignore", unique_id="panel-garage", data={})
    ignored.add_to_hass(hass)

    devices, entities = dr.async_get(hass), er.async_get(hass)
    panel_device = devices.async_get_or_create(
        config_entry_id=panel.entry_id, identifiers={(DOMAIN, "panel-entre")}, name="Entré"
    )
    devices.async_update_device(panel_device.id, area_id="hall", name_by_user="Hallen")
    tv_device = devices.async_get_or_create(config_entry_id=tv.entry_id, identifiers={(DOMAIN, "tv-ab12")}, name="THEtv")
    # The user gave the screen switch an entity ID of their own.
    screen = entities.async_get_or_create(
        "switch", OLD, "panel-entre_screen", config_entry=panel, device_id=panel_device.id,
        suggested_object_id="hallen_skarm",
    )
    entities.async_update_entity(screen.entity_id, new_entity_id="switch.min_hallskarm")
    power = entities.async_get_or_create(
        "button", OLD, "tv-ab12_power_on", config_entry=tv, device_id=tv_device.id, suggested_object_id="tv_pa"
    )
    # Home Assistant marks entities nobody provides as unavailable (restored).
    hass.states.async_set(power.entity_id, "unavailable", {"restored": True})
    return {"panel": panel, "tv": tv, "token": token, "ignored": ignored}


async def test_panels_and_tvs_move_on_the_second_start(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    await async_setup_component(hass, "http", {})
    hass_storage[OLD] = {
        "version": 1, "key": OLD,
        "data": {"house": {"name": "Villa"}, "panels": {"panel-entre": {"name": "Entré", "room": "hall"}}, "pin": "x"},
    }
    old = await _old_house(hass)
    house = _house(hass)
    assert await hass.config_entries.async_setup(house.entry_id)
    await hass.async_block_till_done()

    # The old entries are gone; THEsmartHome has one per panel and TV, with the same data.
    assert hass.config_entries.async_entries(OLD) == []
    moved = {e.unique_id: e for e in hass.config_entries.async_entries(ENTRY_DOMAIN) if e.unique_id != house.unique_id}
    assert set(moved) == {"panel-entre", "tv-ab12"}
    panel, tv = moved["panel-entre"], moved["tv-ab12"]
    assert panel.title == "Entré" and tv.title == "THEtv Vardagsrum"
    assert panel.data == {**old["panel"].data, "kind": "panel"}
    assert tv.data == old["tv"].data
    assert panel.state.recoverable and tv.state.recoverable

    # Same devices (room and name kept), now THEsmartHome's.
    devices = dr.async_get(hass)
    panel_device = devices.async_get_device(identifiers={(DOMAIN, "panel-entre")})
    assert panel_device.config_entries == {panel.entry_id}
    assert (panel_device.area_id, panel_device.name_by_user) == ("hall", "Hallen")
    assert devices.async_get_device(identifiers={(DOMAIN, "tv-ab12")}).config_entries == {tv.entry_id}

    # Same entity IDs, so automations and dashboards keep working; no second copies.
    entities = er.async_get(hass)
    screen = entities.async_get("switch.min_hallskarm")
    assert (screen.platform, screen.config_entry_id) == (ENTRY_DOMAIN, panel.entry_id)
    assert entities.async_get_entity_id("switch", ENTRY_DOMAIN, "panel-entre_screen") == "switch.min_hallskarm"
    assert not [e for e in entities.entities.values() if e.platform == OLD]

    assert entities.async_get("button.tv_pa").platform == ENTRY_DOMAIN
    assert hass.states.get("switch.min_hallskarm") is not None  # set up by THEsmartHome now

    # The TV keeps its login, the panels their settings.
    assert hass.auth.async_get_refresh_token(old["token"].id) is not None
    assert hass.data[DOMAIN]["store"].data["house"]["name"] == "Villa"
    assert ir.async_get(hass).async_get_issue(ENTRY_DOMAIN, "panels_restart") is None

    # Once only: a restart of the house changes nothing.
    assert await hass.config_entries.async_reload(house.entry_id)
    await hass.async_block_till_done()
    assert len(hass.config_entries.async_entries(ENTRY_DOMAIN)) == 3


async def test_first_start_removes_thehomedisplay_and_asks_for_a_restart(hass: HomeAssistant) -> None:
    folder = Path(hass.config.config_dir) / "custom_components" / OLD
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({"domain": OLD, "codeowners": ["@Hemportalen"], "version": "0.8.0"}))
    old = await _old_house(hass)
    house = _house(hass)
    assert await hass.config_entries.async_setup(house.entry_id)
    await hass.async_block_till_done()

    assert not folder.exists()
    issue = ir.async_get(hass).async_get_issue(ENTRY_DOMAIN, "panels_restart")
    assert issue is not None and issue.is_fixable
    # THEhomeDisplay still runs this time: nothing moves yet.
    assert hass.config_entries.async_get_entry(old["panel"].entry_id) is not None
    assert [e.unique_id for e in hass.config_entries.async_entries(ENTRY_DOMAIN)] == [house.unique_id]


async def test_someone_elses_folder_is_left_alone(hass: HomeAssistant) -> None:
    folder = Path(hass.config.config_dir) / "custom_components" / OLD
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({"domain": OLD, "codeowners": ["@someone"]}))
    house = _house(hass)
    assert await hass.config_entries.async_setup(house.entry_id)
    await hass.async_block_till_done()
    assert folder.exists()
