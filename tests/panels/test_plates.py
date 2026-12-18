"""Licence plates from UniFi Protect's vehicle events, checked against the approved list."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events

from custom_components.thesmarthome.panels.const import DATA_HOUSE, DATA_STORE, DOMAIN, ENTRY_DOMAIN
from custom_components.thesmarthome.panels.house import build_house
from custom_components.thesmarthome.panels.plates import EVENT_PLATE, recent


async def test_plate_read_by_camera(hass: HomeAssistant) -> None:
    await async_setup_component(hass, "http", {})
    er.async_get(hass).async_get_or_create(
        "event", "unifiprotect", "c1_vehicle", suggested_object_id="infart_vehicle", translation_key="vehicle"
    )
    entry = MockConfigEntry(domain=ENTRY_DOMAIN, title="Entré", unique_id="panel-entre", data={"kind": "panel", "panel_id": "panel-entre", "host": "10.0.50.22"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.data[DOMAIN][DATA_HOUSE].model = build_house(hass)
    hass.data[DOMAIN][DATA_STORE].set_plates([{"id": 1, "plate": "ABC 123"}])
    events = async_capture_events(hass, EVENT_PLATE)

    hass.states.async_set("event.infart_vehicle", "2026-12-16T10:00:00+00:00", {"event_type": "detected"})
    await hass.async_block_till_done()
    # The restored state fires nothing; a new vehicle with a plate does.
    hass.states.async_set("event.infart_vehicle", "2026-12-16T10:05:00+00:00", {"event_type": "detected", "license_plate": "abc123"})
    await hass.async_block_till_done()
    hass.states.async_set("event.infart_vehicle", "2026-12-16T10:06:00+00:00", {"event_type": "detected", "license_plate": "XYZ789"})
    await hass.async_block_till_done()
    # A vehicle whose plate could not be read is not a plate.
    hass.states.async_set("event.infart_vehicle", "2026-12-16T10:07:00+00:00", {"event_type": "detected"})
    await hass.async_block_till_done()

    assert [e.data["approved"] for e in events] == [True, False]
    assert all("plate" not in e.data for e in events)
    seen = recent(hass)
    assert [(s["plate"], s["approved"]) for s in seen] == [("XYZ789", False), ("ABC123", True)]
