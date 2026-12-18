"""Tests for the weather station: any brand, its sensors found by device class and labelled."""

from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome import weather_station
from custom_components.thesmarthome.const import CONF_MODULES, DOMAIN

# Ecowitt's sensors: (key at the end of the unique ID, device class).
ECOWITT = [
    ("tempinf", "temperature"),
    ("humidityin", "humidity"),
    ("tempf", "temperature"),
    ("humidity", "humidity"),
    ("dewpointf", "temperature"),
    ("windspeedmph", "wind_speed"),
    ("windgustmph", "wind_speed"),
    ("maxdailygust", "wind_speed"),
    ("rainratein", "precipitation_intensity"),
    ("eventrainin", "precipitation"),
    ("hourlyrainin", "precipitation"),
    ("dailyrainin", "precipitation"),
    ("weeklyrainin", "precipitation"),
    ("totalrainin", "precipitation"),
    ("solarradiation", "irradiance"),
    ("uv", None),
]


async def _house(hass: HomeAssistant) -> MockConfigEntry:
    (Path(hass.config.config_dir) / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    entry = MockConfigEntry(domain=DOMAIN, options={CONF_MODULES: []})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _device(hass: HomeAssistant, domain: str, name: str, sensors: list[tuple[str, str | None]], prefix: str) -> str:
    entry = next(iter(hass.config_entries.async_entries(domain)), None)
    if entry is None:
        entry = MockConfigEntry(domain=domain)
        entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(domain, name)}, name=name
    )
    ents = er.async_get(hass)
    for key, dc in sensors:
        ents.async_get_or_create(
            "sensor",
            domain,
            f"{prefix}-{key}",
            suggested_object_id=f"{prefix}_{key}",
            device_id=device.id,
            original_device_class=dc,
            config_entry=entry,
        )
    return device.id


def _labelled(hass: HomeAssistant) -> dict[str, str]:
    out = {}
    for e in er.async_get(hass).entities.values():
        for lbl in e.labels:
            if lbl.startswith(weather_station.LABEL_PREFIX):
                out[lbl.removeprefix(weather_station.LABEL_PREFIX)] = e.entity_id
    return out


async def test_ecowitt_sensors(hass: HomeAssistant) -> None:
    device = _device(hass, "ecowitt", "GW2000", ECOWITT, "gw")
    assert weather_station.find_sensors(hass, [device]) == {
        "temperature": "sensor.gw_tempf",
        "humidity": "sensor.gw_humidity",
        "wind": "sensor.gw_windspeedmph",
        "gust": "sensor.gw_windgustmph",
        "rain_today": "sensor.gw_dailyrainin",
        "rain_rate": "sensor.gw_rainratein",
        "solar": "sensor.gw_solarradiation",
        "uv": "sensor.gw_uv",
    }


async def test_netatmo_modules(hass: HomeAssistant) -> None:
    """Netatmo: the outdoor module, wind gauge and rain gauge are devices of their own."""
    indoor = _device(hass, "netatmo", "Indoor", [("temperature", "temperature"), ("co2", "carbon_dioxide")], "in")
    outdoor = _device(hass, "netatmo", "Outdoor", [("temperature", "temperature"), ("humidity", "humidity")], "out")
    wind = _device(hass, "netatmo", "Smart Anemometer", [("wind_strength", "wind_speed"), ("gust_strength", "wind_speed")], "wind")
    rain = _device(hass, "netatmo", "Smart Rain Gauge", [("rain", "precipitation"), ("sum_rain_1", "precipitation"), ("sum_rain_24", "precipitation")], "rain")
    stations, default = weather_station.find_stations(hass, weather_station.BRANDS["netatmo"])
    assert set(stations) == {indoor, outdoor, wind, rain}
    assert set(default) == {outdoor, wind, rain}
    found = weather_station.find_sensors(hass, [outdoor, wind, rain])
    assert found["temperature"] == "sensor.out_temperature"
    assert found["wind"] == "sensor.wind_wind_strength"
    assert found["gust"] == "sensor.wind_gust_strength"
    assert found["rain_today"] == "sensor.rain_rain"


async def test_other_brand_lists_only_stations(hass: HomeAssistant) -> None:
    station = _device(hass, "weatherflow", "Tempest", [("air_temperature", "temperature"), ("wind_speed", "wind_speed"), ("wind_gust", "wind_speed")], "st")
    _device(hass, "zha", "Thermometer", [("temperature", "temperature"), ("humidity", "humidity")], "th")
    stations, _ = weather_station.find_stations(hass, weather_station.BRANDS["other"])
    assert list(stations) == [station]


async def test_add_ecowitt_station(hass: HomeAssistant) -> None:
    await _house(hass)
    device = _device(hass, "ecowitt", "GW2000", ECOWITT, "gw")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"kind": "weather_station"})
    assert result["step_id"] == "weather"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"brand": "ecowitt"})
    assert result["step_id"] == "weather_station"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"devices": [device], "name": "Väderstation"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["devices"] == [device]
    await hass.async_block_till_done()
    labels = _labelled(hass)
    assert labels["temperature"] == "sensor.gw_tempf"
    assert labels["rain_today"] == "sensor.gw_dailyrainin"
    assert len(labels) == 8

    # One station per house: it is not offered again.
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert "weather_station" not in [o["value"] for o in again["data_schema"].schema["kind"].config["options"]]

    # Removed: the labels go too.
    entry = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("kind") == "weather_station")
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert _labelled(hass) == {}


async def test_brand_integration_missing(hass: HomeAssistant) -> None:
    await _house(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"kind": "weather_station"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"brand": "netatmo"})
    assert result["step_id"] == "weather_integration"
    assert "domain=netatmo" in result["description_placeholders"]["link"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "integration_missing"}
    _device(hass, "netatmo", "Outdoor", [("temperature", "temperature")], "out")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "weather_station"


async def test_labels_follow_the_station(hass: HomeAssistant) -> None:
    """A sensor labelled by hand loses the label when the station gives a value."""
    await _house(hass)
    device = _device(hass, "ecowitt", "GW2000", ECOWITT, "gw")
    other = _device(hass, "zha", "Old thermometer", [("t", "temperature")], "old")
    weather_station.async_apply(hass, [other])
    assert _labelled(hass) == {"temperature": "sensor.old_t"}
    entry = MockConfigEntry(domain=DOMAIN, unique_id="weather_station", data={"kind": "weather_station", "devices": [device]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert _labelled(hass)["temperature"] == "sensor.gw_tempf"
