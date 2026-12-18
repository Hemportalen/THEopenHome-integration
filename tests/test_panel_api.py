"""What the wall panels do with THEsmartHome: add a Satellite1, its settings, and a person's role."""

from unittest.mock import patch

from homeassistant.config_entries import SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.thesmarthome import roles
from custom_components.thesmarthome.const import DOMAIN
from custom_components.thesmarthome.panel_api import DATA_PANEL_API, PanelApi, PanelApiError

from .test_devices import _house, _zeroconf


def _api(hass: HomeAssistant) -> PanelApi:
    return hass.data[DOMAIN][DATA_PANEL_API]


def _esphome_device(hass: HomeAssistant, mac: str) -> dr.DeviceEntry:
    esphome = MockConfigEntry(domain="esphome")
    esphome.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=esphome.entry_id, identifiers={("esphome", mac)},
        connections={(dr.CONNECTION_NETWORK_MAC, mac)}, manufacturer="FutureProofHomes", model="Satellite1",
        name="satellite1-a1b2c3",
    )


async def test_new_satellite1_added_from_a_panel(hass: HomeAssistant) -> None:
    await _house(hass)
    kok = ar.async_get(hass).async_create("Kök")
    card = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_zeroconf("aabbccddee11", "192.168.1.41", "FutureProofHomes.Satellite1")
    )
    assert card["step_id"] == "found"
    api = _api(hass)
    assert [s["mac"] for s in api.found()] == ["aa:bb:cc:dd:ee:11"]

    with pytest_raises("no_name"):
        await api.add("aa:bb:cc:dd:ee:11", "  ", kok.id)

    async def esphome(hass: HomeAssistant, info: dict) -> bool:
        _esphome_device(hass, info["mac"])
        return True

    with patch("custom_components.thesmarthome.panel_api.async_add_to_esphome", side_effect=esphome):
        entry_id = await api.add("aa:bb:cc:dd:ee:11", "Lisas rum", kok.id)
        await hass.async_block_till_done()
    entry = hass.config_entries.async_get_entry(entry_id)
    assert entry.title == "Lisas rum" and entry.data["kind"] == "satellite1"
    device = dr.async_get(hass).async_get_device(connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:11")})
    assert device.name_by_user == "Lisas rum" and device.area_id == kok.id
    assert api.found() == []
    # The card in Home Assistant is gone too.
    assert not [f for f in hass.config_entries.flow.async_progress() if f["flow_id"] == card["flow_id"]]
    assert api.satellites() == [{"entry_id": entry_id, "name": "Lisas rum", "area": kok.id, "room": "Kök"}]


class pytest_raises:  # noqa: N801 - a small helper, like pytest.raises with the error's key
    def __init__(self, key: str) -> None:
        self.key = key

    def __enter__(self) -> None:
        return None

    def __exit__(self, kind, value, _tb) -> bool:  # noqa: ANN001
        assert kind is PanelApiError and value.key == self.key, f"expected PanelApiError({self.key})"
        return True


async def test_satellite1_settings_from_a_panel(hass: HomeAssistant) -> None:
    await _house(hass)
    sov = ar.async_get(hass).async_create("Sovrum")
    device = _esphome_device(hass, "aa:bb:cc:dd:ee:11")
    ent_reg = er.async_get(hass)
    esphome = hass.config_entries.async_entries("esphome")[0]

    def add(domain, key, state, translation_key=None, name=None, options=None):
        e = ent_reg.async_get_or_create(domain, "esphome", key, device_id=device.id, config_entry=esphome,
                                        translation_key=translation_key, original_name=name)
        hass.states.async_set(e.entity_id, state, {"options": options} if options else {})
        return e.entity_id

    wake = add("select", "ww", "Okay Nabu", translation_key="wake_word", options=["Okay Nabu", "Hey Jarvis"])
    add("select", "sens", "Slightly sensitive", name="Wake word sensitivity", options=["Slightly sensitive", "Very sensitive"])
    sound = add("switch", "snd", "on", name="Wake sound")
    entry = MockConfigEntry(domain=DOMAIN, unique_id="aa:bb:cc:dd:ee:11", title="Lisas rum", data={"kind": "satellite1", "mac": "aa:bb:cc:dd:ee:11"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    api = _api(hass)

    got = api.settings(entry.entry_id)
    assert got["online"] and got["voice"]["wake_word"] == {"value": "Okay Nabu", "options": ["Okay Nabu", "Hey Jarvis"]}
    assert got["voice"]["wake_sound"] == {"value": True, "options": []}
    assert got["reply"]["value"] == "room" and got["role"][roles.CONF_CONTROL] is True

    selects = async_mock_service(hass, "select", "select_option")
    off = async_mock_service(hass, "switch", "turn_off")
    await api.save(entry.entry_id, {
        "name": "Lisa", "area": sov.id,
        "voice": {"wake_word": "Hey Jarvis", "wake_sound": False},
        "reply": "satellite",
        "role": {"child": True, "age": 9, "roles": ["homework", "bogus"], "instructions": " Läs högt ", "control": False},
    })
    await hass.async_block_till_done()
    assert [(c.data["entity_id"], c.data["option"]) for c in selects] == [(wake, "Hey Jarvis")]
    assert [c.data["entity_id"] for c in off] == [sound]
    entry = hass.config_entries.async_get_entry(entry.entry_id)
    assert entry.title == "Lisa" and entry.options["reply"] == "satellite"
    assert entry.options["role"] == {"person": "", "child": True, "age": 9, "roles": ["homework"], "instructions": "Läs högt", "control": False}
    assert dr.async_get(hass).async_get(device.id).area_id == sov.id

    with pytest_raises("not_found"):
        api.settings("nope")


async def test_person_role_follows_the_voice(hass: HomeAssistant) -> None:
    house = await _house(hass)
    hass.states.async_set("person.lisa", "home", {"friendly_name": "Lisa"})
    api = _api(hass)
    assert api.person_role("Lisa")[roles.CONF_CHILD] is False
    api.set_person_role("Lisa", {"child": True, "age": 9, "roles": ["bedtime"], "control": False})
    # A person without a person entity yet: the same name the voice profile gets.
    api.set_person_role("Måns", {"child": False, "instructions": "Kort och tydligt"})
    people = hass.config_entries.async_get_entry(house.entry_id).options["people"]
    assert people["person.lisa"] == {"child": True, "age": 9, "roles": ["bedtime"], "instructions": "", "control": False}
    assert people["person.mans"]["instructions"] == "Kort och tydligt"
    assert api.person_role("lisa")["age"] == 9


async def test_wallswitch_and_its_modules_from_a_panel(hass: HomeAssistant) -> None:
    from .test_wallswitch import FakeController, _controller_entry, _setup

    controller = FakeController(hass)
    controller.set_module(1, "THEsmartKnob")
    controller.set_module(2, "THEtoggleSwitches")
    await _setup(hass, {controller.device.id: {}})
    hall = ar.async_get(hass).async_create("Hall")
    entry = _controller_entry(hass)
    hass.states.async_set("light.hall", "on", {"friendly_name": "Hall tak"})
    hass.states.async_set("media_player.hall", "idle", {"friendly_name": "Hall högtalare"})
    hass.states.async_set("input_select.huslage", "Hemma", {"friendly_name": "Husläge", "options": ["Hemma", "Borta"]})
    api = _api(hass)

    got = api.wallswitch(entry.entry_id)
    assert got["online"]
    assert [(m["slot"], m["type"], m["present"]) for m in got["modules"]] == [(1, "knob", True), (2, "toggle", True)]
    assert [w["entry_id"] for w in api.wallswitches()] == [entry.entry_id]
    lights = api.entities(["light", "bogus"])
    assert [e["entity_id"] for e in lights] == ["light.hall"]
    assert api.entities(["input_select"])[0]["options"] == ["Hemma", "Borta"]

    await api.save_wallswitch(entry.entry_id, {
        "name": "Brytare hall", "area": hall.id,
        "modules": {
            "1": {"type": "knob", "name": "", "category": "volume", "entity": "media_player.hall",
                  "held_category": "light", "held_entity": "switch.not_a_light", "step": "fine", "invert": True},
            "2": {"type": "toggle", "name": "Hall", "area": hall.id, "toggles": [
                {"name": "Tak", "category": "light", "mode": "flip", "entity": "light.hall", "brightness": 80},
                {"name": "Läge", "category": "house_mode", "entity": "input_select.huslage", "option_l1": "Hemma", "option_l2": "Borta"},
            ]},
        },
    })
    await hass.async_block_till_done()
    entry = hass.config_entries.async_get_entry(entry.entry_id)
    assert entry.title == "Brytare hall"
    slots = entry.options["slots"]
    # No name: the same default as Configure. A target that does not fit the category is left out.
    assert slots["1"] == {"type": "knob", "name": "THEsmartKnob 0x36", "area": None, "category": "volume", "held_category": "light",
                          "step": "fine", "invert": True, "entity": "media_player.hall"}
    assert slots["2"]["toggles"][0] == {"name": "Tak", "category": "light", "mode": "flip", "entity": "light.hall", "brightness": 80.0}
    assert slots["2"]["toggles"][1]["option_l2"] == "Borta"
    assert api.wallswitch(entry.entry_id)["modules"][0]["settings"]["step"] == "fine"

    with pytest_raises("bad_module"):
        await api.save_wallswitch(entry.entry_id, {"modules": {"9": {"type": "knob"}}})
    with pytest_raises("not_found"):
        api.wallswitch("nope")


async def test_everything_presence_pro_from_a_panel(hass: HomeAssistant) -> None:
    from homeassistant.config_entries import SOURCE_ZEROCONF  # noqa: PLC0415

    from custom_components.thesmarthome import presence  # noqa: PLC0415

    await _house(hass)
    vardagsrum = ar.async_get(hass).async_create("Vardagsrum")
    card = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF},
        data=_zeroconf("aabbccddee21", "192.168.1.51", "EverythingSmartTechnology.Everything Presence Pro"),
    )
    assert card["step_id"] == "found"
    api = _api(hass)
    assert [s["mac"] for s in api.found("presence_pro")] == ["aa:bb:cc:dd:ee:21"]

    esphome = MockConfigEntry(domain="esphome")
    esphome.add_to_hass(hass)
    device_holder: dict = {}

    async def add_to_esphome(hass: HomeAssistant, info: dict) -> bool:
        device_holder["d"] = dr.async_get(hass).async_get_or_create(
            config_entry_id=esphome.entry_id, identifiers={("esphome", info["mac"])},
            connections={(dr.CONNECTION_NETWORK_MAC, info["mac"])},
            manufacturer="EverythingSmartTechnology", model="Everything Presence Pro", name="everything-presence-pro-a1b2c3",
        )
        return True

    with patch("custom_components.thesmarthome.panel_api.async_add_to_esphome", side_effect=add_to_esphome):
        entry_id = await api.add("aa:bb:cc:dd:ee:21", "Vardagsrummet", vardagsrum.id, "presence_pro")
        await hass.async_block_till_done()
    assert api.found("presence_pro") == []
    assert api.presences() == [{"entry_id": entry_id, "name": "Vardagsrummet", "area": vardagsrum.id, "room": "Vardagsrum"}]

    device = device_holder["d"]
    ent_reg = er.async_get(hass)

    def add(domain, name, state, attrs=None, disabled=False):
        e = ent_reg.async_get_or_create(
            domain, "esphome", name, device_id=device.id, config_entry=esphome, original_name=name,
            disabled_by=er.RegistryEntryDisabler.INTEGRATION if disabled else None,
        )
        if not disabled:
            hass.states.async_set(e.entity_id, state, attrs or {})
        return e.entity_id

    timeout = add("number", "Occupancy Timeout", "15", {"min": 1, "max": 600, "step": 5, "unit_of_measurement": "seconds"})
    static_max = add("number", "Static Presence Max Range", "6.0", {"min": 2.4, "max": 20, "step": 0.1})
    add("number", "Static Presence Sustain Sensitivity", "7", {"min": 0, "max": 9, "step": 1})
    upside = add("switch", "Upside Down Mounting", "off")
    relay = add("select", "Relay Trigger Mode", "Disabled", {"options": ["Disabled", "Motion Only", "Presence Only"]})
    zone1 = add("text", "Polygon Zone 1", "-1000:500;1000:500;1000:3000;-1000:3000")
    zone2 = add("text", "Polygon Zone 2", "")
    add("text", "Polygon Exclusion 1", "")
    apply_range = add("button", "Apply Static Range Settings", "unknown")
    apply_sens = add("button", "Apply Static Sensitivity Settings", "unknown")
    calibrate = add("button", "Calibrate CO2", "unknown")
    add("binary_sensor", "Occupancy", "on")
    add("sensor", "CO2", "612")
    add("sensor", "Target 1 X", "-250")
    add("sensor", "Temperature", "22.5")  # not used
    zone2_presence = add("binary_sensor", "Zone 2 Presence", "off", disabled=True)

    got = api.presence(entry_id)
    assert got["online"] and got["co2"] and got["room"] == []
    assert got["settings"]["occupancy_timeout"] == {"value": 15.0, "min": 1, "max": 600, "step": 5, "unit": "seconds"}
    assert got["settings"]["upside_down"] == {"value": False}
    assert got["settings"]["relay_mode"]["options"][1] == "Motion Only"
    assert got["zones"]["zone_1"] == [[-1000, 500], [1000, 500], [1000, 3000], [-1000, 3000]]
    assert got["zones"]["zone_2"] == [] and "temperature" not in got["live"]
    assert got["live"]["co2"].startswith("sensor.")
    assert set(got["zones_supported"]) == {"zone_1", "zone_2", "exclusion_1"}

    numbers = async_mock_service(hass, "number", "set_value")
    switches = async_mock_service(hass, "switch", "turn_on")
    selects = async_mock_service(hass, "select", "select_option")
    texts = async_mock_service(hass, "text", "set_value")
    buttons = async_mock_service(hass, "button", "press")
    await api.save_presence(entry_id, {
        "name": "Soffan", "room": [[-2000, 0], [2000, 0], [2000, 4000], [-2000, 4000]],
        "zones": {"zone_2": [[0, 500], [800, 500], [800, 1500]], "exclusion_1": [[0, 0], [1, 1]], "bogus": [[0, 0]]},
        "settings": {"occupancy_timeout": 900, "static_max": 8.0, "static_sustain": 7, "upside_down": True,
                     "relay_mode": "Motion Only", "led_mode": "Nope"},
    })
    await hass.async_block_till_done()
    # Clamped to the entity's range; unchanged values are not sent.
    assert sorted((c.data["entity_id"], c.data["value"]) for c in numbers) == sorted([(timeout, 600), (static_max, 8.0)])
    assert [c.data["entity_id"] for c in switches] == [upside]
    assert [(c.data["entity_id"], c.data["option"]) for c in selects] == [(relay, "Motion Only")]
    # Two corners is no zone: an empty zone is already empty, so only zone 2 is written.
    assert [(c.data["entity_id"], c.data["value"]) for c in texts] == [(zone2, "0:500;800:500;800:1500")]
    # The range changed, the sensitivity did not.
    assert [c.data["entity_id"] for c in buttons] == [apply_range]
    assert zone1 not in [c.data["entity_id"] for c in texts] and apply_sens not in [c.data["entity_id"] for c in buttons]
    # Drawing zone 2 turns on its presence entity.
    assert ent_reg.async_get(zone2_presence).disabled_by is None
    entry = hass.config_entries.async_get_entry(entry_id)
    assert entry.title == "Soffan" and entry.options["room"] == [[-2000, 0], [2000, 0], [2000, 4000], [-2000, 4000]]

    await api.calibrate_co2(entry_id)
    assert buttons[-1].data["entity_id"] == calibrate
    with pytest_raises("not_found"):
        api.presence("nope")


def test_presence_polygons() -> None:
    from custom_components.thesmarthome import presence  # noqa: PLC0415

    assert presence.parse_polygon("1:2;3:4;x:5") == [[1, 2], [3, 4]]
    assert presence.parse_polygon("") == []
    assert presence.clean_polygon([[0, -5], [99999, 10], [1.6, 2]]) == [[0, 0], [20000, 10], [1, 2]]
    assert presence.clean_polygon([[0, 0], [1, 1]]) == []
    many = [[-19999, 19999]] * 20
    assert len(presence.format_polygon(many)) <= presence.TEXT_MAX
