"""The house as the panels see it: rooms from areas, roles from domains and classes."""

from __future__ import annotations

from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.panels.house import build_house, entity_ids


async def test_build_house(hass: HomeAssistant) -> None:
    areas = ar.async_get(hass)
    kok = areas.async_create("Kök")
    entre = areas.async_create("Entré", labels={"thesmarthome_wet_room"})
    ent = er.async_get(hass)
    devs = dr.async_get(hass)
    cfg = MockConfigEntry(domain="demo")
    cfg.add_to_hass(hass)

    # A light in the kitchen through its device's area.
    device = devs.async_get_or_create(config_entry_id=cfg.entry_id, identifiers={("demo", "lamp")})
    devs.async_update_device(device.id, area_id=kok.id)
    ent.async_get_or_create("light", "demo", "lamp", device_id=device.id, suggested_object_id="kitchen_ceiling")
    # Presence and a speaker in the hall.
    ent.async_get_or_create("binary_sensor", "demo", "p1", suggested_object_id="hall_presence", original_device_class="occupancy")
    ent.async_update_entity("binary_sensor.hall_presence", area_id=entre.id)
    ent.async_get_or_create("media_player", "demo", "s1", suggested_object_id="hall_speaker")
    ent.async_update_entity("media_player.hall_speaker", area_id=entre.id)
    # House-wide: Alarmo wins over another alarm panel, a gate, a garden light.
    ent.async_get_or_create("alarm_control_panel", "manual", "a0", suggested_object_id="other")
    ent.async_get_or_create("alarm_control_panel", "alarmo", "a1", suggested_object_id="alarmo")
    ent.async_get_or_create("cover", "demo", "g1", suggested_object_id="gate", original_device_class="gate")
    ent.async_get_or_create("light", "demo", "t1", suggested_object_id="terrace")
    ent.async_update_entity("light.terrace", area_id=kok.id, labels={"thesmarthome_garden"})
    # Diagnostic and disabled entities are left out.
    ent.async_get_or_create("sensor", "demo", "d1", suggested_object_id="cpu", entity_category=EntityCategory.DIAGNOSTIC)
    # A THEsmartHome package sensor, found by its unique ID.
    ent.async_get_or_create("sensor", "template", "thesmarthome_outdoor_temperature", suggested_object_id="ute")

    model = build_house(hass)
    rooms = {r["name"]: r for r in model["rooms"]}
    assert list(rooms) == ["Entré", "Kök"]
    assert rooms["Kök"]["lights"] == ["light.kitchen_ceiling"]
    assert rooms["Entré"]["presence"] == ["binary_sensor.hall_presence"]
    assert rooms["Entré"]["speakers"] == ["media_player.hall_speaker"]
    assert rooms["Entré"]["wet"] is True
    house = model["house"]
    assert house["alarm"] == ["alarm_control_panel.alarmo", "alarm_control_panel.other"]
    assert house["gate"] == ["cover.gate"]
    assert house["garden_lights"] == ["light.terrace"]
    assert house["outdoor_temperature"] == ["sensor.ute"]
    assert "sensor.cpu" not in entity_ids(model)
    assert "light.terrace" not in rooms["Kök"]["lights"]


async def test_unifi_cameras_and_doors(hass: HomeAssistant) -> None:
    """UniFi Protect cameras and UniFi Access doors, linked by device and room."""
    areas = ar.async_get(hass)
    entre = areas.async_create("Entré")
    ent = er.async_get(hass)
    devs = dr.async_get(hass)
    protect = MockConfigEntry(domain="unifiprotect")
    protect.add_to_hass(hass)
    access = MockConfigEntry(domain="unifi_access")
    access.add_to_hass(hass)

    # A Protect camera at the drive: two stream qualities, smart detections, a vehicle
    # event (plates) and its own speaker.
    cam = devs.async_get_or_create(config_entry_id=protect.entry_id, identifiers={("unifiprotect", "c1")}, name="Infart")
    ent.async_get_or_create("camera", "unifiprotect", "c1_high", device_id=cam.id, suggested_object_id="infart_high")
    ent.async_get_or_create("camera", "unifiprotect", "c1_low", device_id=cam.id, suggested_object_id="infart_low")
    ent.async_get_or_create("event", "unifiprotect", "c1_smart", device_id=cam.id, suggested_object_id="infart_smart", translation_key="smart_detection")
    ent.async_get_or_create("event", "unifiprotect", "c1_vehicle", device_id=cam.id, suggested_object_id="infart_vehicle", translation_key="vehicle")
    ent.async_get_or_create("media_player", "unifiprotect", "c1_speaker", device_id=cam.id, suggested_object_id="infart_speaker")
    ent.async_update_entity("media_player.infart_speaker", area_id=entre.id)
    # A reader camera in the hall, and an Access door there: unlock, doorbell, position.
    rcam = devs.async_get_or_create(config_entry_id=protect.entry_id, identifiers={("unifiprotect", "r1")}, name="Ytterdörr")
    devs.async_update_device(rcam.id, area_id=entre.id)
    ent.async_get_or_create("camera", "unifiprotect", "r1_high", device_id=rcam.id, suggested_object_id="reader")
    door = devs.async_get_or_create(config_entry_id=access.entry_id, identifiers={("unifi_access", "d1")}, name="Ytterdörr")
    devs.async_update_device(door.id, area_id=entre.id)
    ent.async_get_or_create("button", "unifi_access", "d1-unlock", device_id=door.id, suggested_object_id="door_unlock", translation_key="unlock")
    ent.async_get_or_create("event", "unifi_access", "d1-doorbell", device_id=door.id, suggested_object_id="door_bell", original_device_class="doorbell")
    ent.async_get_or_create("binary_sensor", "unifi_access", "d1-pos", device_id=door.id, suggested_object_id="door_pos", original_device_class="door")
    ent.async_get_or_create("image", "unifi_access", "d1-img", device_id=door.id, suggested_object_id="door_img", translation_key="door_thumbnail")

    model = build_house(hass)
    house = model["house"]
    assert house["cameras"] == ["camera.infart_high", "camera.reader"]
    assert house["detections"] == ["event.infart_smart"]
    assert house["plate_events"] == ["event.infart_vehicle"]
    assert house["access_unlock"] == ["button.door_unlock"]
    assert house["doorbell"] == ["event.door_bell"]
    assert house["doors"] == ["binary_sensor.door_pos"]
    assert house["door_images"] == ["image.door_img"]
    assert model["names"]["camera.infart_high"] == "Infart"
    assert model["camera_of"]["event.infart_vehicle"] == "camera.infart_high"
    assert model["camera_of"]["event.door_bell"] == "camera.reader"
    assert "speakers" not in {r["name"]: r for r in model["rooms"]}["Entré"]


async def test_ecowitt_station(hass: HomeAssistant) -> None:
    """The weather station's outdoor sensors, not its indoor ones."""
    ent = er.async_get(hass)
    for key in ("tempf", "tempinf", "windspeedmph", "windgustmph", "dailyrainin", "solarradiation"):
        ent.async_get_or_create("sensor", "ecowitt", f"GW2000-{key}", suggested_object_id=f"gw_{key}")
    house = build_house(hass)["house"]
    assert house["ecowitt_temperature"] == ["sensor.gw_tempf"]
    assert house["ecowitt_wind"] == ["sensor.gw_windspeedmph"]
    assert house["ecowitt_gust"] == ["sensor.gw_windgustmph"]
    assert house["ecowitt_rain_today"] == ["sensor.gw_dailyrainin"]
    assert house["ecowitt_solar"] == ["sensor.gw_solarradiation"]
    assert "sensor.gw_tempinf" not in sum(house.values(), [])


async def test_dreame_vacuum_parts(hass: HomeAssistant) -> None:
    """A Dreame X40 Master: its settings and dock entities by key, its map not a security camera."""
    ent = er.async_get(hass)
    devs = dr.async_get(hass)
    dreame = MockConfigEntry(domain="dreame_vacuum")
    dreame.add_to_hass(hass)
    demo = MockConfigEntry(domain="demo")
    demo.add_to_hass(hass)
    other = devs.async_get_or_create(config_entry_id=demo.entry_id, identifiers={("demo", "v")}, name="Annan")
    ent.async_get_or_create("vacuum", "demo", "v", device_id=other.id, suggested_object_id="annan")
    x40 = devs.async_get_or_create(config_entry_id=dreame.entry_id, identifiers={("dreame_vacuum", "x40")}, name="Dreame X40 Master")
    ent.async_get_or_create("vacuum", "dreame_vacuum", "x40", device_id=x40.id, suggested_object_id="x40")
    ent.async_get_or_create("select", "dreame_vacuum", "x40-suction", device_id=x40.id, suggested_object_id="x40_suction",
                            translation_key="suction_level", entity_category=EntityCategory.CONFIG)
    ent.async_get_or_create("sensor", "dreame_vacuum", "x40-brush", device_id=x40.id, suggested_object_id="x40_brush",
                            translation_key="main_brush_left", entity_category=EntityCategory.DIAGNOSTIC)
    ent.async_get_or_create("camera", "dreame_vacuum", "x40-map", device_id=x40.id, suggested_object_id="x40_map", translation_key="map")

    model = build_house(hass)
    assert model["house"]["vacuum"] == ["vacuum.x40", "vacuum.annan"]
    assert "cameras" not in model["house"]
    assert model["vacuum_parts"] == {
        "vacuum": "vacuum.x40", "platform": "dreame_vacuum", "select.suction_level": "select.x40_suction",
        "sensor.main_brush_left": "sensor.x40_brush", "camera.map": "camera.x40_map",
    }


async def test_station_labels(hass: HomeAssistant) -> None:
    """A station of any brand, labelled by THEsmartHome: the labels win over Ecowitt's keys."""
    ent = er.async_get(hass)
    ent.async_get_or_create("sensor", "ecowitt", "GW2000-tempf", suggested_object_id="gw_tempf")
    ent.async_get_or_create("sensor", "netatmo", "out-temp", suggested_object_id="netatmo_ute")
    ent.async_update_entity("sensor.netatmo_ute", labels={"thesmarthome_station_temperature"})
    ent.async_get_or_create("sensor", "netatmo", "wind", suggested_object_id="netatmo_vind")
    ent.async_update_entity("sensor.netatmo_vind", labels={"thesmarthome_station_wind"})
    house = build_house(hass)["house"]
    assert house["ecowitt_temperature"][0] == "sensor.netatmo_ute"
    assert house["ecowitt_wind"] == ["sensor.netatmo_vind"]
