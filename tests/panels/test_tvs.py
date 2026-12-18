"""THEtv: a sleeping TV is turned on with infrared for the doorbell, only when someone is in its room."""

from __future__ import annotations

import sys
import types
from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.thesmarthome.panels.const import DATA_HOUSE, DOMAIN, ENTRY_DOMAIN
from custom_components.thesmarthome.panels.house import build_house
from custom_components.thesmarthome.panels.tvs import DATA_TVS, TvManager


def _fake_infrared(sent: list[tuple[str, list[int]]], listeners: dict[str, Any]) -> types.ModuleType:
    """Home Assistant's infrared platform (2026.4+), as far as THEtv uses it."""
    mod = types.ModuleType("homeassistant.components.infrared")
    mod.async_get_emitters = lambda hass: ["infrared.vardagsrum_ir"]
    mod.async_get_receivers = lambda hass: ["infrared.vardagsrum_ir_mottagare"]

    async def send(hass, entity_id, command, context=None):
        sent.append((entity_id, command.get_raw_timings()))

    def subscribe(hass, entity_id, cb):
        listeners[entity_id] = cb
        return lambda: listeners.pop(entity_id, None)

    mod.async_send_command = send
    mod.async_subscribe_receiver = subscribe
    return mod


async def _setup(hass: HomeAssistant) -> TvManager:
    await async_setup_component(hass, "http", {})
    area = ar.async_get(hass).async_create("Vardagsrum")
    reg = er.async_get(hass)
    reg.async_get_or_create("event", "unifi_access", "d1-doorbell", suggested_object_id="ytterdorr_ring", original_device_class="doorbell")
    reg.async_get_or_create(
        "binary_sensor", "esphome", "vardagsrum_presence", suggested_object_id="vardagsrum_narvaro", original_device_class="occupancy"
    )
    reg.async_update_entity("binary_sensor.vardagsrum_narvaro", area_id=area.id)
    hass.states.async_set("event.ytterdorr_ring", "2026-12-16T10:00:00+00:00", {"device_class": "doorbell", "event_type": "ring"})
    hass.states.async_set("binary_sensor.vardagsrum_narvaro", "off", {"device_class": "occupancy"})
    entry = MockConfigEntry(domain=ENTRY_DOMAIN, title="Entré", unique_id="panel-entre", data={"kind": "panel", "panel_id": "panel-entre", "host": "10.0.50.22"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.data[DOMAIN][DATA_HOUSE].model = build_house(hass)
    hass.config.components.add("infrared")
    return hass.data[DOMAIN][DATA_TVS]


async def _ring(hass: HomeAssistant, minute: int) -> None:
    hass.states.async_set("event.ytterdorr_ring", f"2026-12-16T10:{minute:02d}:00+00:00", {"device_class": "doorbell", "event_type": "ring"})
    await hass.async_block_till_done()


async def test_sleeping_tv_is_woken_for_the_doorbell(hass: HomeAssistant) -> None:
    sent: list = []
    listeners: dict = {}
    tvs = await _setup(hass)
    room = next(r for r in hass.data[DOMAIN][DATA_HOUSE].model["rooms"] if r["name"] == "Vardagsrum")
    with patch.dict(sys.modules, {"homeassistant.components.infrared": _fake_infrared(sent, listeners)}):
        import homeassistant.components as comps

        setattr(comps, "infrared", sys.modules["homeassistant.components.infrared"])
        pushed: list[dict] = []
        push = pushed.append
        # A TV paired earlier with a brand's ready code (separate on and off) keeps it.
        tvs.tvs["tv1"] = {"code": {"kind": "preset", "brand": "samsung"}}
        tvs.hello("tv1", "Vardagsrum", room["id"], True, push)
        tvs.set("tv1", {"emitter": "infrared.vardagsrum_ir"})
        assert pushed[-1]["code"] == {"kind": "preset", "brand": "samsung", "name": "Samsung"}
        emitter = tvs.ir_devices()["emitters"][0]
        assert emitter["id"] == "infrared.vardagsrum_ir"
        # The learning listens on the house's receiver, as this transmitter cannot listen itself.
        assert emitter["receiver"]["id"] == "infrared.vardagsrum_ir_mottagare" and not emitter["receiver"]["same"]

        # The TV is on: it shows the doorbell itself, nothing is sent.
        hass.states.async_set("binary_sensor.vardagsrum_narvaro", "on", {"device_class": "occupancy"})
        await _ring(hass, 1)
        assert sent == []

        # The TV is off (gone), but nobody is in the room: it stays off.
        tvs.bye("tv1", push)
        hass.states.async_set("binary_sensor.vardagsrum_narvaro", "off", {"device_class": "occupancy"})
        await _ring(hass, 2)
        assert sent == []

        # Someone is in the room: it is turned on, and told why when it says hello.
        hass.states.async_set("binary_sensor.vardagsrum_narvaro", "on", {"device_class": "occupancy"})
        await _ring(hass, 3)
        assert len(sent) == 1 and sent[0][0] == "infrared.vardagsrum_ir"
        tvs.hello("tv1", "Vardagsrum", room["id"], True, push)
        assert pushed[-1]["wake"]["kind"] == "bell"

        # The camera went away: turned off again, with the off code (not the same as on).
        with patch("custom_components.thesmarthome.panels.tvs.asyncio.sleep"):
            await tvs.done("tv1")
        assert len(sent) == 2 and sent[1][1] != sent[0][1]
        assert tvs.public("tv1")["wake"] is None

        # Learning the power button from the TV's own remote, on the TV's transmitter's receiver.
        task = hass.async_create_task(tvs.learn("tv1"))
        for _ in range(5):
            if listeners:
                break
            await hass.async_block_till_done()
        timings = [9000, -4500, 560, -560, 560, -1690, 560, -560, 560]
        listeners["infrared.vardagsrum_ir_mottagare"](types.SimpleNamespace(timings=timings, modulation=38000))
        assert await task is True
        assert tvs.public("tv1")["code"] == {"kind": "learned"}
        assert await tvs.power("tv1", on=True)
        assert sent[-1][1] == timings
        delattr(comps, "infrared")


async def test_unknown_car_wakes_the_tv_alarm_on_or_off(hass: HomeAssistant) -> None:
    sent: list = []
    reg = er.async_get(hass)
    reg.async_get_or_create("event", "unifiprotect", "c1_vehicle", suggested_object_id="infart_vehicle", translation_key="vehicle")
    reg.async_get_or_create("alarm_control_panel", "manual", "larm", suggested_object_id="larm")
    hass.states.async_set("event.infart_vehicle", "2026-12-16T10:00:00+00:00", {"event_type": "detected"})
    hass.states.async_set("alarm_control_panel.larm", "disarmed")
    tvs = await _setup(hass)
    hass.data[DOMAIN]["store"].set_plates([{"id": 1, "plate": "ABC 123"}])
    room = next(r for r in hass.data[DOMAIN][DATA_HOUSE].model["rooms"] if r["name"] == "Vardagsrum")
    with patch.dict(sys.modules, {"homeassistant.components.infrared": _fake_infrared(sent, {})}):
        import homeassistant.components as comps

        setattr(comps, "infrared", sys.modules["homeassistant.components.infrared"])
        tvs.tvs["tv1"] = {"name": "Vardagsrum", "room": room["id"], "emitter": "infrared.vardagsrum_ir", "code": {"kind": "preset", "brand": "lg"}}
        hass.states.async_set("binary_sensor.vardagsrum_narvaro", "on", {"device_class": "occupancy"})

        async def car(minute: int, plate: str | None) -> None:
            attrs = {"event_type": "detected", **({"license_plate": plate} if plate else {})}
            hass.states.async_set("event.infart_vehicle", f"2026-12-16T10:{minute:02d}:00+00:00", attrs)
            await hass.async_block_till_done()

        await car(1, "abc123")  # an approved car: nothing
        assert sent == []
        await car(2, "XYZ789")  # an unknown car, also with the alarm off
        assert len(sent) == 1
        assert "time" in hass.data[DOMAIN]["unknown_car"]
        tvs.woke.clear()
        hass.states.async_set("alarm_control_panel.larm", "armed_away")
        await car(3, "XYZ789")
        assert len(sent) == 2
        assert tvs.public("tv1")["wake"]["what"] == "unknown_vehicle"
        tvs.woke.clear()
        await car(4, None)  # a plate that could not be read counts as unknown
        assert len(sent) == 3
        delattr(comps, "infrared")


async def test_learning_gives_up_after_five_seconds(hass: HomeAssistant) -> None:
    """No power button within five seconds: nothing is kept, and the TV can try again."""
    tvs = await _setup(hass)
    listeners: dict = {}
    with patch.dict(sys.modules, {"homeassistant.components.infrared": _fake_infrared([], listeners)}):
        import homeassistant.components as comps

        setattr(comps, "infrared", sys.modules["homeassistant.components.infrared"])
        tvs.set("tv1", {"emitter": "infrared.vardagsrum_ir"})
        with patch("custom_components.thesmarthome.panels.tvs.LEARN_SECONDS", 0.01):
            assert await tvs.learn("tv1") is False
        assert listeners == {} and tvs.public("tv1")["code"] is None
        delattr(comps, "infrared")


async def test_google_tv_paired_earlier_is_turned_on_over_the_network(hass: HomeAssistant) -> None:
    """A Google TV / Android TV paired earlier with Android TV Remote keeps it (no longer offered)."""
    er.async_get(hass).async_get_or_create("remote", "androidtv_remote", "aa:bb", suggested_object_id="vardagsrum_tv")
    tvs = await _setup(hass)
    hass.config.components.remove("infrared")
    on = async_mock_service(hass, "remote", "turn_on")
    off = async_mock_service(hass, "remote", "turn_off")
    room = next(r for r in hass.data[DOMAIN][DATA_HOUSE].model["rooms"] if r["name"] == "Vardagsrum")
    assert tvs.ir_devices() == {"supported": False, "emitters": [], "receivers": []}

    tvs.tvs["tv1"] = {"name": "Vardagsrum", "room": room["id"], "code": {"kind": "network", "entity": "remote.vardagsrum_tv"}}
    assert tvs.public("tv1")["code"] == {"kind": "network", "entity": "remote.vardagsrum_tv"}
    hass.states.async_set("binary_sensor.vardagsrum_narvaro", "on", {"device_class": "occupancy"})
    await _ring(hass, 5)
    assert [c.data["entity_id"] for c in on] == ["remote.vardagsrum_tv"]
    with patch("custom_components.thesmarthome.panels.tvs.asyncio.sleep"):
        await tvs.done("tv1")
    assert [c.data["entity_id"] for c in off] == ["remote.vardagsrum_tv"]
