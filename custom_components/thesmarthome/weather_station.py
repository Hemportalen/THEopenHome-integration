"""The weather station: any brand that Home Assistant supports.

The station itself is added by its own integration (Ecowitt, Netatmo, ...).
Adding it to THEsmartHome picks which of its sensors are the outdoor values the
house uses: temperature, humidity, wind, gust, rain today, rain rate, solar
radiation and UV. THEsmartHome marks them with labels
("thesmarthome_station_temperature", ...), and the wall panels show the values
with those labels. A sensor can also be given a label by hand.

Sensors are told apart by their device class (the same for every brand), with
words in their names and IDs to choose between, for example, outdoor and indoor
temperature or wind and gust.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr

_LOGGER = logging.getLogger(__name__)

CONF_DEVICES = "devices"
CONF_BRAND = "brand"

LABEL_PREFIX = "thesmarthome_station_"


@dataclass(frozen=True)
class Brand:
    """A weather station brand and the Home Assistant integrations it comes in through."""

    key: str
    label: str
    domains: tuple[str, ...]
    # Where its integration is added: my.home-assistant.io starts the integration's own flow.
    integration: str


BRANDS: dict[str, Brand] = {
    b.key: b
    for b in (
        Brand("ecowitt", "Ecowitt", ("ecowitt",), "ecowitt"),
        Brand("fineoffset", "Fine Offset (Froggit, Sainlogic, Bresser WiFi …)", ("ecowitt",), "ecowitt"),
        Brand("netatmo", "Netatmo", ("netatmo",), "netatmo"),
        Brand("tempest", "WeatherFlow Tempest", ("weatherflow", "weatherflow_cloud"), "weatherflow"),
        Brand("davis", "Davis (WeatherLink)", ("weatherlink",), "weatherlink"),
        Brand("ambient", "Ambient Weather", ("ambient_station", "ambient_network"), "ambient_station"),
        Brand("other", "", (), ""),
    )
}

# The roles, in the order the panels use them.
ROLES = ("temperature", "humidity", "wind", "gust", "rain_today", "rain_rate", "solar", "uv")

_INDOOR = ("indoor", "inside", "inne", "inomhus", "_in_", "tempin", "humidityin", "console", "base")
_OUTDOOR = ("outdoor", "outside", "ute", "utomhus", "tempf", "tempc", "humidity")
_GUST = ("gust", "byig", "max")
_DAILY = ("daily", "today", "day", "idag", "dygn")
_NOT_DAILY = ("event", "hour", "week", "month", "year", "total", "rate", "last", "24h", "yesterday")
_RATE = ("rate", "intensity")


@dataclass
class _Sensor:
    entity_id: str
    device_class: str | None
    words: str  # entity ID, unique ID and names, lowercase


def _sensors(hass: HomeAssistant, device_ids: list[str]) -> list[_Sensor]:
    entities = er.async_get(hass)
    out = []
    entries = [e for d in device_ids for e in er.async_entries_for_device(entities, d)]
    for entry in entries:
        if entry.domain != "sensor" or entry.disabled_by:
            continue
        dc = entry.device_class or entry.original_device_class
        if dc is None and (state := hass.states.get(entry.entity_id)):
            dc = state.attributes.get("device_class")
        words = " ".join(
            str(x) for x in (entry.entity_id, entry.unique_id, entry.original_name, entry.name, entry.translation_key) if x
        ).lower()
        out.append(_Sensor(entry.entity_id, dc, words))
    return out


def _has(words: str, keys: tuple[str, ...]) -> bool:
    return any(k in words for k in keys)


def _best(candidates: list[_Sensor], prefer: tuple[str, ...] = (), avoid: tuple[str, ...] = ()) -> str | None:
    """The candidate with most preferred and fewest avoided words; ties keep the registry order."""
    if not candidates:
        return None
    scored = sorted(
        candidates, key=lambda s: (_has(s.words, avoid), not _has(s.words, prefer))
    )
    return scored[0].entity_id


@callback
def find_sensors(hass: HomeAssistant, device_ids: list[str]) -> dict[str, str]:
    """The station's sensor for each role it has: {role: entity_id}.

    A station can be several devices: Netatmo has one per module (outdoor, wind, rain).
    """
    sensors = _sensors(hass, device_ids)
    by_class: dict[str | None, list[_Sensor]] = {}
    for s in sensors:
        by_class.setdefault(s.device_class, []).append(s)
    found: dict[str, str | None] = {}

    found["temperature"] = _best(
        [s for s in by_class.get("temperature", []) if not _has(s.words, ("dew", "feels", "chill", "heat", "dagg", "soil", "wbgt"))],
        _OUTDOOR,
        _INDOOR,
    )
    found["humidity"] = _best(
        [s for s in by_class.get("humidity", []) if not _has(s.words, ("soil", "absolute"))], _OUTDOOR, _INDOOR
    )
    wind = by_class.get("wind_speed", [])
    found["wind"] = _best([s for s in wind if not _has(s.words, _GUST)], ("speed", "avg", "average"), ("lull", "min"))
    found["gust"] = _best([s for s in wind if _has(s.words, _GUST)], ("gust",), ("daily", "day", "max"))
    rain = by_class.get("precipitation", [])
    found["rain_today"] = _best(
        [s for s in rain if _has(s.words, _DAILY) and not _has(s.words, _NOT_DAILY)]
        or [s for s in rain if not _has(s.words, _NOT_DAILY)],
        _DAILY,
    )
    found["rain_rate"] = _best(by_class.get("precipitation_intensity", []) or [s for s in rain if _has(s.words, _RATE)])
    found["solar"] = _best(by_class.get("irradiance", []), ("solar", "radiation", "sol"))
    found["uv"] = _best([s for s in sensors if s.device_class in (None, "") and _has(s.words, ("uv",))])
    return {role: eid for role, eid in found.items() if eid}


WEATHER_CLASSES = {"temperature", "humidity", "wind_speed", "precipitation", "precipitation_intensity", "irradiance"}
OUTDOOR_ONLY = {"wind_speed", "precipitation", "precipitation_intensity", "irradiance"}


@callback
def is_station(hass: HomeAssistant, device_id: str) -> bool:
    """A device that measures outdoor weather: temperature plus wind or rain."""
    classes = {s.device_class for s in _sensors(hass, [device_id])}
    return "temperature" in classes and bool(classes & {"wind_speed", "precipitation", "precipitation_intensity"})


@callback
def find_stations(hass: HomeAssistant, brand: Brand) -> tuple[dict[str, str], list[str]]:
    """The devices that can be the station: ({device_id: name}, the ones to pick by default).

    For a brand: every device of its integrations with a weather sensor (Netatmo's
    outdoor, wind and rain modules are devices of their own). For "other": every
    device that looks like a weather station.
    """
    devices = dr.async_get(hass)
    found: dict[str, str] = {}
    default: list[str] = []
    for entry in hass.config_entries.async_entries():
        if entry.domain == "thesmarthome" or (brand.domains and entry.domain not in brand.domains):
            continue
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
            if device.id in found:
                continue
            sensors = _sensors(hass, [device.id])
            classes = {s.device_class for s in sensors}
            if not (classes & WEATHER_CLASSES) or (not brand.domains and not is_station(hass, device.id)):
                continue
            name = device.name_by_user or device.name or device.model or device.id
            found[device.id] = name
            words = f"{name} {device.model or ''}".lower()
            if classes & OUTDOOR_ONLY or _has(words, ("outdoor", "ute", "utomhus", "outside")):
                default.append(device.id)
    return found, default


@callback
def brand_installed(hass: HomeAssistant, brand: Brand) -> bool:
    return not brand.domains or any(hass.config_entries.async_entries(d) for d in brand.domains)


def label_id(role: str) -> str:
    return LABEL_PREFIX + role


@callback
def _ensure_label(hass: HomeAssistant, role: str) -> str | None:
    registry = lr.async_get(hass)
    lid = label_id(role)
    if registry.async_get_label(lid) is None:
        try:
            label = registry.async_create(
                f"THEsmartHome station {role.replace('_', ' ')}",
                icon="mdi:weather-partly-cloudy",
                description="The weather station's outdoor value that the wall panels show",
            )
        except ValueError:
            _LOGGER.warning("THEsmartHome could not create the label %s: the name is taken", lid)
            return None
        if label.label_id != lid:
            _LOGGER.warning("THEsmartHome created label %s, expected the ID %s", label.label_id, lid)
            return label.label_id
    return lid


@callback
def async_apply(hass: HomeAssistant, device_ids: list[str]) -> dict[str, str]:
    """Label the station's sensors, and take the labels off every other sensor."""
    chosen = find_sensors(hass, device_ids)
    entities = er.async_get(hass)
    for role in ROLES:
        lid = _ensure_label(hass, role) if role in chosen else label_id(role)
        if lid is None:
            continue
        for entry in list(entities.entities.values()):
            want = chosen.get(role) == entry.entity_id
            if (lid in entry.labels) != want:
                labels = set(entry.labels) | {lid} if want else set(entry.labels) - {lid}
                entities.async_update_entity(entry.entity_id, labels=labels)
    return chosen


@callback
def async_clear(hass: HomeAssistant) -> None:
    """Take THEsmartHome's station labels off every sensor (the station was removed)."""
    entities = er.async_get(hass)
    for entry in list(entities.entities.values()):
        mine = {lbl for lbl in entry.labels if lbl.startswith(LABEL_PREFIX)}
        if mine:
            entities.async_update_entity(entry.entity_id, labels=set(entry.labels) - mine)


@callback
def async_setup(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Label the station's sensors now, and again when its sensors change."""
    device_ids = list(entry.data[CONF_DEVICES])

    @callback
    def _refresh(event: Any = None) -> None:
        if event is not None and event.data.get("action") not in ("create", "remove"):
            return
        present = [d for d in device_ids if dr.async_get(hass).async_get(d) is not None]
        if present:
            async_apply(hass, present)

    _refresh()
    entry.async_on_unload(hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _refresh))


ROLE_NAMES = {
    "sv": {
        "temperature": "Temperatur", "humidity": "Luftfuktighet", "wind": "Vind", "gust": "Byvind",
        "rain_today": "Regn i dag", "rain_rate": "Regnintensitet", "solar": "Solinstrålning", "uv": "UV-index",
    },
    "en": {
        "temperature": "Temperature", "humidity": "Humidity", "wind": "Wind", "gust": "Gust",
        "rain_today": "Rain today", "rain_rate": "Rain rate", "solar": "Solar radiation", "uv": "UV index",
    },
}


def summary(hass: HomeAssistant, chosen: dict[str, str], language: str | None = "en") -> str:
    """One line per value found, for the flow's last step."""
    names = ROLE_NAMES["sv" if (language or "").startswith("sv") else "en"]
    lines = []
    for role in ROLES:
        if role in chosen:
            state = hass.states.get(chosen[role])
            value = f"{state.state} {state.attributes.get('unit_of_measurement', '')}".strip() if state else ""
            lines.append(f"- {names[role]}: {chosen[role]}" + (f" ({value})" if value else ""))
    return "\n".join(lines) or "-"
