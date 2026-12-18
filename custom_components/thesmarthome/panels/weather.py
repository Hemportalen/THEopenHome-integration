"""The weather station, added from a panel (Admin › Enheter › Väderstation).

The station is added to THEsmartHome (Settings › Devices & services ›
THEsmartHome › Add device › Weather station), which labels its sensors. From a
panel the same flow is run step by step, so both ways give the same result.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

THESMARTHOME = "thesmarthome"
KIND = "weather_station"


class WeatherError(Exception):
    """The flow could not be run: THEsmartHome is missing, or a station is already added."""


async def _to_station_step(hass: HomeAssistant, brand: str) -> dict[str, Any]:
    """Start THEsmartHome's flow and answer it up to the station step (or as far as it goes)."""
    if not hass.config_entries.async_entries(THESMARTHOME):
        raise WeatherError("no_thesmarthome")
    flows = hass.config_entries.flow
    result = await flows.async_init(THESMARTHOME, context={"source": "user"})
    if result.get("step_id") == "add":
        result = await flows.async_configure(result["flow_id"], {"kind": KIND})
    if result.get("step_id") == "weather":
        result = await flows.async_configure(result["flow_id"], {"brand": brand})
    return result


def _abort(hass: HomeAssistant, result: dict[str, Any]) -> None:
    if result.get("type") is FlowResultType.FORM:
        hass.config_entries.flow.async_abort(result["flow_id"])


def _stations(result: dict[str, Any]) -> tuple[list[dict[str, str]], list[str]]:
    """The choices and defaults of the flow's station field."""
    for key, selector in result["data_schema"].schema.items():
        if str(key) == "devices":
            options = selector.config.get("options", [])
            default = key.default() if callable(getattr(key, "default", None)) else []
            return [{"id": o["value"], "name": o["label"]} for o in options], list(default or [])
    return [], []


async def async_query(hass: HomeAssistant, brand: str) -> dict[str, Any]:
    """The stations Home Assistant has for a brand."""
    result = await _to_station_step(hass, brand)
    try:
        if result.get("type") is FlowResultType.ABORT:
            if result.get("reason") == "already_configured" or result.get("reason") == "no_devices_found":
                raise WeatherError("already_added")
            return {"installed": True, "stations": [], "picked": []}
        if result.get("step_id") == "weather_integration":
            return {"installed": False, "stations": [], "picked": []}
        if result.get("step_id") != "weather_station":
            raise WeatherError("unexpected")
        stations, picked = _stations(result)
        return {"installed": True, "stations": stations, "picked": picked}
    finally:
        _abort(hass, result)


async def async_save(hass: HomeAssistant, brand: str, devices: list[str], name: str) -> dict[str, Any]:
    """Add the station. Returns the values it gives the house."""
    result = await _to_station_step(hass, brand)
    if result.get("step_id") != "weather_station":
        _abort(hass, result)
        raise WeatherError("no_station")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"devices": devices, "name": name or "Väderstation"}
    )
    if result.get("type") is not FlowResultType.CREATE_ENTRY:
        _abort(hass, result)
        return {"ok": False, "values": []}
    values = []
    for line in str((result.get("description_placeholders") or {}).get("values", "")).splitlines():
        label, _, rest = line.removeprefix("- ").partition(": ")
        value = rest[rest.find("(") + 1 : -1] if rest.endswith(")") else ""
        if label:
            values.append({"k": label, "v": value or "–"})
    return {"ok": True, "values": values}
