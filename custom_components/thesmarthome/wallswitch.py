"""THEwallSwitch: turns THEsmartKnob and THEtoggleSwitches events into actions.

The THEwallSwitch controller (ESPHome) reports one sub-device per I2C address
("Slot 1 (0x36)" .. "Slot 8 (0x3D)") with the same entities on each:

    Module (text sensor)  THEsmartKnob / THEtoggleSwitches / empty / unknown
    Button (event)        press, double_press, long_press
    Rotation (event)      cw, ccw, held_cw, held_ccw
    Toggle 1/2 (event)    l1, l2, fault

Each controller is its own THEsmartHome config entry (kind "wallswitch",
unique ID = the controller's MAC). The user's choice per slot (name, room,
category, target) is stored in that entry's options under "slots", keyed by
the slot number. A replacement module set to the same DIP address therefore
keeps the settings.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import logging
import re
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later, async_track_state_change_event

from .const import CONF_KIND, CONF_MAC, CONF_SLOTS, DOMAIN, KIND_WALLSWITCH

_LOGGER = logging.getLogger(__name__)

CONF_WALLSWITCH = "wallswitch"

MANUFACTURER = "THEsmartHome"
# Controllers with firmware from before the rename to THEsmartHome.
OLD_MANUFACTURERS = ("THEopenHome",)
MODEL = "THEwallSwitch"
# Firmware built before the rename reports the old model name.
MODELS = (MODEL, "Wall Switch")
NUM_SLOTS = 8
BASE_ADDRESS = 0x36

MODULE_KNOB = "THEsmartKnob"
MODULE_TOGGLE = "THEtoggleSwitches"
MODULE_EMPTY = "empty"

ROLE_MODULE = "module"
ROLE_BUTTON = "button"
ROLE_ROTATION = "rotation"
ROLE_TOGGLE_1 = "toggle_1"
ROLE_TOGGLE_2 = "toggle_2"
ROLES_BY_NAME = {
    "module": ROLE_MODULE,
    "button": ROLE_BUTTON,
    "rotation": ROLE_ROTATION,
    "toggle 1": ROLE_TOGGLE_1,
    "toggle 2": ROLE_TOGGLE_2,
}
ROLES_FOR_MODULE = {
    MODULE_KNOB: {ROLE_MODULE, ROLE_BUTTON, ROLE_ROTATION},
    MODULE_TOGGLE: {ROLE_MODULE, ROLE_TOGGLE_1, ROLE_TOGGLE_2},
}

# Categories. The keys are stored in the options; labels live in strings.json.
KNOB_CATEGORIES: dict[str, tuple[str, ...]] = {
    # category: entity domains that fit it
    "volume": ("media_player",),
    "light": ("light",),
    "cover": ("cover",),
    "temperature": ("climate",),
    "color_temp": ("light",),
    "fan": ("fan",),
    "event": (),
}
TOGGLE_CATEGORIES: dict[str, tuple[str, ...]] = {
    "on_off": ("light", "switch", "fan", "input_boolean", "media_player", "climate"),
    "light": ("light",),
    "cover": ("cover",),
    "scene": ("scene",),
    "fan": ("fan",),
    "garage": ("cover",),
    "house_mode": ("input_select", "select"),
    "media": ("media_player",),
    "event": (),
}
HELD_NONE = "none"

STEP_SIZES = {"fine": 1, "normal": 4, "coarse": 10}
DEFAULT_STEP = "normal"

SLOT_NAME = re.compile(r"Slot (\d)")
ROTATION_COOLDOWN = 0.15  # seconds between service calls while the knob turns
VALUE_MEMORY = 2.0  # seconds a value we just set wins over the entity's state


def slot_address(slot: int) -> str:
    """0x36 for slot 1."""
    return f"0x{BASE_ADDRESS + slot - 1:02X}"


def issue_id(kind: str, controller: str, slot: int, extra: str = "") -> str:
    return f"wallswitch_{kind}_{controller}_{slot}{extra}"


@dataclass
class SlotInfo:
    """One address on one controller, as found in the registries."""

    controller_id: str
    controller_name: str
    slot: int
    device_id: str
    entities: dict[str, str] = field(default_factory=dict)  # role -> entity_id

    @property
    def address(self) -> str:
        return slot_address(self.slot)


@callback
def async_find_controllers(hass: HomeAssistant) -> dict[str, str]:
    """Return {device_id: name} of every THEwallSwitch controller."""
    return {
        device.id: device.name_by_user or device.name or device.id
        for device in dr.async_get(hass).devices.values()
        if device.manufacturer in (MANUFACTURER, *OLD_MANUFACTURERS) and device.model in MODELS
    }


@callback
def async_find_slots(hass: HomeAssistant) -> dict[tuple[str, int], SlotInfo]:
    """Return every slot sub-device of every controller, with its entities."""
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    controllers = async_find_controllers(hass)
    slots: dict[tuple[str, int], SlotInfo] = {}
    for device in dev_reg.devices.values():
        if device.via_device_id not in controllers:
            continue
        match = SLOT_NAME.match(device.name or "")
        if match is None:
            continue
        slot = int(match.group(1))
        info = SlotInfo(device.via_device_id, controllers[device.via_device_id], slot, device.id)
        for entry in er.async_entries_for_device(ent_reg, device.id, include_disabled_entities=True):
            role = ROLES_BY_NAME.get((entry.original_name or "").lower())
            if role is not None:
                info.entities[role] = entry.entity_id
        slots[(info.controller_id, slot)] = info
    return slots


def module_type(hass: HomeAssistant, info: SlotInfo) -> str | None:
    """THEsmartKnob, THEtoggleSwitches, empty, unknown, or None if not known yet."""
    entity_id = info.entities.get(ROLE_MODULE)
    state = hass.states.get(entity_id) if entity_id else None
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    return state.state


def get_settings(hass: HomeAssistant) -> dict[str, dict[str, dict[str, Any]]]:
    """The stored settings of every controller entry: {controller device id: {slot: settings}}."""
    settings: dict[str, dict[str, dict[str, Any]]] = {}
    for entry in hass.config_entries.async_entries(DOMAIN, include_ignore=False, include_disabled=False):
        if entry.data.get(CONF_KIND) != KIND_WALLSWITCH:
            continue
        device = dr.async_get(hass).async_get_device(
            connections={(dr.CONNECTION_NETWORK_MAC, entry.data[CONF_MAC])}
        )
        if device is not None:
            settings[device.id] = entry.options.get(CONF_SLOTS, {})
    return settings


def legacy_settings(entry: ConfigEntry) -> dict[str, dict[str, dict[str, Any]]]:
    """Settings stored on the house entry before each controller had its own entry."""
    return entry.options.get(CONF_WALLSWITCH, {})


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class WallSwitchManager:
    """Listens to the THEwallSwitch events and runs the chosen actions."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.slots: dict[tuple[str, int], SlotInfo] = {}
        self._by_entity: dict[str, tuple[SlotInfo, str]] = {}
        self._unsubs: list[Callable[[], None]] = []
        self._state_unsub: Callable[[], None] | None = None
        self._refresh_unsub: Callable[[], None] | None = None
        # Rotation that waits for the next service call: target key -> steps
        self._pending: dict[tuple[str, int, str], int] = {}
        self._cooldown: dict[tuple[str, int, str], Callable[[], None]] = {}
        # Values we just asked for: (entity_id, attribute) -> (value, time)
        self._recent: dict[tuple[str, str], tuple[float, float]] = {}

    # ------------------------------------------------------------ lifecycle

    async def async_start(self) -> None:
        self._unsubs.append(
            self.hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._schedule_refresh)
        )
        self._unsubs.append(
            self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._schedule_refresh)
        )
        self.refresh()

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._state_unsub:
            self._state_unsub()
            self._state_unsub = None
        if self._refresh_unsub:
            self._refresh_unsub()
            self._refresh_unsub = None
        for cancel in self._cooldown.values():
            cancel()
        self._cooldown.clear()

    @callback
    def _schedule_refresh(self, _event: Event | None = None) -> None:
        """Registry changes come in bursts when a controller is added; refresh once."""
        if self._refresh_unsub is not None:
            return

        @callback
        def _run(_now: Any) -> None:
            self._refresh_unsub = None
            self.refresh()

        self._refresh_unsub = async_call_later(self.hass, 1, _run)

    @callback
    def refresh(self) -> None:
        """Find the controllers again and listen to their entities."""
        self.slots = async_find_slots(self.hass)
        self._by_entity = {
            entity_id: (info, role)
            for info in self.slots.values()
            for role, entity_id in info.entities.items()
        }
        if self._state_unsub:
            self._state_unsub()
        self._state_unsub = async_track_state_change_event(
            self.hass, list(self._by_entity), self._on_state_change
        )
        for info in self.slots.values():
            self._apply_slot(info)

    # ------------------------------------------------------------ settings

    def settings_for(self, info: SlotInfo) -> dict[str, Any] | None:
        return get_settings(self.hass).get(info.controller_id, {}).get(str(info.slot))

    @callback
    def _apply_slot(self, info: SlotInfo) -> None:
        """Name, room, hidden entities and repairs for one slot."""
        mtype = module_type(self.hass, info)
        settings = self.settings_for(info)
        dev_reg = dr.async_get(self.hass)
        ent_reg = er.async_get(self.hass)

        if settings:
            device = dev_reg.async_get(info.device_id)
            if device is not None:
                changes: dict[str, Any] = {}
                if settings.get("name") and device.name_by_user != settings["name"]:
                    changes["name_by_user"] = settings["name"]
                if settings.get("area") and device.area_id != settings["area"]:
                    changes["area_id"] = settings["area"]
                if changes:
                    dev_reg.async_update_device(info.device_id, **changes)
            if settings.get("type") == "toggle":
                for index, role in enumerate((ROLE_TOGGLE_1, ROLE_TOGGLE_2)):
                    toggles = settings.get("toggles", [])
                    name = toggles[index].get("name") if index < len(toggles) else None
                    entity_id = info.entities.get(role)
                    entry = ent_reg.async_get(entity_id) if entity_id else None
                    if entry is not None and name and entry.name != name:
                        ent_reg.async_update_entity(entity_id, name=name)

        # Hide what does not fit the module; show it again when it does.
        if mtype is not None:
            wanted = ROLES_FOR_MODULE.get(mtype, {ROLE_MODULE})
            for role, entity_id in info.entities.items():
                entry = ent_reg.async_get(entity_id)
                if entry is None:
                    continue
                hide = role not in wanted
                if hide and entry.hidden_by is None:
                    ent_reg.async_update_entity(entity_id, hidden_by=er.RegistryEntryHider.INTEGRATION)
                elif not hide and entry.hidden_by is er.RegistryEntryHider.INTEGRATION:
                    ent_reg.async_update_entity(entity_id, hidden_by=None)

        # A module that is plugged in but not set up yet.
        new_id = issue_id("new", info.controller_id, info.slot)
        expected = {MODULE_KNOB: "knob", MODULE_TOGGLE: "toggle"}.get(mtype or "")
        if expected and (not settings or settings.get("type") != expected):
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                new_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="wallswitch_new_module",
                translation_placeholders={
                    "module": mtype or "",
                    "address": info.address,
                    "controller": info.controller_name,
                },
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, new_id)

        # A module that has settings but is gone.
        missing_id = issue_id("missing", info.controller_id, info.slot)
        if settings and mtype == MODULE_EMPTY:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                missing_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="wallswitch_missing_module",
                translation_placeholders={
                    "name": settings.get("name") or info.address,
                    "address": info.address,
                    "controller": info.controller_name,
                },
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, missing_id)

    # ------------------------------------------------------------ events

    @callback
    def _on_state_change(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        found = self._by_entity.get(entity_id)
        if found is None:
            return
        info, role = found
        old, new = event.data["old_state"], event.data["new_state"]
        if role == ROLE_MODULE:
            self._apply_slot(info)
            return
        # An event entity's state is the time of the last event. Coming back
        # from unavailable restores an old time: that is not a new event.
        if new is None or old is None:
            return
        if new.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        if old.state == STATE_UNAVAILABLE or old.state == new.state:
            return
        event_type = new.attributes.get("event_type")
        if not event_type:
            return
        settings = self.settings_for(info)
        if not settings:
            return
        if role == ROLE_ROTATION and settings.get("type") == "knob":
            self._on_rotation(info, settings, event_type)
        elif role == ROLE_BUTTON and settings.get("type") == "knob":
            if event_type == "press":
                self._run_knob_press(settings)
        elif role in (ROLE_TOGGLE_1, ROLE_TOGGLE_2) and settings.get("type") == "toggle":
            index = 0 if role == ROLE_TOGGLE_1 else 1
            toggles = settings.get("toggles", [])
            if index < len(toggles):
                self._on_toggle(info, index, toggles[index], event_type)

    # ------------------------------------------------------------ knob

    @callback
    def _on_rotation(self, info: SlotInfo, settings: dict[str, Any], event_type: str) -> None:
        held = event_type.startswith("held_")
        step = -1 if event_type.endswith("ccw") else 1
        if settings.get("invert"):
            step = -step
        which = "held" if held else "main"
        category = settings.get("held_category" if held else "category", HELD_NONE)
        if category in (HELD_NONE, "event"):
            return
        key = (info.controller_id, info.slot, which)
        self._pending[key] = self._pending.get(key, 0) + step
        if key not in self._cooldown:
            self._flush(key, settings)

    @callback
    def _flush(self, key: tuple[str, int, str], settings: dict[str, Any]) -> None:
        """Send what has piled up, then wait a little before the next call."""
        steps = self._pending.pop(key, 0)
        if steps == 0:
            self._cooldown.pop(key, None)
            return
        held = key[2] == "held"
        category = settings.get("held_category" if held else "category")
        entity_id = settings.get("held_entity" if held else "entity")
        if category and entity_id:
            self._run_knob_turn(category, entity_id, steps, STEP_SIZES.get(settings.get("step", DEFAULT_STEP), 4))

        @callback
        def _next(_now: Any) -> None:
            self._cooldown.pop(key, None)
            if self._pending.get(key):
                current = self.settings_for(self.slots[key[:2]]) if key[:2] in self.slots else None
                if current:
                    self._flush(key, current)
                else:
                    self._pending.pop(key, None)

        self._cooldown[key] = async_call_later(self.hass, ROTATION_COOLDOWN, _next)

    def _value(self, entity_id: str, attribute: str, default: float | None) -> float | None:
        """The entity's value, or the one we just set if the entity has not caught up."""
        recent = self._recent.get((entity_id, attribute))
        if recent and time.monotonic() - recent[1] < VALUE_MEMORY:
            return recent[0]
        state = self.hass.states.get(entity_id)
        value = state.attributes.get(attribute) if state else None
        if value is None:
            return default
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def _remember(self, entity_id: str, attribute: str, value: float) -> None:
        self._recent[(entity_id, attribute)] = (value, time.monotonic())

    @callback
    def _call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        _LOGGER.debug("THEwallSwitch: %s.%s %s", domain, service, data)
        self.hass.async_create_task(
            self.hass.services.async_call(domain, service, data, blocking=False),
            eager_start=True,
        )

    @callback
    def _run_knob_turn(self, category: str, entity_id: str, steps: int, step: int) -> None:
        if category == "volume":
            base = self._value(entity_id, "volume_level", 0.0) or 0.0
            value = round(_clamp(base + steps * step / 100, 0.0, 1.0), 3)
            self._remember(entity_id, "volume_level", value)
            self._call("media_player", "volume_set", {ATTR_ENTITY_ID: entity_id, "volume_level": value})
        elif category == "light":
            self._call("light", "turn_on", {ATTR_ENTITY_ID: entity_id, "brightness_step_pct": steps * step})
        elif category == "cover":
            base = self._value(entity_id, "current_position", 0.0) or 0.0
            value = int(_clamp(base + steps * step, 0, 100))
            self._remember(entity_id, "current_position", value)
            self._call("cover", "set_cover_position", {ATTR_ENTITY_ID: entity_id, "position": value})
        elif category == "temperature":
            state = self.hass.states.get(entity_id)
            increment = 0.5
            if state and state.attributes.get("target_temp_step"):
                increment = float(state.attributes["target_temp_step"])
            low = float(state.attributes.get("min_temp", 5)) if state else 5.0
            high = float(state.attributes.get("max_temp", 35)) if state else 35.0
            base = self._value(entity_id, "temperature", None)
            if base is None:
                return
            value = round(_clamp(base + steps * increment, low, high), 1)
            self._remember(entity_id, "temperature", value)
            self._call("climate", "set_temperature", {ATTR_ENTITY_ID: entity_id, "temperature": value})
        elif category == "color_temp":
            state = self.hass.states.get(entity_id)
            if state is None or state.state != STATE_ON:
                return
            low = float(state.attributes.get("min_color_temp_kelvin") or 2000)
            high = float(state.attributes.get("max_color_temp_kelvin") or 6500)
            base = self._value(entity_id, "color_temp_kelvin", (low + high) / 2)
            value = int(_clamp((base or low) + steps * step * 25, low, high))
            self._remember(entity_id, "color_temp_kelvin", value)
            self._call("light", "turn_on", {ATTR_ENTITY_ID: entity_id, "color_temp_kelvin": value})
        elif category == "fan":
            base = self._value(entity_id, "percentage", 0.0) or 0.0
            value = int(_clamp(base + steps * step, 0, 100))
            self._remember(entity_id, "percentage", value)
            self._call("fan", "set_percentage", {ATTR_ENTITY_ID: entity_id, "percentage": value})

    @callback
    def _run_knob_press(self, settings: dict[str, Any]) -> None:
        category, entity_id = settings.get("category"), settings.get("entity")
        if not entity_id:
            return
        service = {
            "volume": ("media_player", "media_play_pause"),
            "light": ("light", "toggle"),
            "color_temp": ("light", "toggle"),
            "cover": ("cover", "toggle"),
            "fan": ("fan", "toggle"),
        }.get(category or "")
        if service:
            self._call(service[0], service[1], {ATTR_ENTITY_ID: entity_id})

    # ------------------------------------------------------------ toggles

    @callback
    def _on_toggle(self, info: SlotInfo, index: int, toggle: dict[str, Any], event_type: str) -> None:
        fault_id = issue_id("fault", info.controller_id, info.slot, f"_{index + 1}")
        if event_type == "fault":
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                fault_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="wallswitch_toggle_fault",
                translation_placeholders={
                    "name": toggle.get("name") or f"Toggle {index + 1}",
                    "address": info.address,
                    "toggle": str(index + 1),
                },
            )
            return
        ir.async_delete_issue(self.hass, DOMAIN, fault_id)
        self._run_toggle(toggle, event_type == "l1")

    @callback
    def _run_toggle(self, toggle: dict[str, Any], l1: bool) -> None:
        category, entity_id = toggle.get("category"), toggle.get("entity")
        if category == "event" or not entity_id:
            return
        target = {ATTR_ENTITY_ID: entity_id}
        flip = toggle.get("mode") == "flip"

        if category == "on_off":
            if flip:
                self._call("homeassistant", "toggle", target)
            else:
                self._call("homeassistant", "turn_on" if l1 else "turn_off", target)
        elif category == "light":
            state = self.hass.states.get(entity_id)
            turn_on = l1 if not flip else not (state and state.state == STATE_ON)
            if turn_on:
                data = dict(target)
                if toggle.get("brightness"):
                    data["brightness_pct"] = int(toggle["brightness"])
                if toggle.get("color_temp"):
                    data["color_temp_kelvin"] = int(toggle["color_temp"])
                self._call("light", "turn_on", data)
            else:
                self._call("light", "turn_off", target)
        elif category in ("cover", "garage"):
            self._call("cover", "open_cover" if l1 else "close_cover", target)
        elif category == "scene":
            scene = entity_id if l1 else toggle.get("entity_b")
            if scene:
                self._call("scene", "turn_on", {ATTR_ENTITY_ID: scene})
        elif category == "fan":
            percentage = int(toggle.get("high", 100) if l1 else toggle.get("normal", 40))
            if percentage == 0:
                self._call("fan", "turn_off", target)
            else:
                self._call("fan", "set_percentage", {**target, "percentage": percentage})
        elif category == "house_mode":
            option = toggle.get("option_l1") if l1 else toggle.get("option_l2")
            if option:
                domain = entity_id.split(".", 1)[0]
                self._call(domain, "select_option", {**target, "option": option})
        elif category == "media":
            self._call("media_player", "media_play" if l1 else "media_pause", target)
