"""Tests for THEwallSwitch: discovery, actions, repairs and the options flow."""

from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.thesmarthome.const import CONF_MODULES, DOMAIN

MAC = "aa:bb:cc:dd:ee:01"
ROLES = {"module": "Module", "button": "Button", "rotation": "Rotation", "toggle_1": "Toggle 1", "toggle_2": "Toggle 2"}
DOMAIN_OF = {"module": "sensor", "button": "event", "rotation": "event", "toggle_1": "event", "toggle_2": "event"}


class FakeController:
    """Registers a THEwallSwitch controller the way ESPHome would."""

    def __init__(self, hass: HomeAssistant, model: str = "THEwallSwitch") -> None:
        self.hass = hass
        self.esphome = MockConfigEntry(domain="esphome", title="THEwallSwitch")
        self.esphome.add_to_hass(hass)
        dev_reg = dr.async_get(hass)
        self.device = dev_reg.async_get_or_create(
            config_entry_id=self.esphome.entry_id,
            identifiers={("esphome", "ctrl")},
            connections={(dr.CONNECTION_NETWORK_MAC, MAC)},
            manufacturer="THEsmartHome",
            model=model,
            name="THEwallSwitch a1b2c3",
        )
        self.entities: dict[int, dict[str, str]] = {}
        self.devices: dict[int, str] = {}
        ent_reg = er.async_get(hass)
        for slot in range(1, 9):
            sub = dev_reg.async_get_or_create(
                config_entry_id=self.esphome.entry_id,
                identifiers={("esphome", f"ctrl_{slot}")},
                name=f"Slot {slot} (0x{0x35 + slot:02X})",
                via_device=("esphome", "ctrl"),
            )
            self.devices[slot] = sub.id
            self.entities[slot] = {}
            for role, name in ROLES.items():
                entry = ent_reg.async_get_or_create(
                    DOMAIN_OF[role] if role != "module" else "sensor",
                    "esphome",
                    f"ctrl-{slot}-{role}",
                    device_id=sub.id,
                    original_name=name,
                    suggested_object_id=f"slot_{slot}_{role}",
                    config_entry=self.esphome,
                )
                self.entities[slot][role] = entry.entity_id
                state = "empty" if role == "module" else "2026-12-16T00:00:00.000+00:00"
                hass.states.async_set(entry.entity_id, state, {"event_type": "l1"} if role != "module" else {})
        self._tick = 0

    def set_module(self, slot: int, module: str) -> None:
        self.hass.states.async_set(self.entities[slot]["module"], module)

    def fire(self, slot: int, role: str, event_type: str) -> None:
        self._tick += 1
        stamp = (dt_util.utcnow() + timedelta(milliseconds=self._tick)).isoformat()
        self.hass.states.async_set(self.entities[slot][role], stamp, {"event_type": event_type})


async def _setup(hass: HomeAssistant, wallswitch: dict) -> MockConfigEntry:
    config_dir = Path(hass.config.config_dir)
    (config_dir / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    entry = MockConfigEntry(domain=DOMAIN, options={CONF_MODULES: [], "wallswitch": wallswitch})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def controller(hass: HomeAssistant) -> FakeController:
    ctrl = FakeController(hass)
    ctrl.set_module(1, "THEsmartKnob")
    ctrl.set_module(2, "THEtoggleSwitches")
    return ctrl


def _knob(**extra) -> dict:
    return {
        "type": "knob",
        "name": "Vridknapp soffa",
        "category": "volume",
        "entity": "media_player.vardagsrum",
        "held_category": "light",
        "held_entity": "light.taklampa",
        "step": "normal",
        "invert": False,
        **extra,
    }


def _toggles() -> dict:
    return {
        "type": "toggle",
        "name": "Brytare hall",
        "toggles": [
            {"name": "Gardiner", "category": "cover", "mode": "position", "entity": "cover.gardin"},
            {"name": "Taklampa", "category": "light", "mode": "position", "entity": "light.hall", "brightness": 80},
        ],
    }


async def test_knob_volume_press_and_held(hass: HomeAssistant, controller: FakeController) -> None:
    volume = async_mock_service(hass, "media_player", "volume_set")
    play = async_mock_service(hass, "media_player", "media_play_pause")
    light = async_mock_service(hass, "light", "turn_on")
    hass.states.async_set("media_player.vardagsrum", "playing", {"volume_level": 0.5})
    ctrl_id = controller.device.id
    await _setup(hass, {ctrl_id: {"1": _knob()}})

    # The first step goes out at once, the rest are added up during the cooldown.
    for _ in range(3):
        controller.fire(1, "rotation", "cw")
    await hass.async_block_till_done()
    assert [c.data["volume_level"] for c in volume] == [0.54]
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()
    assert [c.data["volume_level"] for c in volume] == [0.54, 0.62]

    controller.fire(1, "button", "press")
    await hass.async_block_till_done()
    assert len(play) == 1

    controller.fire(1, "rotation", "held_ccw")
    await hass.async_block_till_done()
    assert light[-1].data["brightness_step_pct"] == -4


async def test_knob_invert(hass: HomeAssistant, controller: FakeController) -> None:
    fan = async_mock_service(hass, "fan", "set_percentage")
    hass.states.async_set("fan.kok", "on", {"percentage": 50})
    await _setup(hass, {controller.device.id: {"1": _knob(category="fan", entity="fan.kok", invert=True, step="coarse")}})
    controller.fire(1, "rotation", "cw")
    await hass.async_block_till_done()
    assert fan[0].data["percentage"] == 40


async def test_toggles_and_fault(hass: HomeAssistant, controller: FakeController) -> None:
    open_ = async_mock_service(hass, "cover", "open_cover")
    close = async_mock_service(hass, "cover", "close_cover")
    light_on = async_mock_service(hass, "light", "turn_on")
    await _setup(hass, {controller.device.id: {"2": _toggles()}})

    controller.fire(2, "toggle_1", "l2")
    await hass.async_block_till_done()
    assert len(close) == 1

    controller.fire(2, "toggle_2", "l1")
    await hass.async_block_till_done()
    assert light_on[0].data["brightness_pct"] == 80

    controller.fire(2, "toggle_1", "fault")
    await hass.async_block_till_done()
    issues = ir.async_get(hass)
    fault = f"wallswitch_fault_{controller.device.id}_2_1"
    assert issues.async_get_issue(DOMAIN, fault) is not None
    assert len(open_) == 0

    controller.fire(2, "toggle_1", "l1")
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, fault) is None
    assert len(open_) == 1


async def test_reconnect_is_not_an_event(hass: HomeAssistant, controller: FakeController) -> None:
    close = async_mock_service(hass, "cover", "close_cover")
    await _setup(hass, {controller.device.id: {"2": _toggles()}})
    entity_id = controller.entities[2]["toggle_1"]
    hass.states.async_set(entity_id, "unavailable")
    await hass.async_block_till_done()
    hass.states.async_set(entity_id, "2026-12-16T00:00:00.000+00:00", {"event_type": "l2"})
    await hass.async_block_till_done()
    assert len(close) == 0


async def test_names_rooms_hidden_entities_and_issues(hass: HomeAssistant, controller: FakeController) -> None:
    area = ar.async_get(hass).async_create("Vardagsrum")
    await _setup(hass, {controller.device.id: {"1": _knob(area=area.id)}})
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    knob_dev = dev_reg.async_get(controller.devices[1])
    assert knob_dev.name_by_user == "Vridknapp soffa"
    assert knob_dev.area_id == area.id

    # Toggle entities are hidden on a knob slot, knob entities on a toggle slot.
    assert ent_reg.async_get(controller.entities[1]["toggle_1"]).hidden_by is er.RegistryEntryHider.INTEGRATION
    assert ent_reg.async_get(controller.entities[1]["rotation"]).hidden_by is None
    assert ent_reg.async_get(controller.entities[2]["rotation"]).hidden_by is er.RegistryEntryHider.INTEGRATION
    # Empty slots show only the Module sensor.
    assert ent_reg.async_get(controller.entities[5]["button"]).hidden_by is er.RegistryEntryHider.INTEGRATION
    assert ent_reg.async_get(controller.entities[5]["module"]).hidden_by is None

    issues = ir.async_get(hass)
    ctrl = controller.device.id
    assert issues.async_get_issue(DOMAIN, f"wallswitch_new_{ctrl}_2") is not None  # toggles not set up
    assert issues.async_get_issue(DOMAIN, f"wallswitch_new_{ctrl}_1") is None

    # The knob is unplugged: missing; plugged back in: fine again.
    controller.set_module(1, "empty")
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, f"wallswitch_missing_{ctrl}_1") is not None
    controller.set_module(1, "THEsmartKnob")
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, f"wallswitch_missing_{ctrl}_1") is None


def _controller_entry(hass: HomeAssistant) -> MockConfigEntry:
    entries = [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("kind") == "wallswitch"]
    assert len(entries) == 1
    return entries[0]


async def test_options_flow_sets_up_modules(hass: HomeAssistant, controller: FakeController) -> None:
    house = await _setup(hass, {controller.device.id: {}})
    entry = _controller_entry(hass)
    flow = hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "ws_slots"
    assert set(result["menu_options"]) == {"ws_slot_1", "ws_slot_2", "ws_save"}
    assert "THEsmartKnob" in result["menu_options"]["ws_slot_1"]

    result = await flow.async_configure(result["flow_id"], {"next_step_id": "ws_slot_1"})
    assert result["step_id"] == "ws_knob"
    result = await flow.async_configure(
        result["flow_id"],
        {"name": "Soffa", "category": "volume", "held_category": "none", "step": "fine", "invert": False},
    )
    assert result["step_id"] == "ws_knob_targets"
    result = await flow.async_configure(result["flow_id"], {"entity": "media_player.vardagsrum"})
    assert result["step_id"] == "ws_slots"

    result = await flow.async_configure(result["flow_id"], {"next_step_id": "ws_slot_2"})
    assert result["step_id"] == "ws_toggle"
    result = await flow.async_configure(
        result["flow_id"],
        {
            "name": "Hall",
            "t1_name": "Scen",
            "t1_category": "scene",
            "t1_mode": "position",
            "t2_name": "Egen",
            "t2_category": "event",
            "t2_mode": "position",
        },
    )
    assert result["step_id"] == "ws_toggle_targets"
    result = await flow.async_configure(
        result["flow_id"], {"t1_entity": "scene.mys", "t1_entity_b": "scene.stark"}
    )
    assert result["step_id"] == "ws_slots"
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "ws_save"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    saved = entry.options["slots"]
    assert saved["1"]["entity"] == "media_player.vardagsrum"
    assert saved["1"]["step"] == "fine"
    assert saved["2"]["toggles"][0] == {
        "name": "Scen",
        "category": "scene",
        "mode": "position",
        "entity": "scene.mys",
        "entity_b": "scene.stark",
    }
    assert saved["2"]["toggles"][1]["category"] == "event"
    assert house.options[CONF_MODULES] == []
    # Settings apply without a reload: the new-module repairs are gone.
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, f"wallswitch_new_{controller.device.id}_2") is None


async def test_options_flow_without_controller(hass: HomeAssistant) -> None:
    await _setup(hass, {})
    entry = MockConfigEntry(domain=DOMAIN, unique_id=MAC, data={"kind": "wallswitch", "mac": MAC, "name": "Hall"})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_wallswitch"


async def test_controller_with_old_model_name(hass: HomeAssistant) -> None:
    """Firmware built before the rename reports "Wall Switch" and is still found."""
    from custom_components.thesmarthome.wallswitch import async_find_controllers

    old = FakeController(hass, model="Wall Switch")
    assert old.device.id in async_find_controllers(hass)
