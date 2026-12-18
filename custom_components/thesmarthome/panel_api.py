"""What the wall panels (THEhomeDisplay) do with THEsmartHome, by touch.

The panels' integration finds this in hass.data[DOMAIN]["panel_api"] and calls it from its
own websocket commands, which check the house code or an unlocked Admin first. Everything
here changes the same things as the cards and Configure under Settings › Devices & services
› THEsmartHome, so the panel and Home Assistant always agree:

- a new Satellite1: found on the network, added with its room and a name the user writes;
- a Satellite1's settings: name, room, voice (wake word, sensitivity, assistant, wake
  sound), where the answers are spoken, and the role used when the voice is not known;
- a person's role, which follows them wherever their voice is recognised;
- a new THEwallSwitch, added like a Satellite1, and what each of its modules does;
- a new Everything Presence Pro, added the same way, and its settings: the room drawn
  around it, its zones, how long presence lasts, range, sensitivity, LED and relay.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar

from . import presence, roles, satellite1, speakers, wallswitch
from .const import (
    CONF_AREA,
    CONF_KIND,
    CONF_MAC,
    CONF_NAME,
    CONF_PEOPLE,
    CONF_REPLY,
    CONF_ROOM,
    CONF_SLOTS,
    CONF_SPEAKER,
    DOMAIN,
    KIND_PRESENCE,
    KIND_SATELLITE1,
    KIND_WALLSWITCH,
    REPLIES,
    REPLY_SPEAKER,
)
from .devices import (
    DEVICE_TYPES,
    async_add_to_esphome,
    async_apply_name_and_area,
    device_entries,
    device_for_mac,
    forget,
    house_entry,
    pending,
    registry_devices,
)
from .get_to_know import person_for

DATA_PANEL_API = "panel_api"
PANEL_KINDS = (KIND_SATELLITE1, KIND_WALLSWITCH, KIND_PRESENCE)
SOURCE_ADD_DEVICE = "add_device"  # config_flow.SOURCE_ADD_DEVICE
VOICE = (
    satellite1.SETTING_WAKE_WORD,
    satellite1.SETTING_WAKE_WORD_2,
    satellite1.SETTING_SENSITIVITY,
    satellite1.SETTING_PIPELINE,
    satellite1.SETTING_WAKE_SOUND,
)


class PanelApiError(Exception):
    """The panel asked for something that is not there (key: why)."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


def clean_role(value: dict[str, Any], person: bool = False) -> dict[str, Any]:
    """A role as the forms store it (a person's role has no name: it is the person)."""
    age = value.get(roles.CONF_AGE)
    role = {
        roles.CONF_CHILD: bool(value.get(roles.CONF_CHILD)),
        roles.CONF_AGE: int(age) if isinstance(age, (int, float)) and 2 <= age <= 18 else None,
        roles.CONF_ROLES: [r for r in roles.ROLES if r in (value.get(roles.CONF_ROLES) or [])],
        roles.CONF_INSTRUCTIONS: str(value.get(roles.CONF_INSTRUCTIONS) or "").strip()[:2000],
        roles.CONF_CONTROL: bool(value.get(roles.CONF_CONTROL, True)),
    }
    if not person:
        role[roles.CONF_PERSON] = str(value.get(roles.CONF_PERSON) or "").strip()[:80]
    return role


class PanelApi:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    # -- New Satellite1 ------------------------------------------------------------------

    @callback
    def found(self, kind: str = KIND_SATELLITE1) -> list[dict[str, Any]]:
        """Devices of this kind (Satellite1, THEwallSwitch) found and not added: [{mac, name}]
        (the same list as the card's)."""
        if kind not in PANEL_KINDS:
            raise PanelApiError("not_found")
        dtype = DEVICE_TYPES[kind]
        added = {e.unique_id for e in self.hass.config_entries.async_entries(DOMAIN)}
        found = {mac: dict(info) for mac, info in pending(self.hass, kind).items()}
        for mac, device in registry_devices(self.hass, dtype).items():
            found.setdefault(mac, {CONF_MAC: mac, CONF_NAME: device.name_by_user or device.name or dtype.label})
        return [
            {"mac": mac, "name": info.get(CONF_NAME) or dtype.label}
            for mac, info in sorted(found.items())
            if mac not in added
        ]

    async def add(self, mac: str, name: str, area: str | None, kind: str = KIND_SATELLITE1) -> str:
        """Add a device found on the network, with its room and name. Returns its entry ID."""
        if kind not in PANEL_KINDS:
            raise PanelApiError("not_found")
        info = dict(pending(self.hass, kind).get(mac) or {})
        if not info and mac not in registry_devices(self.hass, DEVICE_TYPES[kind]):
            raise PanelApiError("not_found")
        name = name.strip()[:60]
        if not name:
            raise PanelApiError("no_name")
        info.update({CONF_MAC: mac, CONF_KIND: kind, CONF_NAME: name, CONF_AREA: area or None})
        await async_add_to_esphome(self.hass, info)
        await self.hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ADD_DEVICE}, data=info)
        forget(self.hass, kind, mac)
        # The card in Home Assistant goes when nothing is left on it.
        if not self.found(kind):
            for flow in self.hass.config_entries.flow.async_progress_by_handler(DOMAIN):
                if flow["context"].get(CONF_KIND) == kind:
                    self.hass.config_entries.flow.async_abort(flow["flow_id"])
        entry = next((e for e in self.hass.config_entries.async_entries(DOMAIN) if e.unique_id == mac), None)
        if entry is None:
            raise PanelApiError("not_added")
        return entry.entry_id

    # -- The Satellite1 in the house --------------------------------------------------------

    @callback
    def satellites(self, kind: str = KIND_SATELLITE1) -> list[dict[str, Any]]:
        """[{entry_id, name, area, room}], by room."""
        areas = ar.async_get(self.hass)
        out = []
        for entry in device_entries(self.hass, kind):
            device = device_for_mac(self.hass, entry.data[CONF_MAC])
            area_id = (device.area_id if device else None) or entry.data.get(CONF_AREA)
            area = areas.async_get_area(area_id) if area_id else None
            name = (device.name_by_user or device.name) if device else None
            out.append({
                "entry_id": entry.entry_id, "name": name or entry.title,
                "area": area_id, "room": area.name if area else "",
            })
        return sorted(out, key=lambda s: (s["room"], s["name"]))

    @callback
    def wallswitches(self) -> list[dict[str, Any]]:
        return self.satellites(KIND_WALLSWITCH)

    def _entry(self, entry_id: str, kind: str = KIND_SATELLITE1) -> Any:
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.data.get(CONF_KIND) != kind:
            raise PanelApiError("not_found")
        return entry

    @callback
    def settings(self, entry_id: str) -> dict[str, Any]:
        """Everything Configure shows for one Satellite1, with the choices for each."""
        entry = self._entry(entry_id)
        me = next(s for s in self.satellites() if s["entry_id"] == entry_id)
        entities = satellite1.find_entities(self.hass, entry.data[CONF_MAC])
        values = satellite1.current_values(self.hass, entities)
        voice = {
            key: {"value": values[key][0], "options": list(values[key][1] or [])}
            for key in VOICE if key in values
        }
        reply, speaker = speakers.reply_settings(dict(entry.options))
        return {
            "name": me["name"], "area": me["area"], "online": bool(values),
            "voice": voice,
            "reply": {"value": reply, "options": list(REPLIES), "speaker": speaker},
            "role": roles.role_settings(dict(entry.options)),
        }

    async def save(self, entry_id: str, patch: dict[str, Any]) -> None:
        """Change what the patch has: name, area, voice {setting: value}, reply, role."""
        entry = self._entry(entry_id)
        mac = entry.data[CONF_MAC]
        if "voice" in patch:
            entities = satellite1.find_entities(self.hass, mac)
            values = {k: v for k, v in patch["voice"].items() if k in VOICE}
            if values:
                await satellite1.async_apply(self.hass, entities, values)
        options = dict(entry.options)
        if "reply" in patch and patch["reply"] in REPLIES:
            options[CONF_REPLY] = patch["reply"]
            if patch["reply"] != REPLY_SPEAKER:
                options.pop(CONF_SPEAKER, None)
        if "role" in patch:
            options[roles.CONF_ROLE] = clean_role(patch["role"])
        data = dict(entry.data)
        title = entry.title
        if "name" in patch or "area" in patch:
            name = str(patch.get("name") or "").strip()[:60] or None
            area = patch.get("area") if "area" in patch else data.get(CONF_AREA)
            async_apply_name_and_area(self.hass, mac, name, area)
            if name:
                data[CONF_NAME] = title = name
            data[CONF_AREA] = area
        self.hass.config_entries.async_update_entry(entry, title=title, data=data, options=options)

    # -- A THEwallSwitch and its modules ---------------------------------------------------

    @callback
    def wallswitch(self, entry_id: str) -> dict[str, Any]:
        """Name, room and every module (THEsmartKnob, THEtoggleSwitches) with its settings."""
        entry = self._entry(entry_id, KIND_WALLSWITCH)
        me = next(s for s in self.wallswitches() if s["entry_id"] == entry_id)
        device = device_for_mac(self.hass, entry.data[CONF_MAC])
        found = {
            slot: info for (controller, slot), info in wallswitch.async_find_slots(self.hass).items()
            if device is not None and controller == device.id
        }
        stored = entry.options.get(CONF_SLOTS, {})
        modules = []
        for slot in range(1, wallswitch.NUM_SLOTS + 1):
            info = found.get(slot)
            mtype = wallswitch.module_type(self.hass, info) if info else None
            settings = stored.get(str(slot))
            kind = KNOB if mtype == wallswitch.MODULE_KNOB else TOGGLE if mtype == wallswitch.MODULE_TOGGLE else None
            if kind is None and not settings:
                continue
            modules.append({
                "slot": slot, "address": wallswitch.slot_address(slot),
                "type": kind or (settings or {}).get("type") or KNOB, "present": kind is not None,
                "settings": dict(settings or {}),
            })
        return {"name": me["name"], "area": me["area"], "online": device is not None and bool(found), "modules": modules}

    @callback
    def entities(self, domains: list[str]) -> list[dict[str, Any]]:
        """Entities a module can control: [{entity_id, name, area, options}], by name."""
        from homeassistant.helpers import device_registry as dr, entity_registry as er  # noqa: PLC0415

        ents, devs = er.async_get(self.hass), dr.async_get(self.hass)
        out = []
        for state in self.hass.states.async_all([d for d in domains if d in ALL_DOMAINS]):
            entry = ents.async_get(state.entity_id)
            if entry is not None and (entry.hidden or entry.disabled or entry.entity_category):
                continue
            area = entry.area_id if entry else None
            if entry and not area and entry.device_id and (device := devs.async_get(entry.device_id)):
                area = device.area_id
            item = {"entity_id": state.entity_id, "name": state.name, "area": area}
            if "options" in state.attributes:
                item["options"] = list(state.attributes["options"])[:30]
            out.append(item)
        return sorted(out, key=lambda e: e["name"].lower())

    async def save_wallswitch(self, entry_id: str, patch: dict[str, Any]) -> None:
        """Change what the patch has: name, area, modules {slot: settings}."""
        entry = self._entry(entry_id, KIND_WALLSWITCH)
        options = dict(entry.options)
        if "modules" in patch:
            slots = dict(options.get(CONF_SLOTS, {}))
            for slot, settings in patch["modules"].items():
                if not 1 <= int(slot) <= wallswitch.NUM_SLOTS:
                    raise PanelApiError("bad_module")
                module = clean_module(settings)
                if not module["name"]:
                    label = "THEtoggleSwitches" if module["type"] == TOGGLE else "THEsmartKnob"
                    module["name"] = f"{label} {wallswitch.slot_address(int(slot))}"
                slots[str(int(slot))] = module
            options[CONF_SLOTS] = slots
        data = dict(entry.data)
        title = entry.title
        if "name" in patch or "area" in patch:
            name = str(patch.get("name") or "").strip()[:60] or None
            area = patch.get("area") if "area" in patch else data.get(CONF_AREA)
            async_apply_name_and_area(self.hass, entry.data[CONF_MAC], name, area)
            if name:
                data[CONF_NAME] = title = name
            data[CONF_AREA] = area
        self.hass.config_entries.async_update_entry(entry, title=title, data=data, options=options)

    # -- An Everything Presence Pro ----------------------------------------------------------

    @callback
    def presences(self) -> list[dict[str, Any]]:
        return self.satellites(KIND_PRESENCE)

    @callback
    def presence(self, entry_id: str) -> dict[str, Any]:
        """Name, room, the room drawn around the sensor, its zones and settings, and the
        entities the panel watches for the live view."""
        entry = self._entry(entry_id, KIND_PRESENCE)
        me = next(s for s in self.presences() if s["entry_id"] == entry_id)
        got = presence.read(self.hass, entry.data[CONF_MAC])
        return {"name": me["name"], "area": me["area"], "room": entry.options.get(CONF_ROOM) or [], **got}

    async def save_presence(self, entry_id: str, patch: dict[str, Any]) -> None:
        """Change what the patch has: name, area, room (the drawing), zones {key: corners},
        settings {key: value}."""
        entry = self._entry(entry_id, KIND_PRESENCE)
        mac = entry.data[CONF_MAC]
        zones = {k: v for k, v in (patch.get("zones") or {}).items() if k in presence.ZONES}
        await presence.async_apply(self.hass, mac, dict(patch.get("settings") or {}), zones)
        options = dict(entry.options)
        if "room" in patch:
            options[CONF_ROOM] = presence.clean_polygon(patch["room"])
        data = dict(entry.data)
        title = entry.title
        if "name" in patch or "area" in patch:
            name = str(patch.get("name") or "").strip()[:60] or None
            area = patch.get("area") if "area" in patch else data.get(CONF_AREA)
            async_apply_name_and_area(self.hass, mac, name, area)
            if name:
                data[CONF_NAME] = title = name
            data[CONF_AREA] = area
        self.hass.config_entries.async_update_entry(entry, title=title, data=data, options=options)

    async def calibrate_co2(self, entry_id: str) -> None:
        """Press the CO2 module's Calibrate (the sensor takes the air around it as 420 ppm)."""
        entry = self._entry(entry_id, KIND_PRESENCE)
        button = presence.find_entities(self.hass, entry.data[CONF_MAC])["button"].get("calibrate_co2")
        if button is None:
            raise PanelApiError("no_co2")
        await presence.press(self.hass, button)

    # -- A person's role (by voice) ---------------------------------------------------------

    @callback
    def person_role(self, name: str) -> dict[str, Any]:
        house = house_entry(self.hass)
        people = (house.options.get(CONF_PEOPLE) or {}) if house else {}
        return {**clean_role(roles.DEFAULT_ROLE, person=True), **people.get(person_for(self.hass, name), {})}

    @callback
    def set_person_role(self, name: str, role: dict[str, Any]) -> None:
        house = house_entry(self.hass)
        if house is None:
            raise PanelApiError("no_house")
        people = dict(house.options.get(CONF_PEOPLE) or {})
        people[person_for(self.hass, name)] = clean_role(role, person=True)
        self.hass.config_entries.async_update_entry(house, options={**house.options, CONF_PEOPLE: people})


KNOB = "knob"
TOGGLE = "toggle"
ALL_DOMAINS = sorted({d for ds in (*wallswitch.KNOB_CATEGORIES.values(), *wallswitch.TOGGLE_CATEGORIES.values()) for d in ds})


def _text(value: Any, size: int = 60) -> str:
    return str(value or "").strip()[:size]


def _entity(value: Any, domains: tuple[str, ...]) -> str | None:
    value = _text(value, 255)
    return value if value and value.split(".")[0] in domains else None


def _number(value: Any, low: float, high: float) -> float | None:
    return float(value) if isinstance(value, (int, float)) and low <= value <= high else None


def clean_module(value: dict[str, Any]) -> dict[str, Any]:
    """A module's settings as Configure stores them (see the THEwallSwitch options flow)."""
    if value.get("type") == TOGGLE:
        toggles = []
        for i, t in enumerate((list(value.get("toggles") or []) + [{}, {}])[:2], start=1):
            category = t.get("category") if t.get("category") in wallswitch.TOGGLE_CATEGORIES else "on_off"
            domains = wallswitch.TOGGLE_CATEGORIES[category]
            toggle: dict[str, Any] = {
                "name": _text(t.get("name")) or f"Toggle {i}", "category": category,
                "mode": t.get("mode") if t.get("mode") in ("position", "flip") else "position",
            }
            if domains and (entity := _entity(t.get("entity"), domains)):
                toggle["entity"] = entity
            if category == "scene" and (entity_b := _entity(t.get("entity_b"), domains)):
                toggle["entity_b"] = entity_b
            if category == "house_mode":
                toggle["option_l1"], toggle["option_l2"] = _text(t.get("option_l1"), 100), _text(t.get("option_l2"), 100)
            if category == "light":
                for key, low, high in (("brightness", 1, 100), ("color_temp", 2000, 6500)):
                    if (number := _number(t.get(key), low, high)) is not None:
                        toggle[key] = number
            if category == "fan":
                toggle["high"] = _number(t.get("high"), 0, 100) or 100
                toggle["normal"] = _number(t.get("normal"), 0, 100) or 40
            toggles.append(toggle)
        return {"type": TOGGLE, "name": _text(value.get("name")), "area": value.get("area") or None, "toggles": toggles}
    category = value.get("category") if value.get("category") in wallswitch.KNOB_CATEGORIES else "light"
    held = value.get("held_category")
    held = held if held in wallswitch.KNOB_CATEGORIES else wallswitch.HELD_NONE
    knob: dict[str, Any] = {
        "type": KNOB, "name": _text(value.get("name")), "area": value.get("area") or None,
        "category": category, "held_category": held,
        "step": value.get("step") if value.get("step") in wallswitch.STEP_SIZES else wallswitch.DEFAULT_STEP,
        "invert": bool(value.get("invert")),
    }
    for key, cat in (("entity", category), ("held_entity", held)):
        domains = wallswitch.KNOB_CATEGORIES.get(cat, ())
        if domains and (entity := _entity(value.get(key), domains)):
            knob[key] = entity
    return knob


@callback
def async_setup(hass: HomeAssistant) -> PanelApi:
    data = hass.data.setdefault(DOMAIN, {})
    if DATA_PANEL_API not in data:
        data[DATA_PANEL_API] = PanelApi(hass)
    return data[DATA_PANEL_API]

